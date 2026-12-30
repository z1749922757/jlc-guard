"""Parser for EasyEDA Pro / JLCEDA Pro projects (.eprj3 folders, .epro2 and .epro/.zip archives).

Supports:
- Official EasyEDA Pro V3 `outer||inner|` multi-subdocument log format (`.esch2`, `.epcb2`, `.epru`):
  * Splits embedded sub-documents at `DOCHEAD` / `DOCTYPE` boundaries (`SYMBOL`, `FOOTPRINT`, `DEVICE`, `SCH_PAGE`, `PCB`, etc.)
  * Per-subdocument eventual-consistency `ticket` ordering and `||""|` / `|||` / `DELETE_DOC` tombstones
  * `DEVICE` `META.attributes` & `FOOTPRINT` `META.title` + local `PAD` board-space transformation
  * `PAD_NET` component-instance-ID resolution to real designators
  * Filters non-physical schematic items (title blocks, power/ground net flags, `Simulation*` sheets)
- Real EasyEDA Pro V2 `.epro` archives (`project.json` + `.esch`/`.epcb` array-line records)
- Real schematic-to-PCB reconciliation & geometric silkscreen-on-pad overlap detection
"""

from __future__ import annotations

import json
import math
import re
import zipfile
import zlib
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .models import (
    BoardOutlineSegment,
    Component,
    NetConnection,
    Pad,
    ProjectData,
    SilkscreenItem,
    SilkscreenOverlap,
    Track,
    Via,
    is_ignore_attribute,
)

POWER_NET_RE = re.compile(
    r"^(VCC|VDD|VBUS|VBAT|VSYS|VIN|VOUT|3V3|3\.3V|5V|5\.0V|1V8|1\.8V|12V|24V|\+3V3|\+5V|\+12V|AVDD|DVDD|PVDD)",
    re.IGNORECASE,
)

DESIGN_FILE_EXTS = (".esch2", ".epcb2", ".epru", ".ecfg", ".esch", ".epcb")
MANIFEST_NAMES = ("project.json", "project2.json")
COPPER_LAYER_IDS = {1, 2} | set(range(15, 47))
SILKSCREEN_LAYER_IDS = {3, 4}
NON_PART_SYMBOL_DOCTYPES = {18, 19, 20}  # 18=Power/GND/NetFlag, 19=NetPort, 20=Drawing/TitleBlock
SIMULATION_DOCTYPES = {"SIMULATION", "SIMULATION_SCH"}
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 256 * 1024 * 1024  # 256 MiB total uncompressed budget
MAX_ARCHIVE_ENTRY_BYTES = 128 * 1024 * 1024  # 128 MiB per entry
MAX_ARCHIVE_ENTRIES = 10_000


class ProjectParseError(ValueError):
    """Raised when an EasyEDA Pro project cannot be parsed cleanly."""


def is_power_net(net_name: str) -> bool:
    if not net_name:
        return False
    return bool(POWER_NET_RE.match(net_name.strip()))


def _first_not_none(*values: Any, default: Any = None) -> Any:
    for val in values:
        if val is not None:
            return val
    return default


