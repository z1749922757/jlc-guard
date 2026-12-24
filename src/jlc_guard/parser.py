"""Parser for EasyEDA Pro / JLCEDA Pro projects (.eprj3 folders and .epro/.epro2/.zip archives).

Supports:
- Official EasyEDA Pro V3 `outer||inner|` append-only eventual-consistency log format
  (DOCHEAD, COMPONENT, ATTR, LINE, VIA, PAD, PAD_NET, NET, WIRE, PIN, STRING, LAYER_PHYS, RULE)
  with ticket ordering and `||""|` / empty deletion tombstones.
- EasyEDA Pro V2 array-line format (`.esch` / `.epcb` inside legacy `.epro` archives).
- Real schematic-to-PCB component reconciliation (unplaced components).
- Real geometric bounding-box overlap detection between silkscreen text and PCB pads.
"""

from __future__ import annotations

import json
import math
import re
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .models import (
    Component,
    DesignRules,
    NetConnection,
    Pad,
    ProjectData,
    SilkscreenItem,
    SilkscreenOverlap,
    Track,
    Via,
)

POWER_NET_RE = re.compile(
    r"^(VCC|VDD|VBUS|VBAT|VSYS|VIN|VOUT|3V3|3\.3V|5V|5\.0V|1V8|1\.8V|12V|24V|\+3V3|\+5V|\+12V|AVDD|DVDD|PVDD)",
    re.IGNORECASE,
)

DESIGN_FILE_EXTS = (".esch2", ".epcb2", ".ecfg", ".esch", ".epcb")
COPPER_LAYER_IDS = {1, 2} | set(range(15, 47))
SILKSCREEN_LAYER_IDS = {3, 4}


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
        return float(value)
    except (TypeError, ValueError):
        return default


def _to_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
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


def parse_log_records(text: str) -> tuple[str | None, list[tuple[dict[str, Any], dict[str, Any]]], int]:
    """Parse EasyEDA Pro's `outer||inner|` log format with ticket consistency & deletions.

    Returns:
        (doc_type, resolved_records, deletion_count)
    """
    stripped = text.strip()
    if not stripped:
        return None, [], 0

    # Fallback: standalone JSON document/array
    if stripped.startswith("[") or (stripped.startswith("{") and "||" not in stripped):
        try:
            payload = json.loads(stripped)
            if isinstance(payload, list):
                out = [(item, item) for item in payload if isinstance(item, dict)]
                return None, out, 0
            if isinstance(payload, dict):
                return None, [(payload, payload)], 0
        except json.JSONDecodeError:
            pass

    doc_type: str | None = None
    # Keyed by (record_type, record_id) -> (ticket, seq, outer, inner)
    state: dict[tuple[str, str], tuple[int, int, dict[str, Any], dict[str, Any]]] = {}
    anonymous: list[tuple[dict[str, Any], dict[str, Any]]] = []
    deletions = 0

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
        rec_id = outer.get("id")
        rec_id_str = "" if rec_id is None else str(rec_id)
        ticket = _to_int(outer.get("ticket"), default=0)

        # Tombstone / deletion payload: empty, `""`, or `null`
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
                # Non-dict inner record (e.g., list payload) — wrap safely
                inner = {"value": parsed_inner}

        if rec_type == "DOCHEAD" and inner is not None:
            dt = inner.get("docType")
            if dt:
                doc_type = str(dt).upper()
            continue

        if rec_type == "META" and inner is not None and doc_type is None:
            dt = inner.get("docType")
            if dt:
                doc_type = str(dt).upper()

        if not rec_id_str:
            if not is_deletion and inner is not None:
                anonymous.append((outer, inner))
            continue

        key = (rec_type, rec_id_str)
        existing = state.get(key)
        if existing is not None:
            existing_ticket = existing[0]
            if ticket < existing_ticket:
                continue

        if is_deletion:
            if existing is not None:
                del state[key]
                deletions += 1
            else:
                # Record deletion marker only if no older record exists
                deletions += 1
            continue

        if inner is not None:
            state[key] = (ticket, seq, outer, inner)

    ordered = sorted(state.values(), key=lambda item: item[1])
    resolved = [(outer, inner) for _, _, outer, inner in ordered]
    resolved.extend(anonymous)
    return doc_type, resolved, deletions


