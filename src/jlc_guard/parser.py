"""Parser for EasyEDA Pro / JLCEDA Pro projects (.eprj3 folders and .epro/.zip archives)."""

from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path
from typing import Any

from .models import Component, DesignRules, NetConnection, ProjectData, Track, Via

POWER_NET_RE = re.compile(
    r"^(VCC|VDD|VBUS|VBAT|VSYS|VIN|VOUT|3V3|3\.3V|5V|5\.0V|1V8|1\.8V|12V|24V|\+3V3|\+5V|\+12V|AVDD|DVDD|PVDD)",
    re.IGNORECASE,
)


class ProjectParseError(ValueError):
    """Raised when an EasyEDA Pro project cannot be parsed cleanly."""


def is_power_net(net_name: str) -> bool:
    if not net_name:
        return False
    return bool(POWER_NET_RE.match(net_name.strip()))


def parse_log_lines(text: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Parse EasyEDA Pro's `outer||inner|` line-oriented log format.

    Also tolerates plain JSON objects or JSON arrays as a fallback for exports.
    """
    records: list[tuple[dict[str, Any], dict[str, Any]]] = []
    stripped = text.strip()
    if not stripped:
        return records

    # Fallback: standalone JSON document
    if stripped.startswith("[") or (stripped.startswith("{") and "||" not in stripped):
        try:
            payload = json.loads(stripped)
            if isinstance(payload, list):
                for item in payload:
                    if isinstance(item, dict):
                        records.append((item, item))
                return records
            if isinstance(payload, dict):
                return [(payload, payload)]
        except json.JSONDecodeError:
            pass

    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if "||" not in line:
            continue
        outer_raw, inner_raw = line.split("||", 1)
        if inner_raw.endswith("|"):
            inner_raw = inner_raw[:-1]
        try:
            outer = json.loads(outer_raw) if outer_raw.strip() else {}
            inner = json.loads(inner_raw) if inner_raw.strip() else {}
        except json.JSONDecodeError:
            continue
        if isinstance(outer, dict) and isinstance(inner, dict):
            records.append((outer, inner))
    return records


def _apply_records(
    project: ProjectData,
    records: list[tuple[dict[str, Any], dict[str, Any]]],
    source_name: str,
) -> None:
    comp_map: dict[str, Component] = {c.designator: c for c in project.components}

    for outer, inner in records:
        rec_type = str(outer.get("type") or inner.get("type") or "").upper()
        rec_id = str(outer.get("id") or inner.get("id") or "")

        if rec_type in {"COMPONENT", "SCH_COMPONENT", "PART"}:
            designator = str(inner.get("designator") or inner.get("name") or rec_id).strip()
            if not designator:
                continue
            attrs = inner.get("attributes") if isinstance(inner.get("attributes"), dict) else {}
            comp = comp_map.get(designator)
            if comp is None:
                comp = Component(
                    designator=designator,
                    value=str(inner.get("value") or attrs.get("Value") or ""),
                    footprint=str(inner.get("footprint") or attrs.get("Footprint") or ""),
                    lcsc_part=str(
                        inner.get("lcscPart")
                        or inner.get("lcsc_part")
                        or attrs.get("Supplier Part")
                        or attrs.get("LCSC")
                        or ""
                    ).strip(),
                    manufacturer_part=str(
                        inner.get("manufacturerPart")
                        or attrs.get("Manufacturer Part")
                        or ""
                    ).strip(),
                    category=str(inner.get("category") or "").strip(),
                    sheet=source_name,
                    x=float(inner.get("x", 0.0) or 0.0),
                    y=float(inner.get("y", 0.0) or 0.0),
                    dnp=bool(inner.get("dnp", False)),
                    pins=[str(p) for p in inner.get("pins", [])] if isinstance(inner.get("pins"), list) else [],
                    attributes=attrs,
                )
                comp_map[designator] = comp
                project.components.append(comp)
            else:
                if not comp.value and inner.get("value"):
                    comp.value = str(inner.get("value"))
                if not comp.footprint and inner.get("footprint"):
                    comp.footprint = str(inner.get("footprint"))
                if not comp.lcsc_part and (inner.get("lcscPart") or inner.get("lcsc_part")):
                    comp.lcsc_part = str(inner.get("lcscPart") or inner.get("lcsc_part")).strip()

        elif rec_type in {"NET_CONNECTION", "NET_PIN", "PIN_NET"}:
            net_name = str(inner.get("netName") or inner.get("net") or "").strip()
            designator = str(inner.get("designator") or "").strip()
            pin = str(inner.get("pin") or "").strip()
            if net_name and designator:
                conn = NetConnection(
                    net_name=net_name,
                    designator=designator,
                    pin=pin,
                    sheet=source_name,
                )
                project.nets.setdefault(net_name, []).append(conn)

        elif rec_type in {"TRACK", "LINE", "PCB_LINE", "PCB_TRACK"}:
            net_name = str(inner.get("netName") or inner.get("net") or "").strip()
            width = float(inner.get("widthMil") or inner.get("width_mil") or inner.get("width") or 10.0)
            length = float(inner.get("lengthMil") or inner.get("length_mil") or inner.get("length") or 0.0)
            layer = int(inner.get("layer", 1) or 1)
            project.tracks.append(
                Track(
                    primitive_id=rec_id or f"track-{len(project.tracks)+1}",
                    net_name=net_name,
                    layer=layer,
                    width_mil=width,
                    length_mil=length,
                    is_power=bool(inner.get("isPower", False)) or is_power_net(net_name),
                )
            )

        elif rec_type in {"VIA", "PCB_VIA"}:
            net_name = str(inner.get("netName") or inner.get("net") or "").strip()
            diameter = float(inner.get("diameterMil") or inner.get("diameter_mil") or inner.get("diameter") or 24.0)
            drill = float(inner.get("drillMil") or inner.get("drill_mil") or inner.get("drill") or 12.0)
            project.vias.append(
                Via(
                    primitive_id=rec_id or f"via-{len(project.vias)+1}",
                    net_name=net_name,
                    diameter_mil=diameter,
                    drill_mil=drill,
                    x=float(inner.get("x", 0.0) or 0.0),
                    y=float(inner.get("y", 0.0) or 0.0),
                )
            )

        elif rec_type in {"DESIGN_RULE", "RULE", "BOARD_META"}:
            rules = project.design_rules
            if "minTrackWidthMil" in inner:
                rules.min_track_width_mil = float(inner["minTrackWidthMil"])
            if "minPowerTrackWidthMil" in inner:
                rules.min_power_track_width_mil = float(inner["minPowerTrackWidthMil"])
            if "minClearanceMil" in inner:
                rules.min_clearance_mil = float(inner["minClearanceMil"])
            if "minViaDrillMil" in inner:
                rules.min_via_drill_mil = float(inner["minViaDrillMil"])
            if "minViaDiameterMil" in inner:
                rules.min_via_diameter_mil = float(inner["minViaDiameterMil"])
            if "minAnnularRingMil" in inner:
                rules.min_annular_ring_mil = float(inner["minAnnularRingMil"])
            if "boardLayers" in inner:
                rules.board_layers = int(inner["boardLayers"])
            if "boardWidthMm" in inner:
                rules.board_width_mm = float(inner["boardWidthMm"])
            if "boardHeightMm" in inner:
                rules.board_height_mm = float(inner["boardHeightMm"])
            if "pcbTitle" in inner:
                project.pcb_title = str(inner["pcbTitle"])
            if "silkscreenOnPadCount" in inner:
                project.silkscreen_on_pad_count = int(inner["silkscreenOnPadCount"])
            if isinstance(inner.get("unplacedComponents"), list):
                project.unplaced_components = [str(x) for x in inner["unplacedComponents"]]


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
        list(path.rglob("*.esch2"))
        + list(path.rglob("*.epcb2"))
        + list(path.rglob("*.ecfg"))
    )
    if not design_files and not eprj_files:
        raise ProjectParseError(
            f"目录 {path} 中未找到 .eprj3、.esch2 或 .epcb2 文件，请确认是否为有效的嘉立创EDA专业版工程目录。"
        )

    for file_path in design_files:
        rel = file_path.relative_to(path).as_posix()
        text = file_path.read_text(encoding="utf-8")
        records = parse_log_lines(text)
        _apply_records(project, records, rel)
        project.files_parsed.append(rel)

    if not project.components and not project.tracks and not project.vias:
        project.warnings.append("工程中未解析到任何器件、走线或过孔，请确认文件是否为空或版本格式不匹配。")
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

        has_manifest = any(n.endswith("project.json") or n.endswith(".eprj3") for n in names)
        has_design = any(n.endswith((".esch2", ".epcb2", ".ecfg")) for n in names)
        if not has_manifest and not has_design:
            raise ProjectParseError(
                f"压缩包 {path.name} 缺少 project.json、.eprj3 或 .esch2/.epcb2 设计文件。"
            )

        project_name = path.stem
        version = "2.0"
        for name in names:
            if name.endswith("project.json") or name.endswith(".eprj3"):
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

        for name in sorted(names):
            if name.endswith((".esch2", ".epcb2", ".ecfg")):
                raw = zf.read(name).decode("utf-8", errors="replace")
                records = parse_log_lines(raw)
                _apply_records(project, records, name)
                project.files_parsed.append(name)

    if not project.components and not project.tracks and not project.vias:
        project.warnings.append("归档包中未解析到器件或 PCB 图元，请确认导出时是否包含原理图/PCB数据。")
    return project


def load_project(target: str | Path) -> ProjectData:
    """Load an EasyEDA Pro project from a `.eprj3` directory or `.epro`/`.zip` archive."""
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
            f"不支持的文件格式: {path.suffix}（仅支持 .eprj3 工程目录、.eprj3 索引文件或 .epro/.zip 归档包）。"
        )

    raise ProjectParseError(f"无法识别的路径类型: {path}")