def _to_float(value: Any, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return result if math.isfinite(result) else default


def _to_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        result = float(value)
        if not math.isfinite(result):
            return default
        return int(result)
    except (TypeError, ValueError, OverflowError):
        return default


def _to_bool(value: Any, default: bool = True) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    s = str(value).strip().lower()
    if s in {"true", "1", "yes", "y", "on"}:
        return True
    if s in {"false", "0", "no", "n", "off"}:
        return False
    return default


def _is_copper_layer(layer_id: int) -> bool:
    return layer_id in COPPER_LAYER_IDS


def _infer_category_from_tags(tags: list[str], title: str = "") -> str:
    joined = " ".join(str(t) for t in tags) + " " + title
    low = joined.lower()
    if any(key in low for key in ("晶振", "晶体谐振器", "crystal", "xtal")):
        return "crystal"
    if any(k in joined for k in ("电容", "贴片电容", "电解电容")) or "capacitor" in low:
        return "capacitor"
    if any(k in joined for k in ("稳压", "电源管理", "降压", "升压", "LDO")) or any(k in low for k in ("regulator", "ldo", "buck", "pmic")):
        return "regulator"
    if any(k in joined for k in ("单片机", "微控制器", "芯片", "集成电路", "运放", "放大器")) or any(k in low for k in ("mcu", "esp32", "esp8266", "stm32", "opamp")):
        return "ic"
    return ""


@dataclass
class SubDocument:
    doc_type: str | None
    uuid: str
    records: list[tuple[dict[str, Any], dict[str, Any]]]
    deletions: int = 0
    deleted: bool = False


def parse_log_subdocs(text: str) -> list[SubDocument]:
    """Parse EasyEDA Pro V3 `outer||inner|` log text into sub-documents split at DOCHEAD/DOCTYPE.

    Each sub-document resolves eventual consistency independently by `(type, id)` keeping the
    highest `ticket`, removing records whose inner payload is empty / `""` / `null`.
    """
    stripped = text.strip()
    if not stripped:
        return []

    # Fallback: standalone JSON document/array
    if stripped.startswith("[") or (stripped.startswith("{") and "||" not in stripped):
        try:
            payload = json.loads(stripped)
            if isinstance(payload, list):
                out = [(item, item) for item in payload if isinstance(item, dict)]
                return [SubDocument(doc_type=None, uuid="", records=out)]
            if isinstance(payload, dict):
                return [SubDocument(doc_type=None, uuid="", records=[(payload, payload)])]
        except json.JSONDecodeError:
            pass

    raw_chunks: list[tuple[str | None, str, list[tuple[int, dict[str, Any], dict[str, Any] | None, bool]], bool]] = []
    cur_doc_type: str | None = None
    cur_uuid: str = ""
    cur_rows: list[tuple[int, dict[str, Any], dict[str, Any] | None, bool]] = []
    cur_deleted = False
    started = False

    def flush() -> None:
        nonlocal cur_doc_type, cur_uuid, cur_rows, cur_deleted, started
        if started or cur_rows:
            raw_chunks.append((cur_doc_type, cur_uuid, cur_rows, cur_deleted))
        cur_doc_type = None
        cur_uuid = ""
        cur_rows = []
        cur_deleted = False
        started = False

    for seq, raw_line in enumerate(text.splitlines()):
        line = raw_line.strip()
        if not line or "||" not in line:
            continue

        outer_raw, inner_raw = line.split("||", 1)
        if inner_raw.endswith("|"):
            inner_raw = inner_raw[:-1]
        inner_raw_stripped = inner_raw.strip()

        try:
            outer = json.loads(outer_raw) if outer_raw.strip() else {}
        except json.JSONDecodeError:
            continue
        if not isinstance(outer, dict):
            continue

        rec_type = str(outer.get("type") or "").upper()
        is_deletion = False
        inner: dict[str, Any] | None = None

        if not inner_raw_stripped or inner_raw_stripped in {'""', "null"}:
            is_deletion = True
        else:
            try:
                parsed_inner = json.loads(inner_raw_stripped)
            except json.JSONDecodeError:
                continue
            if parsed_inner is None or parsed_inner == "":
                is_deletion = True
            elif isinstance(parsed_inner, dict):
                inner = parsed_inner
            else:
                inner = {"value": parsed_inner}

        if rec_type in {"DOCHEAD", "DOCTYPE"} and inner is not None:
            flush()
            started = True
            dt = inner.get("docType")
            cur_doc_type = str(dt).upper() if dt is not None else None
            cur_uuid = str(inner.get("uuid") or "")
            continue

        if rec_type == "DELETE_DOC":
            cur_deleted = True
            continue

        started = True
        cur_rows.append((seq, outer, inner, is_deletion))

    flush()

    subdocs: list[SubDocument] = []
    for doc_type, uuid_str, rows, deleted in raw_chunks:
        if deleted:
            subdocs.append(SubDocument(doc_type=doc_type, uuid=uuid_str, records=[], deletions=1, deleted=True))
            continue

        state: dict[tuple[str, str], tuple[int, int, dict[str, Any], dict[str, Any]]] = {}
        anonymous: list[tuple[dict[str, Any], dict[str, Any]]] = []
        deletions = 0

        for seq, outer, inner, is_deletion in rows:
            rec_type = str(outer.get("type") or "").upper()
            rec_id = outer.get("id")
            rec_id_str = "" if rec_id is None else str(rec_id)
            ticket = _to_int(outer.get("ticket"), default=0)

            if not rec_id_str:
                if not is_deletion and inner is not None:
                    anonymous.append((outer, inner))
                continue

            key = (rec_type, rec_id_str)
            existing = state.get(key)
            if existing is not None and ticket < existing[0]:
                continue

            if is_deletion:
                if existing is not None:
                    del state[key]
                deletions += 1
                continue

            if inner is not None:
                state[key] = (ticket, seq, outer, inner)

        ordered = sorted(state.values(), key=lambda item: item[1])
        resolved = [(outer, inner) for _, _, outer, inner in ordered]
        resolved.extend(anonymous)
        subdocs.append(SubDocument(doc_type=doc_type, uuid=uuid_str, records=resolved, deletions=deletions))

    return subdocs


def parse_log_records(text: str) -> tuple[str | None, list[tuple[dict[str, Any], dict[str, Any]]], int]:
    """Single-document compatibility wrapper returning `(doc_type, records, deletions)`."""
    subdocs = [sd for sd in parse_log_subdocs(text) if not sd.deleted]
    if not subdocs:
        return None, [], 0
    if len(subdocs) == 1:
        sd = subdocs[0]
        return sd.doc_type, sd.records, sd.deletions
    # Prefer PCB or SCH_PAGE if multi-subdoc
    primary = next((sd for sd in reversed(subdocs) if sd.doc_type in {"PCB", "SCH_PAGE", "SHEET"}), subdocs[-1])
    total_del = sum(sd.deletions for sd in subdocs)
    return primary.doc_type, primary.records, total_del


def parse_log_lines(text: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Backward-compatible helper returning resolved `(outer, inner)` records."""
    _, records, _ = parse_log_records(text)
    return records


def parse_v2_array_records(text: str) -> tuple[str | None, list[tuple[dict[str, Any], dict[str, Any]]]]:
    """Parse EasyEDA Pro V2 `.esch` / `.epcb` JSON-array-per-line records.

    Handles both real EasyEDA Pro V2 exports (where PCB records include a `locked` flag at index 2)
    and simplified synthetic V2 fixtures.
    """
    doc_type: str | None = None
    records: list[tuple[dict[str, Any], dict[str, Any]]] = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or not line.startswith("["):
            continue
        try:
            arr = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(arr, list) or not arr:
            continue

        rec_type = str(arr[0]).upper()
        if rec_type == "DOCTYPE":
            if len(arr) >= 2:
                doc_type = str(arr[1]).upper()
            continue

        is_pcb_doc = doc_type == "PCB"

        if rec_type == "COMPONENT" and len(arr) >= 2:
            comp_id = str(arr[1])
            inline_attrs: dict[str, Any] = {}
            part_id = ""
            layer_id = 1
            angle = 0.0

            if is_pcb_doc and len(arr) >= 7 and isinstance(arr[2], (int, float)) and isinstance(arr[3], (int, float)):
                layer_id = _to_int(arr[3], default=1)
                pos_x, pos_y = arr[4], arr[5]
                angle = _to_float(arr[6])
            else:
                if is_pcb_doc and len(arr) >= 3:
                    layer_id = _to_int(arr[2], default=1)
                elif len(arr) >= 3 and isinstance(arr[2], str):
                    part_id = arr[2]
                pos_x = arr[3] if len(arr) > 3 else None
                pos_y = arr[4] if len(arr) > 4 else None
            if len(arr) >= 8 and isinstance(arr[7], dict):
                inline_attrs = dict(arr[7])

            records.append(
                (
                    {"type": "COMPONENT", "id": comp_id},
                    {
                        "x": pos_x,
                        "y": pos_y,
                        "angle": angle,
                        "layerId": layer_id,
                        "partId": part_id,
                        "attrs": inline_attrs,
                    },
                )
            )

        elif rec_type == "ATTR" and len(arr) >= 5:
            attr_id = str(arr[1])
            # Real V2 PCB ATTR: ["ATTR", id, locked(int), parentId(str), layerId(int), x, y, key, value, keyVis, valVis, font, fontSize, ...]
            if (
                is_pcb_doc
                and len(arr) >= 9
                and isinstance(arr[2], (int, float))
                and isinstance(arr[3], str)
                and isinstance(arr[4], (int, float))
                and isinstance(arr[7], str)
            ):
                parent_id = str(arr[3])
                layer_id = _to_int(arr[4], default=0)
                x = _to_float(arr[5])
                y = _to_float(arr[6])
                key = str(arr[7])
                value = arr[8]
                visible = _to_bool(arr[10] if len(arr) > 10 else False, default=False)
                font_size = _to_float(arr[12] if len(arr) > 12 else 40.0, default=40.0)
            # Real V2 SCH ATTR or simplified 5-tuple: ["ATTR", id, parentId, key, value, ...]
            elif isinstance(arr[3], str) and not arr[3].lstrip("-").isdigit():
                parent_id = str(arr[2])
                key = str(arr[3])
                value = arr[4]
                layer_id = 0
                visible = _to_bool(arr[6] if len(arr) > 6 and isinstance(arr[6], (bool, int)) else False, default=False)
                x = _to_float(arr[7] if len(arr) > 7 else (arr[5] if len(arr) > 5 else 0.0), default=0.0)
                y = _to_float(arr[8] if len(arr) > 8 else (arr[6] if len(arr) > 6 else 0.0), default=0.0)
                font_size = 40.0
            elif len(arr) >= 6:
                # Simplified PCB ATTR: ["ATTR", id, parentId, layerId, key, value, x, y, visible, fontSize]
                parent_id = str(arr[2])
                layer_id = _to_int(arr[3], default=0)
                key = str(arr[4])
                value = arr[5]
                x = _to_float(arr[6] if len(arr) > 6 else 0.0)
                y = _to_float(arr[7] if len(arr) > 7 else 0.0)
                visible = _to_bool(arr[8] if len(arr) > 8 else False, default=False)
                font_size = _to_float(arr[9] if len(arr) > 9 else 40.0, default=40.0)
            else:
                continue

            records.append(
                (
                    {"type": "ATTR", "id": attr_id},
                    {
                        "parentId": parent_id,
                        "layerId": layer_id,
                        "key": key,
                        "value": value,
                        "x": x,
                        "y": y,
                        "valueVisible": visible,
                        "fontSize": font_size,
                    },
                )
            )

        elif rec_type in {"LINE", "TRACK", "POLY", "ARC", "RECT"} and len(arr) >= 4:
            layer_index = 3
            if isinstance(arr[2], (int, float)):
                layer_index = 4 if isinstance(arr[3], str) or arr[3] is None else 2
            if len(arr) <= layer_index:
                continue
            net_name = str(arr[layer_index - 1] or "") if layer_index > 2 else ""
            geometry = {"netName": net_name, "layerId": _to_int(arr[layer_index], 1)}
            values = arr[layer_index + 1:]
            if rec_type == "POLY":
                geometry["path"] = next((value for value in values if isinstance(value, list)), [])
            elif rec_type == "RECT" and len(values) >= 4:
                geometry.update(zip(("x", "y", "width", "height"), values))
            elif rec_type in {"LINE", "TRACK", "ARC"} and len(values) >= 4:
                geometry.update(zip(("startX", "startY", "endX", "endY"), values))
                if len(values) > 4:
                    geometry["angle" if rec_type == "ARC" else "width"] = values[4]
            else:
                continue
            records.append(({"type": rec_type, "id": str(arr[1])}, geometry))

        elif rec_type == "VIA" and len(arr) >= 7:
            # Real V2 PCB VIA: ["VIA", id, locked(int), netName(str), ruleName(str), cx, cy, holeD, viaD, ...]
            if len(arr) >= 9 and isinstance(arr[2], (int, float)) and isinstance(arr[3], str):
                net_name = str(arr[3] or "")
                cx, cy = _to_float(arr[5]), _to_float(arr[6])
                hole_d, via_d = _to_float(arr[7]), _to_float(arr[8])
            else:
                # Simplified: ["VIA", id, netName, cx, cy, holeD, viaD]
                net_name = str(arr[2] or "")
                cx, cy = _to_float(arr[3]), _to_float(arr[4])
                hole_d, via_d = _to_float(arr[5]), _to_float(arr[6])
            records.append(
                (
                    {"type": "VIA", "id": str(arr[1])},
                    {
                        "netName": net_name,
                        "centerX": cx,
                        "centerY": cy,
                        "holeDiameter": hole_d,
                        "viaDiameter": via_d,
                    },
                )
            )

        elif rec_type == "PAD" and len(arr) >= 10:
            # Real V2 PAD: ["PAD", id, locked(int), netName(str), layerId(int), num, cx, cy, angle, holeSpec, padSpec, ...]
            if len(arr) >= 11 and isinstance(arr[2], (int, float)) and isinstance(arr[10], list) and arr[10]:
                net_name = str(arr[3] or "")
                layer_id = _to_int(arr[4], default=1)
                num = str(arr[5] or "")
                cx, cy = _to_float(arr[6]), _to_float(arr[7])
                pad_angle = _to_float(arr[8])
                hole_spec = arr[9] if isinstance(arr[9], list) else []
                pad_spec = arr[10]
                pad_type = str(pad_spec[0] or "").upper()
                pad_w = _to_float(pad_spec[1]) if len(pad_spec) > 1 and isinstance(pad_spec[1], (int, float)) else 0.0
                pad_h = _to_float(pad_spec[2]) if len(pad_spec) > 2 and isinstance(pad_spec[2], (int, float)) else pad_w
                pad_r = _to_float(pad_spec[3]) if len(pad_spec) > 3 and isinstance(pad_spec[3], (int, float)) else 0.0
                hole_w = _to_float(hole_spec[1]) if len(hole_spec) > 1 else 0.0
                hole_h = _to_float(hole_spec[2]) if len(hole_spec) > 2 else hole_w
                records.append(
                    (
                        {"type": "PAD", "id": str(arr[1])},
                        {
                            "parentId": "",
                            "netName": net_name,
                            "layerId": layer_id,
                            "num": num,
                            "centerX": cx,
                            "centerY": cy,
                            "padAngle": pad_angle,
                            "defaultPad": {"padType": pad_type, "width": pad_w, "height": pad_h, "radius": pad_r},
                            "hole": {"width": hole_w, "height": hole_h},
                        },
                    )
                )
            else:
                hole_w = _to_float(arr[10] if len(arr) > 10 else 0.0)
                pad_type = str(arr[11]).upper() if len(arr) > 11 and isinstance(arr[11], str) else ""
                records.append(
                    (
                        {"type": "PAD", "id": str(arr[1])},
                        {
                            "parentId": str(arr[2] or ""),
                            "netName": str(arr[3] or ""),
                            "layerId": _to_int(arr[4], default=1),
                            "num": str(arr[5] or ""),
                            "centerX": _to_float(arr[6]),
                            "centerY": _to_float(arr[7]),
                            "defaultPad": {"padType": pad_type, "width": _to_float(arr[8]), "height": _to_float(arr[9])},
                            "hole": {"width": hole_w, "height": hole_w},
                        },
                    )
                )

        elif rec_type == "STRING" and len(arr) >= 6:
            # Real V2 PCB STRING: ["STRING", id, locked(int), layerId(int), x, y, text, font, fontSize, ...]
            if len(arr) >= 9 and isinstance(arr[2], (int, float)) and isinstance(arr[6], str):
                layer_id = _to_int(arr[3], default=3)
                x, y = _to_float(arr[4]), _to_float(arr[5])
                text_val = str(arr[6] or "")
                font_size = _to_float(arr[8], default=40.0)
            else:
                layer_id = _to_int(arr[2], default=3)
                x, y = _to_float(arr[3]), _to_float(arr[4])
                text_val = str(arr[5] or "")
                font_size = _to_float(arr[6] if len(arr) > 6 else 40.0, default=40.0)
            records.append(
                (
                    {"type": "STRING", "id": str(arr[1])},
                    {"layerId": layer_id, "x": x, "y": y, "text": text_val, "fontSize": font_size},
                )
            )

        elif rec_type == "NET" and len(arr) >= 2:
            records.append(({"type": "NET", "id": json.dumps(["NET", str(arr[1])])}, {"net": str(arr[1])}))

        elif rec_type == "PAD_NET" and len(arr) >= 5:
            # Real V2 PCB PAD_NET: ["PAD_NET", compId, pinNum, netName, padId]
            comp_ref = str(arr[1])
            pin_num = str(arr[2])
            if str(arr[4]).startswith("e") and not str(arr[3]).startswith("pad"):
                net_name = str(arr[3] or "")
                pad_id = str(arr[4])
            else:
                pad_id = str(arr[3])
                net_name = str(arr[4] or "")
            records.append(
                (
                    {"type": "PAD_NET", "id": json.dumps(["PAD_NET", comp_ref, pin_num, pad_id])},
                    {"padNet": net_name},
                )
            )

    return doc_type, records


@dataclass
class _DeviceLibInfo:
    uuid: str
    title: str = ""
    tags: list[str] = field(default_factory=list)
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass
class _FootprintLibInfo:
    uuid: str
    title: str = ""
    local_pads: list[Pad] = field(default_factory=list)


@dataclass
class _SymbolLibInfo:
    uuid: str
    title: str = ""
    doc_type_num: int | None = None
    tags: list[str] = field(default_factory=list)


@dataclass
class _ParseContext:
    sch_components: list[Component] = field(default_factory=list)
    pcb_components: list[Component] = field(default_factory=list)
    sch_comp_by_id: dict[str, Component] = field(default_factory=dict)
    pcb_comp_by_id: dict[str, Component] = field(default_factory=dict)
    pcb_comp_angle: dict[tuple[str, str], tuple[float, int]] = field(default_factory=dict)
    devices_by_uuid: dict[str, _DeviceLibInfo] = field(default_factory=dict)
    footprints_by_uuid: dict[str, _FootprintLibInfo] = field(default_factory=dict)
    symbols_by_uuid: dict[str, _SymbolLibInfo] = field(default_factory=dict)
    pending_attrs: list[tuple[str, str, str, Any]] = field(default_factory=list)
    pending_pad_nets: list[tuple[str, str, str, str, str]] = field(default_factory=list)
    net_conn_set: set[tuple[str, str, str]] = field(default_factory=set)
    layer_ids_seen: set[int] = field(default_factory=set)
    declared_unplaced: list[str] = field(default_factory=list)
    declared_silk_overlap: int | None = None
    has_v3: bool = False
    has_v2: bool = False


def _infer_doc_kind(source_name: str, doc_type: str | None) -> str:
    if doc_type:
        dt = doc_type.upper()
        if dt in SIMULATION_DOCTYPES:
            return "sim"
        if dt in {"SYMBOL", "FOOTPRINT", "DEVICE", "BOARD", "SCH", "CONFIG", "BLOB", "FONT", "PANEL", "PANEL_LIB"}:
            return dt.lower()
        if "PCB" in dt:
            return "pcb"
        if "SCH" in dt or "SHEET" in dt:
            return "sch"
    lower = source_name.lower()
    if lower.endswith((".epcb2", ".epcb")):
        return "pcb"
    if lower.endswith((".esch2", ".esch")):
        return "sch"
    return "cfg"


def _doc_group_name(source_name: str, doc_kind: str) -> str:
    parts = Path(source_name).parts
    if doc_kind == "sch":
        # e.g. sch/Schematic1/P1.esch2 -> Schematic1
        if len(parts) >= 3 and parts[0].lower() in {"sch", "sheet"}:
            return parts[1]
        if len(parts) >= 2:
            return parts[0]
        return "default_sch"
    if doc_kind == "pcb":
        return source_name
    return source_name


def _apply_attr_to_component(comp: Component, key: str, value: Any) -> None:
    if value is None:
        return
    val_str = str(value).strip()
    k = key.strip()
    if k:
        comp.attributes[k] = value
    kl = k.lower()

    if kl == "designator" and val_str:
        comp.designator = val_str
    elif kl == "value" and val_str:
        comp.value = val_str
    elif kl == "name" and val_str and not comp.value:
        comp.value = val_str
    elif kl in {"footprint", "origin footprint", "supplier footprint"} and val_str:
        if kl == "footprint" or not comp.footprint:
            comp.footprint = val_str
    elif kl in {"supplier part", "lcsc", "lcsc part"} and val_str:
        comp.lcsc_part = val_str
    elif kl in {"manufacturer part", "mpn"} and val_str:
        comp.manufacturer_part = val_str
    elif kl == "category" and val_str:
        comp.category = val_str
    elif kl == "add into bom":
        comp.add_into_bom = _to_bool(value, default=True)
    elif kl == "convert to pcb":
        comp.convert_to_pcb = _to_bool(value, default=True)
    elif kl == "dnp":
        comp.dnp = _to_bool(value, default=False)


def _add_net_conn(project: ProjectData, ctx: _ParseContext, net_name: str, designator: str, pin: str = "", sheet: str = "") -> None:
    net_name = net_name.strip()
    designator = designator.strip()
    pin = pin.strip()
    if not net_name or not designator:
        return
    key = (net_name, designator, pin)
    if key in ctx.net_conn_set:
        return
    ctx.net_conn_set.add(key)
    project.nets.setdefault(net_name, []).append(
        NetConnection(net_name=net_name, designator=designator, pin=pin, sheet=sheet)
    )


def _point_key(x: float, y: float) -> tuple[int, int]:
    return (round(x * 10), round(y * 10))


def _register_library_subdoc(ctx: _ParseContext, sd: SubDocument) -> None:
    """Index embedded SYMBOL / FOOTPRINT / DEVICE sub-documents by UUID."""
    uuid_str = sd.uuid
    if not uuid_str:
        return

    meta: dict[str, Any] = {}
    local_pads: list[Pad] = []
    for outer, inner in sd.records:
        rt = str(outer.get("type") or "").upper()
        rid = str(outer.get("id") or "")
        if rt == "META":
            meta = inner
        elif rt == "PAD" and sd.doc_type == "FOOTPRINT":
            dp = inner.get("defaultPad") if isinstance(inner.get("defaultPad"), dict) else {}
            hole = inner.get("hole") if isinstance(inner.get("hole"), dict) else {}
            local_pads.append(
                Pad(
                    primitive_id=rid or f"fpad-{len(local_pads) + 1}",
                    net_name=str(inner.get("netName") or ""),
                    layer_id=_to_int(_first_not_none(inner.get("layerId"), default=1), default=1),
                    num=str(inner.get("num") or ""),
                    center_x=_to_float(_first_not_none(inner.get("centerX"), inner.get("x"), default=0.0)),
                    center_y=_to_float(_first_not_none(inner.get("centerY"), inner.get("y"), default=0.0)),
                    width_mil=_to_float(_first_not_none(dp.get("width"), inner.get("width"), default=0.0)),
                    height_mil=_to_float(_first_not_none(dp.get("height"), inner.get("height"), default=0.0)),
                    hole_width_mil=_to_float(_first_not_none(hole.get("width"), default=0.0)),
                    pad_type=str(dp.get("padType") or "").upper(),
                    angle_deg=_to_float(inner.get("padAngle")),
                    radius_mil=_to_float(dp.get("radius")),
                )
            )

    if sd.doc_type == "DEVICE":
        attrs = meta.get("attributes") if isinstance(meta.get("attributes"), dict) else {}
        tags = [str(t) for t in meta.get("tags", [])] if isinstance(meta.get("tags"), list) else []
        ctx.devices_by_uuid[uuid_str] = _DeviceLibInfo(
            uuid=uuid_str,
            title=str(meta.get("title") or ""),
            tags=tags,
            attributes=dict(attrs),
        )
    elif sd.doc_type == "FOOTPRINT":
        ctx.footprints_by_uuid[uuid_str] = _FootprintLibInfo(
            uuid=uuid_str,
            title=str(meta.get("title") or ""),
            local_pads=local_pads,
        )
    elif sd.doc_type == "SYMBOL":
        tags = [str(t) for t in meta.get("tags", [])] if isinstance(meta.get("tags"), list) else []
        dt_num = _to_int(meta.get("docType"), default=-1) if meta.get("docType") is not None else None
        ctx.symbols_by_uuid[uuid_str] = _SymbolLibInfo(
            uuid=uuid_str,
            title=str(meta.get("title") or ""),
            doc_type_num=dt_num,
            tags=tags,
        )


def _is_non_physical_sch_component(comp: Component, ctx: _ParseContext) -> bool:
    """Detect schematic-only non-part symbols: title blocks, power/ground net flags, net ports."""
    attrs = comp.attributes
    has_explicit_designator = bool(str(attrs.get("Designator") or "").strip()) or (
        bool(comp.designator) and comp.designator != comp.instance_id
    )

    sym_uuid = str(attrs.get("Symbol") or "")
    sym_info = ctx.symbols_by_uuid.get(sym_uuid)
    if sym_info and sym_info.doc_type_num in NON_PART_SYMBOL_DOCTYPES and not has_explicit_designator:
        return True

    if not has_explicit_designator:
        # Title blocks / drawing borders
        if any(k in attrs for k in ("@Project Name", "Page Size", "Title Block", "Border", "Company")):
            return True
        # Power / GND / global net flags / off-sheet net ports
        if any(k in attrs for k in ("Global Net Name", "Relevance")):
            return True
        # V2 netport / titleblock without Designator attribute (e.g. only Name + ID + Device + Symbol)
        if comp.instance_id and comp.designator == comp.instance_id:
            return True

    return False


def _line_points(record: dict[str, Any]) -> tuple[float, float, float, float] | None:
    coords = [_to_float(record.get(key), math.nan) for key in ("startX", "startY", "endX", "endY")]
    if all(math.isfinite(coord) for coord in coords):
        return coords[0], coords[1], coords[2], coords[3]
    return None


def _outline_path(path: list[Any], group: str) -> list[BoardOutlineSegment]:
    """Decode EasyEDA path commands; open polylines must not be implicitly closed."""
    if not path:
        return []
    if all(isinstance(point, dict) for point in path):
        path = [point.get(key) for point in path for key in ("x", "y")]
    if isinstance(path[0], list):
        if all(isinstance(pair, list) and len(pair) == 2 for pair in path):
            path = [coord for pair in path for coord in pair]
        else:
            return [segment for sub in path if isinstance(sub, list) for segment in _outline_path(sub, group)]
    if path[0] in ("R", "RECT") and len(path) >= 5:
        left, top, width, height = map(_to_float, path[1:5])
        path = [left, top, left + width, top, left + width, top - height, left, top - height, "Z"]
    elif path[0] in ("CIRCLE", "C") and len(path) >= 4:
        center_x, center_y, radius = map(_to_float, path[1:4])
        if radius <= 0:
            return []
        path = [center_x + radius, center_y, "ARC", 180, center_x - radius, center_y,
                "ARC", 180, center_x + radius, center_y]

    segments = []
    start = previous = None
    tokens = iter(path)
    for token in tokens:
        sweep = 0.0
        if token in ("Z", "CLOSE") and start is not None:
            point = start
        else:
            if token in ("L", "LINE"):
                continue
            if token in ("ARC", "A"):
                sweep = _to_float(next(tokens, None))
                token = next(tokens, None)
            elif token == "M":
                start = previous = None
                continue
            point = _to_float(token, math.nan), _to_float(next(tokens, None), math.nan)
            if not all(math.isfinite(coord) for coord in point):
                break
        if previous is None:
            start = point
        elif previous != point:
            segments.append(BoardOutlineSegment(*previous, *point, sweep, group))
        previous = point
    return segments


def _outline_segments(kind: str, record: dict[str, Any], group: str) -> list[BoardOutlineSegment]:
    path = record.get("path", record.get("points"))
    if isinstance(path, list):
        return _outline_path(path, group)
    coords = _line_points(record)
    if kind == "RECT":
        if coords:
            left, top, right, bottom = coords
            return _outline_path(["R", left, top, right - left, top - bottom], group)
        return _outline_path(["R", record.get("x", record.get("startX")), record.get("y", record.get("startY")),
                              record.get("width"), record.get("height")], group)
    if coords:
        sweep = _to_float(record.get("sweepAngle", record.get("angle"))) if kind == "ARC" else 0.0
        return [BoardOutlineSegment(*coords, sweep, group)]
    return []


def _apply_document_records(
    project: ProjectData,
    ctx: _ParseContext,
    records: list[tuple[dict[str, Any], dict[str, Any]]],
    source_name: str,
    doc_kind: str,
    doc_group: str,
) -> None:
    if doc_kind == "sch":
        project.has_schematic = True
    elif doc_kind == "pcb":
        project.has_pcb = True

    doc_comps: list[Component] = []
    doc_comps_by_id: dict[str, Component] = {}
    doc_attrs: list[dict[str, Any]] = []
    pin_by_id: dict[str, tuple[str, float, float, str]] = {}
    wire_lines: list[tuple[str, float, float, float, float]] = []
    net_labels: list[tuple[str, str, float, float]] = []

    for outer, inner in records:
        rec_type = str(outer.get("type") or inner.get("type") or "").upper()
        rec_id = str(outer.get("id") or inner.get("id") or "")

        if doc_kind == "pcb":
            kind = rec_type.removeprefix("PCB_")
            if kind in {"COMPONENT", "LINE", "TRACK", "POLY", "ARC", "RECT", "VIA", "PAD", "STRING", "FILL", "POUR"}:
                project.pcb_primitive_groups.add(doc_group)
            if kind in {"LINE", "POLY", "ARC", "RECT"} and _to_int(inner.get("layerId", inner.get("layer"))) == 11:
                project.board_outline_segments.extend(_outline_segments(kind, inner, doc_group))
                continue

        if rec_type in {"COMPONENT", "SCH_COMPONENT", "PART"}:
            if rec_type == "PART" and "designator" not in inner and "name" not in inner and "title" in inner:
                continue
            raw_attrs = inner.get("attrs") if isinstance(inner.get("attrs"), dict) else {}
            if not raw_attrs and isinstance(inner.get("attributes"), dict):
                raw_attrs = inner["attributes"]

            explicit_des = str(
                inner.get("designator")
                or inner.get("name")
                or raw_attrs.get("Designator")
                or ""
            ).strip()

            comp = Component(
                designator=explicit_des or rec_id,
                value=str(inner.get("value") or raw_attrs.get("Value") or ""),
                footprint=str(inner.get("footprint") or raw_attrs.get("Footprint") or ""),
                lcsc_part=str(
                    _first_not_none(
                        inner.get("lcscPart"),
                        inner.get("lcsc_part"),
                        raw_attrs.get("Supplier Part"),
                        raw_attrs.get("LCSC"),
                        raw_attrs.get("LCSC Part"),
                        default="",
                    )
                ).strip(),
                manufacturer_part=str(
                    inner.get("manufacturerPart")
                    or raw_attrs.get("Manufacturer Part")
                    or ""
                ).strip(),
                category=str(inner.get("category") or raw_attrs.get("Category") or "").strip(),
                sheet=source_name,
                x=_to_float(inner.get("x"), 0.0),
                y=_to_float(inner.get("y"), 0.0),
                dnp=_to_bool(inner.get("dnp"), default=False),
                pins=[str(p) for p in inner.get("pins", [])] if isinstance(inner.get("pins"), list) else [],
                attributes=dict(raw_attrs),
                instance_id=rec_id,
                part_id=str(inner.get("partId") or ""),
                source_doc="pcb" if doc_kind == "pcb" else "sch",
                doc_group=doc_group,
                add_into_bom=_to_bool(raw_attrs.get("Add into BOM"), default=True),
                convert_to_pcb=_to_bool(raw_attrs.get("Convert to PCB"), default=True),
            )
            for ak, av in raw_attrs.items():
                _apply_attr_to_component(comp, ak, av)

            if doc_kind == "pcb":
                comp.pcb_group = doc_group
                comp.has_pcb_pos = all(math.isfinite(_to_float(inner.get(key), math.nan)) for key in ("x", "y"))
                comp.pcb_x, comp.pcb_y = comp.x, comp.y

            if doc_kind == "pcb" and rec_id:
                angle = _to_float(_first_not_none(inner.get("angle"), inner.get("rotation"), default=0.0))
                layer_id = _to_int(_first_not_none(inner.get("layerId"), default=1), default=1)
                ctx.pcb_comp_angle[doc_group, rec_id] = (angle, layer_id)

            doc_comps.append(comp)
            if rec_id:
                doc_comps_by_id[rec_id] = comp

        elif rec_type == "ATTR":
            doc_attrs.append({**inner, "_id": rec_id})

        elif rec_type == "PIN":
            if doc_kind == "sch":
                parent_id = str(inner.get("parentId") or inner.get("componentId") or "")
                px = _to_float(inner.get("x"))
                py = _to_float(inner.get("y"))
                pnum = str(inner.get("num") or inner.get("number") or inner.get("name") or rec_id)
                if rec_id:
                    pin_by_id[rec_id] = (parent_id, px, py, pnum)

        elif rec_type in {"LINE", "TRACK", "PCB_LINE", "PCB_TRACK"}:
            if doc_kind == "sch" and rec_type == "LINE":
                lg = str(inner.get("lineGroup") or "")
                wire_lines.append(
                    (
                        lg,
                        _to_float(inner.get("startX")),
                        _to_float(inner.get("startY")),
                        _to_float(inner.get("endX")),
                        _to_float(inner.get("endY")),
                    )
                )
                continue

            raw_layer = _first_not_none(inner.get("layerId"), inner.get("layer"), default=1)
            layer_id = _to_int(raw_layer, default=1)
            ctx.layer_ids_seen.add(layer_id)
            if not _is_copper_layer(layer_id):
                continue

            net_name = str(_first_not_none(inner.get("netName"), inner.get("net"), default="")).strip()
            raw_width = _first_not_none(
                inner.get("widthMil"),
                inner.get("width_mil"),
                inner.get("width"),
                default=10.0,
            )
            width_mil = _to_float(raw_width, default=10.0)

            coords = _line_points(inner)
            start_x, start_y, end_x, end_y = coords or (0.0, 0.0, 0.0, 0.0)
            raw_length = _first_not_none(inner.get("lengthMil"), inner.get("length_mil"), inner.get("length"))
            if raw_length is not None:
                length_mil = _to_float(raw_length, 0.0)
            else:
                length_mil = round(math.hypot(end_x - start_x, end_y - start_y), 3)

            project.tracks.append(
                Track(
                    primitive_id=rec_id or f"track-{len(project.tracks) + 1}",
                    net_name=net_name,
                    layer=layer_id,
                    width_mil=width_mil,
                    length_mil=length_mil,
                    is_power=bool(inner.get("isPower", False)) or is_power_net(net_name),
                    start_x=start_x, start_y=start_y, end_x=end_x, end_y=end_y,
                    has_geometry=coords is not None and doc_kind == "pcb",
                    pcb_group=doc_group,
                )
            )

        elif rec_type in {"VIA", "PCB_VIA"}:
            net_name = str(_first_not_none(inner.get("netName"), inner.get("net"), default="")).strip()
            raw_drill = _first_not_none(
                inner.get("holeDiameter"),
                inner.get("drillMil"),
                inner.get("drill_mil"),
                inner.get("drill"),
                default=12.0,
            )
            raw_diam = _first_not_none(
                inner.get("viaDiameter"),
                inner.get("diameterMil"),
                inner.get("diameter_mil"),
                inner.get("diameter"),
                default=24.0,
            )
            project.vias.append(
                Via(
                    primitive_id=rec_id or f"via-{len(project.vias) + 1}",
                    net_name=net_name,
                    diameter_mil=_to_float(raw_diam, default=24.0),
                    drill_mil=_to_float(raw_drill, default=12.0),
                    x=_to_float(_first_not_none(inner.get("centerX"), inner.get("x"), default=0.0)),
                    y=_to_float(_first_not_none(inner.get("centerY"), inner.get("y"), default=0.0)),
                    pcb_group=doc_group,
                )
            )

        elif rec_type == "PAD":
            if doc_kind != "pcb":
                continue
            net_name = str(_first_not_none(inner.get("netName"), inner.get("net"), default="")).strip()
            layer_id = _to_int(_first_not_none(inner.get("layerId"), inner.get("layer"), default=1), default=1)
            default_pad = inner.get("defaultPad") if isinstance(inner.get("defaultPad"), dict) else {}
            hole = inner.get("hole") if isinstance(inner.get("hole"), dict) else {}
            project.pads.append(
                Pad(
                    primitive_id=rec_id or f"pad-{len(project.pads) + 1}",
                    net_name=net_name,
                    layer_id=layer_id,
                    num=str(inner.get("num") or ""),
                    center_x=_to_float(_first_not_none(inner.get("centerX"), inner.get("x"), default=0.0)),
                    center_y=_to_float(_first_not_none(inner.get("centerY"), inner.get("y"), default=0.0)),
                    width_mil=_to_float(_first_not_none(default_pad.get("width"), inner.get("width"), default=0.0)),
                    height_mil=_to_float(_first_not_none(default_pad.get("height"), inner.get("height"), default=0.0)),
                    hole_width_mil=_to_float(_first_not_none(hole.get("width"), inner.get("holeDiameter"), default=0.0)),
                    parent_id=str(inner.get("parentId") or inner.get("componentId") or ""),
                    pad_type=str(default_pad.get("padType") or inner.get("padType") or "").upper(),
                    angle_deg=_to_float(inner.get("padAngle", inner.get("angle"))),
                    radius_mil=_to_float(default_pad.get("radius")),
                    pcb_group=doc_group,
                )
            )

        elif rec_type == "PAD_NET":
            pad_net = str(_first_not_none(inner.get("padNet"), inner.get("net"), default="")).strip()
            if pad_net and rec_id.startswith("["):
                try:
                    parts = json.loads(rec_id)
                except json.JSONDecodeError:
                    parts = []
                if isinstance(parts, list) and len(parts) >= 3:
                    comp_ref = str(parts[1]).strip()
                    pin = str(parts[2]).strip()
                    ctx.pending_pad_nets.append((comp_ref, pin, pad_net, source_name, doc_group))

        elif rec_type == "NET":
            net_name = ""
            if rec_id.startswith("["):
                try:
                    parts = json.loads(rec_id)
                    if isinstance(parts, list) and len(parts) >= 2:
                        net_name = str(parts[1]).strip()
                except json.JSONDecodeError:
                    pass
            if not net_name:
                net_name = str(inner.get("net") or inner.get("netName") or "").strip()
            if net_name:
                project.nets.setdefault(net_name, [])

        elif rec_type in {"NET_CONNECTION", "NET_PIN", "PIN_NET"}:
            net_name = str(_first_not_none(inner.get("netName"), inner.get("net"), default="")).strip()
            designator = str(inner.get("designator") or "").strip()
            pin = str(inner.get("pin") or "").strip()
            _add_net_conn(project, ctx, net_name, designator, pin=pin, sheet=source_name)

        elif rec_type == "STRING":
            if doc_kind != "pcb":
                continue
            layer_id = _to_int(_first_not_none(inner.get("layerId"), inner.get("layer"), default=0), default=0)
            text_val = str(inner.get("text") or "").strip()
            if layer_id in SILKSCREEN_LAYER_IDS and text_val:
                project.silkscreen_items.append(
                    SilkscreenItem(
                        primitive_id=rec_id or f"str-{len(project.silkscreen_items) + 1}",
                        layer_id=layer_id,
                        x=_to_float(inner.get("x")),
                        y=_to_float(inner.get("y")),
                        text=text_val,
                        font_size_mil=_to_float(_first_not_none(inner.get("fontSize"), default=40.0), default=40.0),
                        pcb_group=doc_group,
                    )
                )

        elif rec_type == "LAYER_PHYS":
            if rec_id.startswith("["):
                try:
                    parts = json.loads(rec_id)
                    if isinstance(parts, list) and len(parts) >= 2:
                        lid = _to_int(parts[1], default=0)
                        if _is_copper_layer(lid):
                            ctx.layer_ids_seen.add(lid)
                except json.JSONDecodeError:
                    pass

        elif rec_type in {"DESIGN_RULE", "RULE", "BOARD_META"}:
            rules = project.design_rules
            if "minTrackWidthMil" in inner:
                rules.min_track_width_mil = _to_float(inner["minTrackWidthMil"], rules.min_track_width_mil)
            if "minPowerTrackWidthMil" in inner:
                rules.min_power_track_width_mil = _to_float(inner["minPowerTrackWidthMil"], rules.min_power_track_width_mil)
            if "minClearanceMil" in inner:
                rules.min_clearance_mil = _to_float(inner["minClearanceMil"], rules.min_clearance_mil)
            if "minViaDrillMil" in inner:
                rules.min_via_drill_mil = _to_float(inner["minViaDrillMil"], rules.min_via_drill_mil)
            if "minViaDiameterMil" in inner:
                rules.min_via_diameter_mil = _to_float(inner["minViaDiameterMil"], rules.min_via_diameter_mil)
            if "minAnnularRingMil" in inner:
                rules.min_annular_ring_mil = _to_float(inner["minAnnularRingMil"], rules.min_annular_ring_mil)
            if "boardLayers" in inner:
                rules.board_layers = _to_int(inner["boardLayers"], rules.board_layers)
            rules.board_width_mm = _to_float(inner.get("boardWidthMm", inner.get("board_width_mm")), rules.board_width_mm)
            rules.board_height_mm = _to_float(inner.get("boardHeightMm", inner.get("board_height_mm")), rules.board_height_mm)
            if "pcbTitle" in inner:
                project.pcb_title = str(inner["pcbTitle"])
            if "silkscreenOnPadCount" in inner:
                ctx.declared_silk_overlap = _to_int(inner["silkscreenOnPadCount"], 0)
            if isinstance(inner.get("unplacedComponents"), list):
                ctx.declared_unplaced = [str(x) for x in inner["unplacedComponents"]]

        elif rec_type == "META" and doc_kind == "pcb":
            title = inner.get("title") or inner.get("name")
            if title and not project.pcb_title:
                project.pcb_title = str(title)

    # Link ATTR records to parent components
    for attr in doc_attrs:
        parent_id = str(attr.get("parentId") or "")
        key = str(attr.get("key") or "")
        value = attr.get("value")
        val_str = "" if value is None else str(value).strip()

        if parent_id in doc_comps_by_id:
            _apply_attr_to_component(doc_comps_by_id[parent_id], key, value)
        elif parent_id:
            ctx.pending_attrs.append((doc_kind, parent_id, key, value))

        if doc_kind == "pcb":
            layer_id = _to_int(_first_not_none(attr.get("layerId"), default=0), default=0)
            val_visible = _to_bool(attr.get("valueVisible"), default=False)
            if layer_id in SILKSCREEN_LAYER_IDS and val_visible and val_str and attr.get("x") is not None and attr.get("y") is not None:
                project.silkscreen_items.append(
                    SilkscreenItem(
                        primitive_id=str(attr.get("_id") or f"attr-silk-{len(project.silkscreen_items) + 1}"),
                        layer_id=layer_id,
                        x=_to_float(attr.get("x")),
                        y=_to_float(attr.get("y")),
                        text=val_str,
                        font_size_mil=_to_float(_first_not_none(attr.get("fontSize"), default=40.0), default=40.0),
                        pcb_group=doc_group,
                    )
                )
        elif doc_kind == "sch":
            if key.strip().lower() == "net" and val_str:
                net_labels.append((parent_id, val_str, _to_float(attr.get("x")), _to_float(attr.get("y"))))

    # Register physical components into context (filtering non-part title blocks / net flags in SCH)
    for comp in doc_comps:
        if doc_kind == "pcb":
            ctx.pcb_components.append(comp)
            if comp.instance_id:
                ctx.pcb_comp_by_id[comp.instance_id] = comp
        else:
            if _is_non_physical_sch_component(comp, ctx):
                continue
            ctx.sch_components.append(comp)
            if comp.instance_id:
                ctx.sch_comp_by_id[comp.instance_id] = comp

    # Resolve schematic WIRE/LINE + PIN + Net ATTR connectivity when present
    if doc_kind == "sch" and (net_labels or pin_by_id):
        group_points: dict[str, set[tuple[int, int]]] = defaultdict(set)
        for lg, x1, y1, x2, y2 in wire_lines:
            if lg:
                group_points[lg].add(_point_key(x1, y1))
                group_points[lg].add(_point_key(x2, y2))

        point_to_groups: dict[tuple[int, int], set[str]] = defaultdict(set)
        for lg, pts in group_points.items():
            for pt in pts:
                point_to_groups[pt].add(lg)

        group_to_nets: dict[str, set[str]] = defaultdict(set)
        for parent_id, net_name, lx, ly in net_labels:
            if parent_id and parent_id in group_points:
                group_to_nets[parent_id].add(net_name)
            elif parent_id and parent_id in pin_by_id:
                comp_id, _, _, pnum = pin_by_id[parent_id]
                comp = doc_comps_by_id.get(comp_id)
                if comp and not _is_non_physical_sch_component(comp, ctx):
                    _add_net_conn(project, ctx, net_name, comp.designator, pin=pnum, sheet=source_name)
            else:
                for lg in point_to_groups.get(_point_key(lx, ly), ()):
                    group_to_nets[lg].add(net_name)

        visited_groups: set[str] = set()
        for lg in list(group_points):
            if lg in visited_groups:
                continue
            stack = [lg]
            comp_nets: set[str] = set()
            comp_pts: set[tuple[int, int]] = set()
            while stack:
                cur = stack.pop()
                if cur in visited_groups:
                    continue
                visited_groups.add(cur)
                comp_nets.update(group_to_nets.get(cur, ()))
                pts = group_points.get(cur, ())
                comp_pts.update(pts)
                for pt in pts:
                    for nxt in point_to_groups.get(pt, ()):
                        if nxt not in visited_groups:
                            stack.append(nxt)
            if comp_nets:
                for _pin_id, (comp_id, px, py, pnum) in pin_by_id.items():
                    if _point_key(px, py) in comp_pts:
                        comp = doc_comps_by_id.get(comp_id)
                        if comp and not _is_non_physical_sch_component(comp, ctx):
                            for net_name in sorted(comp_nets):
                                _add_net_conn(project, ctx, net_name, comp.designator, pin=pnum, sheet=source_name)


def _enrich_component_from_libraries(comp: Component, ctx: _ParseContext) -> None:
    """Enrich a component with DEVICE META.attributes & FOOTPRINT META.title."""
    dev_uuid = str(comp.attributes.get("Device") or "").strip()
    if not dev_uuid and isinstance(comp.attributes.get("DeviceName"), str):
        dn = comp.attributes["DeviceName"].strip()
        if dn.startswith("{"):
            try:
                dev_uuid = str(json.loads(dn).get("uuid") or "")
            except json.JSONDecodeError:
                pass

    dev = ctx.devices_by_uuid.get(dev_uuid)
    if dev is not None:
        da = dev.attributes
        if not comp.lcsc_part:
            comp.lcsc_part = str(
                _first_not_none(da.get("Supplier Part"), da.get("LCSC"), da.get("LCSC Part"), default="")
            ).strip()
        if not comp.manufacturer_part:
            comp.manufacturer_part = str(_first_not_none(da.get("Manufacturer Part"), da.get("MPN"), default="")).strip()
        if not comp.value:
            comp.value = str(_first_not_none(da.get("Value"), da.get("Name"), dev.title, default="")).strip()
        if not comp.footprint:
            fp_ref = str(_first_not_none(da.get("Footprint"), da.get("Supplier Footprint"), default="")).strip()
            if fp_ref:
                comp.footprint = fp_ref
        if "Add into BOM" not in comp.attributes and "Add into BOM" in da:
            comp.add_into_bom = _to_bool(da.get("Add into BOM"), default=True)
        if "Convert to PCB" not in comp.attributes and "Convert to PCB" in da:
            comp.convert_to_pcb = _to_bool(da.get("Convert to PCB"), default=True)
        if not comp.category:
            comp.category = _infer_category_from_tags(dev.tags, dev.title)

    # Resolve footprint UUID to human-readable title if present in footprint library
    fp_uuid = str(comp.attributes.get("Footprint") or comp.footprint or "").strip()
    if fp_uuid in ctx.footprints_by_uuid:
        fp_info = ctx.footprints_by_uuid[fp_uuid]
        if fp_info.title:
            comp.footprint = fp_info.title
    elif dev is not None and comp.footprint in ctx.footprints_by_uuid:
        fp_info = ctx.footprints_by_uuid[comp.footprint]
        if fp_info.title:
            comp.footprint = fp_info.title


def _instantiate_footprint_pads(project: ProjectData, ctx: _ParseContext) -> None:
    """Transform embedded FOOTPRINT local pads into board coordinates for placed PCB components."""
    existing_parent_ids = {(pad.pcb_group, pad.parent_id) for pad in project.pads if pad.parent_id}
    for comp in ctx.pcb_components:
        if not comp.instance_id or (comp.pcb_group, comp.instance_id) in existing_parent_ids:
            continue
        fp_uuid = str(comp.attributes.get("Footprint") or "").strip()
        if fp_uuid not in ctx.footprints_by_uuid:
            dev = ctx.devices_by_uuid.get(str(comp.attributes.get("Device") or "").strip())
            if dev:
                fp_uuid = str(dev.attributes.get("Footprint") or "").strip()
        fp = ctx.footprints_by_uuid.get(fp_uuid)
        if not fp or not fp.local_pads:
            continue

        angle_deg, comp_layer = ctx.pcb_comp_angle.get((comp.pcb_group, comp.instance_id), (0.0, 1))
        rad = math.radians(angle_deg)
        cos_a, sin_a = math.cos(rad), math.sin(rad)

        for lp in fp.local_pads:
            lx = lp.center_x
            ly = -lp.center_y if comp_layer == 2 else lp.center_y
            bx = comp.x + (lx * cos_a - ly * sin_a)
            by = comp.y + (lx * sin_a + ly * cos_a)
            pad_layer = lp.layer_id
            if comp_layer == 2 and pad_layer in {1, 2}:
                pad_layer = 2 if pad_layer == 1 else 1
            project.pads.append(
                Pad(
                    primitive_id=f"{comp.instance_id}:{lp.primitive_id}",
                    net_name=lp.net_name,
                    layer_id=pad_layer,
                    num=lp.num,
                    center_x=round(bx, 3),
                    center_y=round(by, 3),
                    width_mil=lp.width_mil,
                    height_mil=lp.height_mil,
                    hole_width_mil=lp.hole_width_mil,
                    parent_id=comp.instance_id,
                    designator=comp.designator,
                    pad_type=lp.pad_type,
                    angle_deg=angle_deg + (-lp.angle_deg if comp_layer == 2 else lp.angle_deg),
                    radius_mil=lp.radius_mil,
                    pcb_group=comp.pcb_group,
                )
            )


def _compute_silkscreen_overlaps(project: ProjectData) -> list[SilkscreenOverlap]:
    """Compute real bounding-box overlaps between silkscreen text and same-side PCB pads."""
    overlaps: list[SilkscreenOverlap] = []
    if not project.silkscreen_items or not project.pads:
        return overlaps

    for item in project.silkscreen_items:
        font_sz = max(item.font_size_mil, 10.0)
        text_w = max(font_sz * 0.6 * len(item.text), font_sz)
        text_h = font_sz
        sx1, sy1 = item.x, item.y
        sx2, sy2 = item.x + text_w, item.y + text_h

        for pad in project.pads:
            if item.pcb_group != pad.pcb_group:
                continue
            if item.layer_id == 3 and pad.layer_id not in {1, 12}:
                continue
            if item.layer_id == 4 and pad.layer_id not in {2, 12}:
                continue
            pw = max(pad.width_mil, pad.hole_width_mil)
            ph = max(pad.height_mil, pad.hole_width_mil)
            if pw <= 0 or ph <= 0:
                continue
            if pad.angle_deg % 180 != 0:
                rad = math.radians(pad.angle_deg)
                c_ang, s_ang = abs(math.cos(rad)), abs(math.sin(rad))
                pw, ph = pw * c_ang + ph * s_ang, pw * s_ang + ph * c_ang
            px1, py1 = pad.center_x - pw / 2.0, pad.center_y - ph / 2.0
            px2, py2 = pad.center_x + pw / 2.0, pad.center_y + ph / 2.0
            if sx1 < px2 and sx2 > px1 and sy1 < py2 and sy2 > py1:
                overlaps.append(
                    SilkscreenOverlap(
                        silkscreen_id=item.primitive_id,
                        text=item.text,
                        pad_id=pad.primitive_id,
                        pad_net=pad.net_name,
                        layer_id=item.layer_id,
                    )
                )
    return overlaps


def _finalize_project(project: ProjectData, ctx: _ParseContext) -> None:
    # Apply deferred ATTRs
    for doc_kind, parent_id, key, value in ctx.pending_attrs:
        target = (
            ctx.pcb_comp_by_id.get(parent_id)
            if doc_kind == "pcb"
            else ctx.sch_comp_by_id.get(parent_id)
        )
        if target is None:
            target = ctx.pcb_comp_by_id.get(parent_id) or ctx.sch_comp_by_id.get(parent_id)
        if target is not None:
            _apply_attr_to_component(target, key, value)

    # Enrich all components from DEVICE & FOOTPRINT libraries
    for comp in ctx.sch_components:
        _enrich_component_from_libraries(comp, ctx)
    for comp in ctx.pcb_components:
        _enrich_component_from_libraries(comp, ctx)

    # Set format dialect
    if ctx.has_v3 and ctx.has_v2:
        project.format_dialect = "mixed"
    elif ctx.has_v2:
        project.format_dialect = "v2_array"
    else:
        project.format_dialect = "v3_log"

    # Resolve PAD_NET component instance IDs -> real designators
    by_instance = {(comp.pcb_group, comp.instance_id): comp for comp in ctx.pcb_components}
    pad_nets = {}
    for comp_ref, pin, pad_net, sheet, group in ctx.pending_pad_nets:
        comp = by_instance.get((group, comp_ref)) or ctx.sch_comp_by_id.get(comp_ref)
        designator = comp.designator if comp is not None else comp_ref
        pad_nets[group, comp_ref, pin] = pad_net
        _add_net_conn(project, ctx, pad_net, designator, pin=pin, sheet=sheet)

    # Instantiate board-space footprint pads for real V3 boards
    _instantiate_footprint_pads(project, ctx)

    # Link explicit PCB pad parent designators & emit pad net connections
    for pad in project.pads:
        parent = by_instance.get((pad.pcb_group, pad.parent_id))
        if not pad.designator and pad.parent_id and parent:
            pad.designator = parent.designator
        if pad.parent_id:
            pad.net_name = pad_nets.get((pad.pcb_group, pad.parent_id, pad.num), pad.net_name)
        if pad.net_name and pad.designator:
            _add_net_conn(project, ctx, pad.net_name, pad.designator, pin=pad.num, sheet="pcb")

    # Track per-group schematic & PCB designators (prevents false duplicates across multi-board files & multi-unit parts)
    sch_by_group: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for sc in ctx.sch_components:
        if sc.designator:
            sch_by_group[sc.doc_group or "default_sch"].append((sc.designator, sc.part_id))
    pcb_by_group: dict[str, list[str]] = defaultdict(list)
    for pc in ctx.pcb_components:
        if pc.designator:
            pcb_by_group[pc.doc_group or "default_pcb"].append(pc.designator)

    project.sch_designators_by_group = dict(sch_by_group)
    project.pcb_designators_by_group = dict(pcb_by_group)
    project.sch_designators = [c.designator for c in ctx.sch_components if c.designator]
    project.pcb_designators = [c.designator for c in ctx.pcb_components if c.designator]

    pcb_by_des: dict[str, list[Component]] = defaultdict(list)
    for pc in ctx.pcb_components:
        pcb_by_des[pc.designator].append(pc)

    if ctx.sch_components:
        merged_pcb_des: set[str] = set()
        seen_multi_unit: set[tuple[str, str]] = set()
        for sc in ctx.sch_components:
            # Deduplicate multi-unit symbol sub-parts (e.g. LM358.1 + LM358.2 sharing same symbol base)
            grp = sc.doc_group or "default_sch"
            m_cur = re.match(r"^(.+)\.(\d+)$", sc.part_id.strip()) if sc.part_id else None
            if m_cur and any(
                other is not sc
                and other.designator == sc.designator
                and (other.doc_group or "default_sch") == grp
                and other.part_id
                and other.part_id.strip().startswith(m_cur.group(1) + ".")
                and other.part_id.strip() != sc.part_id.strip()
                for other in ctx.sch_components
            ):
                if (grp, sc.designator) in seen_multi_unit:
                    continue
                seen_multi_unit.add((grp, sc.designator))

            matches = pcb_by_des.get(sc.designator, [])
            if matches:
                pc = matches[0]
                merged_pcb_des.add(sc.designator)
                if not sc.footprint and pc.footprint:
                    sc.footprint = pc.footprint
                if not sc.value and pc.value:
                    sc.value = pc.value
                if not sc.lcsc_part and pc.lcsc_part:
                    sc.lcsc_part = pc.lcsc_part
                sc.pcb_x, sc.pcb_y = pc.pcb_x, pc.pcb_y
                sc.has_pcb_pos = pc.has_pcb_pos
                sc.pcb_group = pc.pcb_group
                for key, value in pc.attributes.items():
                    if is_ignore_attribute(key):
                        sc.attributes[key] = f"{sc.attributes[key]},{value}" if key in sc.attributes else value
                sc.source_doc = "merged"
            project.components.append(sc)
        for pc in ctx.pcb_components:
            if pc.designator not in merged_pcb_des:
                project.components.append(pc)
    else:
        project.components.extend(ctx.pcb_components)

    # Compute real unplaced components from Sch vs PCB reconciliation
    if project.has_schematic and project.has_pcb:
        pcb_set = set(project.pcb_designators)
        seen_unplaced: set[str] = set()
        unplaced: list[str] = []
        for sc in ctx.sch_components:
            if sc.dnp or not sc.convert_to_pcb:
                continue
            if sc.designator not in pcb_set and sc.designator not in seen_unplaced:
                seen_unplaced.add(sc.designator)
                unplaced.append(sc.designator)
        project.unplaced_components = unplaced
    elif ctx.declared_unplaced:
        project.unplaced_components = list(ctx.declared_unplaced)

    # Real geometric silkscreen-on-pad overlaps
    overlaps = _compute_silkscreen_overlaps(project)
    project.silkscreen_overlaps = overlaps
    if overlaps or (project.silkscreen_items and project.pads):
        project.silkscreen_on_pad_count = len(overlaps)
    elif ctx.declared_silk_overlap is not None:
        project.silkscreen_on_pad_count = ctx.declared_silk_overlap

    copper_seen = [lid for lid in ctx.layer_ids_seen if _is_copper_layer(lid)]
    if len(copper_seen) > project.design_rules.board_layers:
        project.design_rules.board_layers = len(copper_seen)

    if not project.components and not project.tracks and not project.vias and not project.pads:
        project.warnings.append("工程中未解析到任何器件、走线、焊盘或过孔，请确认文件是否为空或版本格式不匹配。")


def _is_simulation_path(rel_name: str) -> bool:
    parts = [p.lower() for p in Path(rel_name).parts]
    return any(p.startswith("simulation") or p.startswith("simulide") or p.startswith("ngspice") for p in parts)


def _parse_and_apply_file(project: ProjectData, ctx: _ParseContext, rel_name: str, text: str) -> None:
    if _is_simulation_path(rel_name):
        project.warnings.append(f"已跳过仿真文档 `{rel_name}`（不计入物理 PCB 器件对账）。")
        return

    stripped = text.strip()
    lower = rel_name.lower()

    if lower.endswith((".esch", ".epcb")) and "||" not in stripped and stripped.startswith("["):
        doc_type, records = parse_v2_array_records(text)
        ctx.has_v2 = True
        doc_kind = _infer_doc_kind(rel_name, doc_type)
        if doc_kind in {"sch", "pcb", "cfg"}:
            _apply_document_records(project, ctx, records, rel_name, doc_kind, _doc_group_name(rel_name, doc_kind))
        project.files_parsed.append(rel_name)
        return

    if "||" not in stripped and any(l.strip().startswith('["') for l in stripped.splitlines()[:20]):
        doc_type, records = parse_v2_array_records(text)
        ctx.has_v2 = True
        doc_kind = _infer_doc_kind(rel_name, doc_type)
        if doc_kind in {"sch", "pcb", "cfg"}:
            _apply_document_records(project, ctx, records, rel_name, doc_kind, _doc_group_name(rel_name, doc_kind))
        project.files_parsed.append(rel_name)
        return

    # V3 log format (possibly multi-subdocument .esch2 / .epcb2 / .epru)
    subdocs = parse_log_subdocs(text)
    ctx.has_v3 = True
    for sd in subdocs:
        project.ticket_deletions += sd.deletions
        if sd.deleted:
            continue
        if sd.doc_type in {"SYMBOL", "FOOTPRINT", "DEVICE"}:
            _register_library_subdoc(ctx, sd)

    for idx, sd in enumerate(subdocs):
        if sd.deleted:
            continue
        doc_kind = _infer_doc_kind(rel_name, sd.doc_type)
        if doc_kind == "sim":
            project.warnings.append(f"已跳过仿真子文档 `{rel_name}` ({sd.doc_type})。")
            continue
        if doc_kind not in {"sch", "pcb", "cfg"}:
            continue
        # For unified .epru archives with multiple PCB/SCH_PAGE subdocs, distinguish PCB groups by subdoc uuid
        if lower.endswith(".epru") and doc_kind == "pcb":
            grp = f"{rel_name}#{sd.uuid or idx}"
        elif lower.endswith(".epru") and doc_kind == "sch":
            grp = rel_name
        else:
            grp = _doc_group_name(rel_name, doc_kind)
        _apply_document_records(project, ctx, sd.records, rel_name, doc_kind, grp)

    project.files_parsed.append(rel_name)


def _ingest_v2_manifest_libraries(meta: dict[str, Any], ctx: _ParseContext) -> None:
    """Populate device & footprint lookup maps from V2 project.json."""
    devices = meta.get("devices")
    if isinstance(devices, dict):
        for uuid_str, info in devices.items():
            if not isinstance(info, dict):
                continue
            attrs = info.get("attributes") if isinstance(info.get("attributes"), dict) else {}
            raw_tags = info.get("tags")
            tags: list[str] = []
            if isinstance(raw_tags, list):
                tags = [str(t) for t in raw_tags]
            elif isinstance(raw_tags, dict):
                for v in raw_tags.values():
                    if isinstance(v, list):
                        tags.extend(str(x) for x in v)
            ctx.devices_by_uuid[str(uuid_str)] = _DeviceLibInfo(
                uuid=str(uuid_str),
                title=str(info.get("title") or ""),
                tags=tags,
                attributes=dict(attrs),
            )
    footprints = meta.get("footprints")
    if isinstance(footprints, dict):
        for uuid_str, info in footprints.items():
            if isinstance(info, dict):
                ctx.footprints_by_uuid[str(uuid_str)] = _FootprintLibInfo(
                    uuid=str(uuid_str),
                    title=str(info.get("title") or ""),
                )


def _load_eprj3_dir(path: Path) -> ProjectData:
    eprj_files = sorted(path.glob("*.eprj3"))
    meta: dict[str, Any] = {}
    project_name = path.name
    version = "3.0"
    if eprj_files:
        try:
            meta = json.loads(eprj_files[0].read_text(encoding="utf-8"))
            project_name = str(meta.get("name") or meta.get("title") or project_name)
            version = str(meta.get("version") or meta.get("format") or version)
        except json.JSONDecodeError as exc:
            raise ProjectParseError(f"无法解析工程索引文件 {eprj_files[0].name}: {exc}") from exc

    project = ProjectData(
        name=project_name,
        source_path=str(path),
        source_format="eprj3",
        version=version,
    )
    if eprj_files:
        project.files_parsed.append(eprj_files[0].name)

    design_files = sorted(
        p
        for p in path.rglob("*")
        if p.is_file()
        and p.name.lower().endswith(DESIGN_FILE_EXTS)
        and ".jlc-guard-snapshots" not in p.relative_to(path).parts
        and ".git" not in p.relative_to(path).parts
    )
    if not design_files and not eprj_files:
        raise ProjectParseError(
            f"目录 {path} 中未找到 .eprj3、.esch2/.esch 或 .epcb2/.epcb 文件，请确认是否为有效的嘉立创EDA专业版工程目录。"
        )

    ctx = _ParseContext()
    for file_path in design_files:
        rel = file_path.relative_to(path).as_posix()
        text = file_path.read_text(encoding="utf-8", errors="replace")
        _parse_and_apply_file(project, ctx, rel, text)

    _finalize_project(project, ctx)
    return project


def _read_zip_member(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    archive_name: str,
    remaining_budget: int,
) -> bytes:
    """Safely stream-read a ZIP member with uncompressed size budget and clean error wrapping."""
    limit = min(MAX_ARCHIVE_ENTRY_BYTES, remaining_budget)
    if info.file_size > limit:
        raise ProjectParseError(
            f"压缩包 {archive_name} 条目 `{info.filename}` 解压大小超过安全上限（最大 {MAX_ARCHIVE_UNCOMPRESSED_BYTES // (1024 * 1024)} MB）。"
        )
    chunks: list[bytes] = []
    read_total = 0
    try:
        with zf.open(info, "r") as stream:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                read_total += len(chunk)
                if read_total > limit:
                    raise ProjectParseError(
                        f"压缩包 {archive_name} 条目 `{info.filename}` 实际解压大小超过安全上限（疑似 Zip Bomb）。"
                    )
                chunks.append(chunk)
    except ProjectParseError:
        raise
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, OSError) as exc:
        raise ProjectParseError(f"压缩包 {archive_name} 条目 `{info.filename}` 损坏或无法解压: {exc}") from exc
    return b"".join(chunks)


def _load_epro_archive(path: Path) -> ProjectData:
    if not zipfile.is_zipfile(path):
        raise ProjectParseError(
            f"文件 {path.name} 不是有效的 .epro / .epro2 / ZIP 压缩包（可能已损坏、截断或为 Git LFS 指针文件）。"
        )

    try:
        zf_ctx = zipfile.ZipFile(path, "r")
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError) as exc:
        raise ProjectParseError(f"无法打开压缩包 {path.name}: {exc}") from exc

    with zf_ctx as zf:
        infos = zf.infolist()
        if not infos:
            raise ProjectParseError(f"压缩包 {path.name} 为空。")
        if len(infos) > MAX_ARCHIVE_ENTRIES:
            raise ProjectParseError(f"压缩包 {path.name} 包含条目数超过安全上限（{MAX_ARCHIVE_ENTRIES}）。")

        info_by_name = {info.filename: info for info in infos}
        names = [info.filename for info in infos]

        has_manifest = any(
            n.lower().endswith(MANIFEST_NAMES) or n.lower().endswith(".eprj3")
            for n in names
        )
        has_design = any(n.lower().endswith(DESIGN_FILE_EXTS) for n in names)
        if not has_manifest and not has_design:
            raise ProjectParseError(
                f"压缩包 {path.name} 缺少 project.json/project2.json、.eprj3 或 .epru/.esch2/.esch/.epcb2/.epcb 设计文件。"
            )

        remaining_budget = MAX_ARCHIVE_UNCOMPRESSED_BYTES
        project_name = path.stem
        version = "3.0" if path.suffix.lower() == ".epro2" else "2.0"
        ctx = _ParseContext()
        for name in names:
            if name.lower().endswith(MANIFEST_NAMES) or name.lower().endswith(".eprj3"):
                raw_bytes = _read_zip_member(zf, info_by_name[name], path.name, remaining_budget)
                remaining_budget -= len(raw_bytes)
                try:
                    meta = json.loads(raw_bytes.decode("utf-8"))
                    if not isinstance(meta, dict):
                        raise ProjectParseError(f"清单文件 {name} 根对象无效。")
                    project_name = str(meta.get("name") or meta.get("title") or project_name)
                    version = str(meta.get("editorVersion") or meta.get("version") or version)
                    _ingest_v2_manifest_libraries(meta, ctx)
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ProjectParseError(f"清单文件 {name} 损坏: {exc}") from exc
                break

        project = ProjectData(
            name=project_name,
            source_path=str(path),
            source_format="epro2" if path.suffix.lower() == ".epro2" else "epro",
            version=version,
        )

        for name in sorted(names):
            if name.lower().endswith(DESIGN_FILE_EXTS):
                raw_bytes = _read_zip_member(zf, info_by_name[name], path.name, remaining_budget)
                remaining_budget -= len(raw_bytes)
                raw = raw_bytes.decode("utf-8", errors="replace")
                _parse_and_apply_file(project, ctx, name, raw)

    _finalize_project(project, ctx)
    return project


def project_directory(path: Path) -> Path:
    """Resolve the project root for a directory, index, archive or nested EDA document."""
    if path.is_dir():
        return path
    if path.suffix.lower() in DESIGN_FILE_EXTS:
        for directory in path.resolve().parents:
            if directory.suffix.lower() == ".eprj3" or any(directory.glob("*.eprj3")):
                return directory
        raise ProjectParseError(f"未找到包含 {path} 的 .eprj3 工程。")
    return path.parent


def load_project(target: str | Path) -> ProjectData:
    """Load an EasyEDA Pro project from a `.eprj3` directory or `.epro`/`.epro2`/`.zip` archive."""
    path = Path(target)
    if not path.exists():
        raise ProjectParseError(f"工程路径不存在: {path}")

    if path.is_dir():
        return _load_eprj3_dir(path)

    if path.is_file():
        if path.suffix.lower() == ".eprj3" or path.suffix.lower() in DESIGN_FILE_EXTS:
            return _load_eprj3_dir(project_directory(path))
        if path.suffix.lower() in {".epro", ".epro2", ".zip"}:
            return _load_epro_archive(path)
        raise ProjectParseError(
            f"不支持的文件格式: {path.suffix}（仅支持 .eprj3 工程目录、.eprj3 索引文件或 .epro/.epro2/.zip 归档包）。"
        )

    raise ProjectParseError(f"无法识别的路径类型: {path}")