def parse_log_lines(text: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Backward-compatible helper returning resolved `(outer, inner)` records."""
    _, records, _ = parse_log_records(text)
    return records


def parse_v2_array_records(text: str) -> tuple[str | None, list[tuple[dict[str, Any], dict[str, Any]]]]:
    """Parse EasyEDA Pro V2 `.esch` / `.epcb` JSON-array-per-line records."""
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

        if rec_type == "COMPONENT" and len(arr) >= 2:
            comp_id = str(arr[1])
            x = _to_float(arr[3] if len(arr) > 3 else 0.0)
            y = _to_float(arr[4] if len(arr) > 4 else 0.0)
            layer_id = _to_int(arr[2] if len(arr) > 2 else 1, default=1)
            records.append(
                (
                    {"type": "COMPONENT", "id": comp_id},
                    {"x": x, "y": y, "layerId": layer_id, "attrs": {}},
                )
            )
        elif rec_type == "ATTR" and len(arr) >= 5:
            attr_id = str(arr[1])
            parent_id = str(arr[2])
            layer_id = _to_int(arr[3], default=0)
            # Support both [ATTR, id, parentId, layerId, key, value, ...]
            # and [ATTR, id, parentId, key, value, ...] variants.
            if isinstance(arr[3], str) and not arr[3].lstrip("-").isdigit():
                key = str(arr[3])
                value = arr[4]
                layer_id = 0
                x = _to_float(arr[5] if len(arr) > 5 else None, default=0.0)
                y = _to_float(arr[6] if len(arr) > 6 else None, default=0.0)
                visible = _to_bool(arr[7] if len(arr) > 7 else False, default=False)
                font_size = _to_float(arr[8] if len(arr) > 8 else 40.0, default=40.0)
            elif len(arr) >= 6:
                key = str(arr[4])
                value = arr[5]
                x = _to_float(arr[6] if len(arr) > 6 else None, default=0.0)
                y = _to_float(arr[7] if len(arr) > 7 else None, default=0.0)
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
        elif rec_type == "LINE" and len(arr) >= 9:
            # ["LINE", id, netName, layerId, startX, startY, endX, endY, width]
            records.append(
                (
                    {"type": "LINE", "id": str(arr[1])},
                    {
                        "netName": str(arr[2] or ""),
                        "layerId": _to_int(arr[3], default=1),
                        "startX": _to_float(arr[4]),
                        "startY": _to_float(arr[5]),
                        "endX": _to_float(arr[6]),
                        "endY": _to_float(arr[7]),
                        "width": _to_float(arr[8]),
                    },
                )
            )
        elif rec_type == "VIA" and len(arr) >= 8:
            # ["VIA", id, netName, centerX, centerY, holeDiameter, viaDiameter, ...]
            records.append(
                (
                    {"type": "VIA", "id": str(arr[1])},
                    {
                        "netName": str(arr[2] or ""),
                        "centerX": _to_float(arr[3]),
                        "centerY": _to_float(arr[4]),
                        "holeDiameter": _to_float(arr[5]),
                        "viaDiameter": _to_float(arr[6]),
                    },
                )
            )
        elif rec_type == "PAD" and len(arr) >= 10:
            # ["PAD", id, parentId, netName, layerId, num, centerX, centerY, width, height, (holeW)]
            hole_w = _to_float(arr[10] if len(arr) > 10 else 0.0)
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
                        "defaultPad": {"width": _to_float(arr[8]), "height": _to_float(arr[9])},
                        "hole": {"width": hole_w, "height": hole_w},
                    },
                )
            )
        elif rec_type == "STRING" and len(arr) >= 6:
            # ["STRING", id, layerId, x, y, text, (fontSize)]
            records.append(
                (
                    {"type": "STRING", "id": str(arr[1])},
                    {
                        "layerId": _to_int(arr[2], default=3),
                        "x": _to_float(arr[3]),
                        "y": _to_float(arr[4]),
                        "text": str(arr[5] or ""),
                        "fontSize": _to_float(arr[6] if len(arr) > 6 else 40.0, default=40.0),
                    },
                )
            )
        elif rec_type == "NET" and len(arr) >= 2:
            records.append(({"type": "NET", "id": json.dumps(["NET", str(arr[1])])}, {"net": str(arr[1])}))
        elif rec_type == "PAD_NET" and len(arr) >= 5:
            # ["PAD_NET", designator, pin, padId, padNet]
            records.append(
                (
                    {"type": "PAD_NET", "id": json.dumps(["PAD_NET", str(arr[1]), str(arr[2]), str(arr[3])])},
                    {"padNet": str(arr[4] or "")},
                )
            )
    return doc_type, records


@dataclass
class _ParseContext:
    sch_components: list[Component] = field(default_factory=list)
    pcb_components: list[Component] = field(default_factory=list)
    sch_comp_by_id: dict[str, Component] = field(default_factory=dict)
    pcb_comp_by_id: dict[str, Component] = field(default_factory=dict)
    pending_attrs: list[tuple[str, str, str, Any]] = field(default_factory=list)
    net_conn_set: set[tuple[str, str, str]] = field(default_factory=set)
    layer_ids_seen: set[int] = field(default_factory=set)
    declared_unplaced: list[str] = field(default_factory=list)
    declared_silk_overlap: int | None = None
    has_v3: bool = False
    has_v2: bool = False


def _infer_doc_kind(source_name: str, doc_type: str | None) -> str:
    if doc_type:
        if "PCB" in doc_type or "FOOTPRINT" in doc_type:
            return "pcb"
        if "SCH" in doc_type or "SHEET" in doc_type or "SYMBOL" in doc_type:
            return "sch"
    lower = source_name.lower()
    if lower.endswith((".epcb2", ".epcb")):
        return "pcb"
    if lower.endswith((".esch2", ".esch")):
        return "sch"
    return "cfg"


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
    elif kl == "footprint" and val_str:
        comp.footprint = val_str
    elif kl in {"supplier part", "lcsc", "lcsc part"}:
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


def _apply_document_records(
    project: ProjectData,
    ctx: _ParseContext,
    records: list[tuple[dict[str, Any], dict[str, Any]]],
    source_name: str,
    doc_kind: str,
) -> None:
    if doc_kind == "sch":
        project.has_schematic = True
    elif doc_kind == "pcb":
        project.has_pcb = True

    doc_comps_by_id: dict[str, Component] = {}
    doc_attrs: list[dict[str, Any]] = []
    # Schematic topology structures (scoped per sheet)
    pin_by_id: dict[str, tuple[str, float, float, str]] = {}  # id -> (parent_comp_id, x, y, pin_num)
    wire_lines: list[tuple[str, float, float, float, float]] = []  # (lineGroup, x1, y1, x2, y2)
    net_labels: list[tuple[str, str, float, float]] = []  # (parentId, net_name, x, y)

    for outer, inner in records:
        rec_type = str(outer.get("type") or inner.get("type") or "").upper()
        rec_id = str(outer.get("id") or inner.get("id") or "")

        if rec_type in {"COMPONENT", "SCH_COMPONENT", "PART"}:
            # Skip official SCH `PART` sub-part title declarations like {"title": "part.1"}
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
                source_doc="pcb" if doc_kind == "pcb" else "sch",
                add_into_bom=_to_bool(raw_attrs.get("Add into BOM"), default=True),
                convert_to_pcb=_to_bool(raw_attrs.get("Convert to PCB"), default=True),
            )
            # Apply any extra attribute keys from inline attrs dict
            for ak, av in raw_attrs.items():
                _apply_attr_to_component(comp, ak, av)

            if doc_kind == "pcb":
                ctx.pcb_components.append(comp)
                if rec_id:
                    ctx.pcb_comp_by_id[rec_id] = comp
            else:
                ctx.sch_components.append(comp)
                if rec_id:
                    ctx.sch_comp_by_id[rec_id] = comp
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

            # PCB track (or legacy TRACK/PCB_TRACK record)
            raw_layer = _first_not_none(inner.get("layerId"), inner.get("layer"), default=1)
            layer_id = _to_int(raw_layer, default=1)
            ctx.layer_ids_seen.add(layer_id)
            if rec_type == "LINE" and not _is_copper_layer(layer_id):
                continue

            net_name = str(_first_not_none(inner.get("netName"), inner.get("net"), default="")).strip()
            raw_width = _first_not_none(
                inner.get("widthMil"),
                inner.get("width_mil"),
                inner.get("width"),
                default=10.0,
            )
            width_mil = _to_float(raw_width, default=10.0)

            raw_length = _first_not_none(inner.get("lengthMil"), inner.get("length_mil"), inner.get("length"))
            if raw_length is not None:
                length_mil = _to_float(raw_length, 0.0)
            elif all(k in inner for k in ("startX", "startY", "endX", "endY")):
                dx = _to_float(inner.get("endX")) - _to_float(inner.get("startX"))
                dy = _to_float(inner.get("endY")) - _to_float(inner.get("startY"))
                length_mil = round(math.hypot(dx, dy), 3)
            else:
                length_mil = 0.0

            project.tracks.append(
                Track(
                    primitive_id=rec_id or f"track-{len(project.tracks) + 1}",
                    net_name=net_name,
                    layer=layer_id,
                    width_mil=width_mil,
                    length_mil=length_mil,
                    is_power=bool(inner.get("isPower", False)) or is_power_net(net_name),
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
                )
            )

        elif rec_type == "PAD":
            net_name = str(_first_not_none(inner.get("netName"), inner.get("net"), default="")).strip()
            layer_id = _to_int(_first_not_none(inner.get("layerId"), inner.get("layer"), default=1), default=1)
            default_pad = inner.get("defaultPad") if isinstance(inner.get("defaultPad"), dict) else {}
            hole = inner.get("hole") if isinstance(inner.get("hole"), dict) else {}
            pad = Pad(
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
            )
            project.pads.append(pad)

        elif rec_type == "PAD_NET":
            # Official V3 example: id='["PAD_NET","U1","1","pad1"]', inner={"padNet":"VCC"}
            pad_net = str(_first_not_none(inner.get("padNet"), inner.get("net"), default="")).strip()
            if pad_net and rec_id.startswith("["):
                try:
                    parts = json.loads(rec_id)
                except json.JSONDecodeError:
                    parts = []
                if isinstance(parts, list) and len(parts) >= 3:
                    des = str(parts[1]).strip()
                    pin = str(parts[2]).strip()
                    _add_net_conn(project, ctx, pad_net, des, pin=pin, sheet=source_name)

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
            if "boardWidthMm" in inner:
                rules.board_width_mm = _to_float(inner["boardWidthMm"], rules.board_width_mm)
            if "boardHeightMm" in inner:
                rules.board_height_mm = _to_float(inner["boardHeightMm"], rules.board_height_mm)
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

    # Link ATTR records to parent components (and collect visible silkscreen ATTR & schematic Net labels)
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
                    )
                )
        elif doc_kind == "sch":
            if key.strip().lower() == "net" and val_str:
                net_labels.append((parent_id, val_str, _to_float(attr.get("x")), _to_float(attr.get("y"))))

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
                if comp:
                    _add_net_conn(project, ctx, net_name, comp.designator, pin=pnum, sheet=source_name)
            else:
                for lg in point_to_groups.get(_point_key(lx, ly), ()):
                    group_to_nets[lg].add(net_name)

        # Union connected wire groups sharing coordinates
        visited_groups: set[str] = set()
        for lg in list(group_points):
            if lg in visited_groups:
                continue
            stack = [lg]
            comp_groups: set[str] = set()
            comp_nets: set[str] = set()
            comp_pts: set[tuple[int, int]] = set()
            while stack:
                cur = stack.pop()
                if cur in visited_groups:
                    continue
                visited_groups.add(cur)
                comp_groups.add(cur)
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
                        if comp:
                            for net_name in sorted(comp_nets):
                                _add_net_conn(project, ctx, net_name, comp.designator, pin=pnum, sheet=source_name)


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
            # Top silkscreen (3) overlaps top SMD (1) or multi-layer PTH (12)
            # Bottom silkscreen (4) overlaps bottom SMD (2) or multi-layer PTH (12)
            if item.layer_id == 3 and pad.layer_id not in {1, 12}:
                continue
            if item.layer_id == 4 and pad.layer_id not in {2, 12}:
                continue
            pw = max(pad.width_mil, pad.hole_width_mil)
            ph = max(pad.height_mil, pad.hole_width_mil)
            if pw <= 0 or ph <= 0:
                continue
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
    # Apply any deferred ATTR records (e.g., cross-file)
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

    # Set format dialect
    if ctx.has_v3 and ctx.has_v2:
        project.format_dialect = "mixed"
    elif ctx.has_v2:
        project.format_dialect = "v2_array"
    else:
        project.format_dialect = "v3_log"

    # Link pad parent designators and emit pad net connections
    for pad in project.pads:
        if pad.parent_id and pad.parent_id in ctx.pcb_comp_by_id:
            pad.designator = ctx.pcb_comp_by_id[pad.parent_id].designator
        if pad.net_name and pad.designator:
            _add_net_conn(project, ctx, pad.net_name, pad.designator, pin=pad.num, sheet="pcb")

    # Preserve ALL schematic instances (no designator deduplication!) so JLC-ERC-001 works
    project.sch_designators = [c.designator for c in ctx.sch_components if c.designator]
    project.pcb_designators = [c.designator for c in ctx.pcb_components if c.designator]

    pcb_by_des: dict[str, list[Component]] = defaultdict(list)
    for pc in ctx.pcb_components:
        pcb_by_des[pc.designator].append(pc)

    if ctx.sch_components:
        merged_pcb_des: set[str] = set()
        for sc in ctx.sch_components:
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
                sc.source_doc = "merged"
            project.components.append(sc)
        # Keep any extra PCB-only components not present in schematic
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

    # Compute real geometric silkscreen-on-pad overlaps (fall back to declared only if no items/pads)
    overlaps = _compute_silkscreen_overlaps(project)
    project.silkscreen_overlaps = overlaps
    if overlaps or (project.silkscreen_items and project.pads):
        project.silkscreen_on_pad_count = len(overlaps)
    elif ctx.declared_silk_overlap is not None:
        project.silkscreen_on_pad_count = ctx.declared_silk_overlap

    # Infer copper layer count when >2 layers are seen
    copper_seen = [lid for lid in ctx.layer_ids_seen if _is_copper_layer(lid)]
    if len(copper_seen) > project.design_rules.board_layers:
        project.design_rules.board_layers = len(copper_seen)

    if not project.components and not project.tracks and not project.vias and not project.pads:
        project.warnings.append("工程中未解析到任何器件、走线、焊盘或过孔，请确认文件是否为空或版本格式不匹配。")


def _parse_and_apply_file(project: ProjectData, ctx: _ParseContext, rel_name: str, text: str) -> None:
    stripped = text.strip()
    lower = rel_name.lower()

    if lower.endswith((".esch", ".epcb")) and "||" not in stripped and stripped.startswith("["):
        doc_type, records = parse_v2_array_records(text)
        ctx.has_v2 = True
    elif "||" not in stripped and any(l.strip().startswith('["') for l in stripped.splitlines()[:20]):
        doc_type, records = parse_v2_array_records(text)
        ctx.has_v2 = True
    else:
        doc_type, records, dels = parse_log_records(text)
        project.ticket_deletions += dels
        ctx.has_v3 = True

    doc_kind = _infer_doc_kind(rel_name, doc_type)
    _apply_document_records(project, ctx, records, rel_name, doc_kind)
    project.files_parsed.append(rel_name)


def _load_eprj3_dir(path: Path) -> ProjectData:
    eprj_files = sorted(path.glob("*.eprj3"))
    meta: dict[str, Any] = {}
    project_name = path.name
    version = "3.0"
    if eprj_files:
        try:
            meta = json.loads(eprj_files[0].read_text(encoding="utf-8"))
            project_name = str(meta.get("name") or meta.get("title") or project_name)
            version = str(meta.get("version") or version)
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
        p for p in path.rglob("*") if p.is_file() and p.name.lower().endswith(DESIGN_FILE_EXTS)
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


def _load_epro_archive(path: Path) -> ProjectData:
    if not zipfile.is_zipfile(path):
        raise ProjectParseError(
            f"文件 {path.name} 不是有效的 .epro / ZIP 压缩包（可能已损坏或截断）。"
        )

    with zipfile.ZipFile(path, "r") as zf:
        names = zf.namelist()
        if not names:
            raise ProjectParseError(f"压缩包 {path.name} 为空。")

        has_manifest = any(n.lower().endswith(("project.json", ".eprj3")) for n in names)
        has_design = any(n.lower().endswith(DESIGN_FILE_EXTS) for n in names)
        if not has_manifest and not has_design:
            raise ProjectParseError(
                f"压缩包 {path.name} 缺少 project.json、.eprj3 或 .esch2/.esch/.epcb2/.epcb 设计文件。"
            )

        project_name = path.stem
        version = "2.0"
        for name in names:
            if name.lower().endswith(("project.json", ".eprj3")):
                try:
                    meta = json.loads(zf.read(name).decode("utf-8"))
                    project_name = str(meta.get("name") or meta.get("title") or project_name)
                    version = str(meta.get("version") or version)
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ProjectParseError(f"清单文件 {name} 损坏: {exc}") from exc
                break

        project = ProjectData(
            name=project_name,
            source_path=str(path),
            source_format="epro",
            version=version,
        )

        ctx = _ParseContext()
        for name in sorted(names):
            if name.lower().endswith(DESIGN_FILE_EXTS):
                raw = zf.read(name).decode("utf-8", errors="replace")
                _parse_and_apply_file(project, ctx, name, raw)

    _finalize_project(project, ctx)
    return project


def load_project(target: str | Path) -> ProjectData:
    """Load an EasyEDA Pro project from a `.eprj3` directory or `.epro`/`.epro2`/`.zip` archive."""
    path = Path(target)
    if not path.exists():
        raise ProjectParseError(f"工程路径不存在: {path}")

    if path.is_dir():
        return _load_eprj3_dir(path)

    if path.is_file():
        if path.suffix.lower() == ".eprj3":
            return _load_eprj3_dir(path.parent)
        if path.suffix.lower() in {".epro", ".epro2", ".zip"}:
            return _load_epro_archive(path)
        raise ProjectParseError(
            f"不支持的文件格式: {path.suffix}（仅支持 .eprj3 工程目录、.eprj3 索引文件或 .epro/.epro2/.zip 归档包）。"
        )

    raise ProjectParseError(f"无法识别的路径类型: {path}")
