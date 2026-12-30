"""Interactive SVG PCB scene & V1->V2 overlay diff builder for jlc-guard v0.7."""

from __future__ import annotations

import json
import math
from typing import Any

from .models import AuditResult, BoardOutlineSegment, Component, Finding, Pad, ProjectData, Track, Via

MIL_TO_MM = 0.0254
THROUGH_HOLE_LAYERS = {11, 12}


def safe_json_for_script(payload: Any) -> str:
    """Serialize JSON safely for inline HTML <script> tags without XSS breakouts."""
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)
    return (
        raw.replace("</", "<\\/")
        .replace("<!--", "<\\!--")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _r(value: float, digits: int = 2) -> float:
    if not math.isfinite(value):
        return 0.0
    return round(float(value), digits)


def _layer_group(layer_id: int, hole_width_mil: float = 0.0) -> str:
    if hole_width_mil > 0 or layer_id in THROUGH_HOLE_LAYERS:
        return "multi"
    if layer_id == 1:
        return "top"
    if layer_id == 2:
        return "bottom"
    return "inner"


def _outline_segment_svg_d(seg: BoardOutlineSegment) -> str:
    """Convert a BoardOutlineSegment (PCB Y-up mil) to an SVG path fragment (Y-down mil)."""
    x1, y1 = _r(seg.start_x), _r(-seg.start_y)
    x2, y2 = _r(seg.end_x), _r(-seg.end_y)
    sweep = seg.sweep_deg
    if 0.0 < abs(sweep) < 360.0:
        chord = math.hypot(seg.end_x - seg.start_x, seg.end_y - seg.start_y)
        sin_half = math.sin(math.radians(abs(sweep)) / 2.0)
        if chord > 1e-6 and abs(sin_half) > 1e-6:
            radius = _r(chord / (2.0 * sin_half), 3)
            large_arc = 1 if abs(sweep) > 180.0 else 0
            # In Y-flipped SVG (Y-down), negative PCB sweep (CW in Y-up) is CW (sweep-flag=1)
            sweep_flag = 1 if sweep < 0 else 0
            return f"M{x1} {y1}A{radius} {radius} 0 {large_arc} {sweep_flag} {x2} {y2}"
    return f"M{x1} {y1}L{x2} {y2}"


def _serialize_track(track: Track, status: str = "normal") -> dict[str, Any]:
    return {
        "id": track.primitive_id,
        "net": track.net_name,
        "layer": track.layer,
        "lg": _layer_group(track.layer),
        "w": _r(max(track.width_mil, 1.0)),
        "raw_w": _r(track.width_mil),
        "len": _r(track.length_mil),
        "x1": _r(track.start_x),
        "y1": _r(-track.start_y),
        "x2": _r(track.end_x),
        "y2": _r(-track.end_y),
        "pwr": bool(track.is_power),
        "pcb": track.pcb_group,
        "status": status,
    }


def _serialize_via(via: Via, status: str = "normal") -> dict[str, Any]:
    return {
        "id": via.primitive_id,
        "net": via.net_name,
        "cx": _r(via.x),
        "cy": _r(-via.y),
        "d": _r(max(via.diameter_mil, 4.0)),
        "raw_d": _r(via.diameter_mil),
        "drill": _r(max(via.drill_mil, 0.0)),
        "pcb": via.pcb_group,
        "status": status,
    }


def _serialize_pad(pad: Pad, status: str = "normal") -> dict[str, Any]:
    w = max(pad.width_mil, 4.0)
    h = max(pad.height_mil, 4.0)
    pt = (pad.pad_type or "").upper()
    if pt in {"RECT", "RECTANGLE"} and pad.radius_mil <= 0:
        rx = 0.0
    elif pt in {"ROUNDRECT"} or pad.radius_mil > 0:
        rx = min(w / 2.0, h / 2.0, max(0.0, pad.radius_mil))
    elif pt in {"CIRCLE", "ELLIPSE", "OVAL", "SLOT", ""}:
        rx = min(w / 2.0, h / 2.0)
    else:
        rx = min(w / 2.0, h / 2.0, max(0.0, pad.radius_mil))
    return {
        "id": pad.primitive_id,
        "net": pad.net_name,
        "des": pad.designator,
        "num": pad.num,
        "layer": pad.layer_id,
        "lg": _layer_group(pad.layer_id, pad.hole_width_mil),
        "cx": _r(pad.center_x),
        "cy": _r(-pad.center_y),
        "w": _r(w),
        "h": _r(h),
        "rx": _r(rx),
        "hole": _r(max(pad.hole_width_mil, 0.0)),
        "ang": _r(-pad.angle_deg),
        "pcb": pad.pcb_group,
        "status": status,
    }


def _serialize_component(comp: Component, status: str = "normal") -> dict[str, Any]:
    return {
        "des": comp.designator,
        "val": comp.value,
        "fp": comp.footprint,
        "lcsc": comp.lcsc_part,
        "x": _r(comp.pcb_x),
        "y": _r(-comp.pcb_y),
        "pcb": comp.pcb_group,
        "status": status,
    }


def _compute_viewbox(
    tracks: list[dict[str, Any]],
    vias: list[dict[str, Any]],
    pads: list[dict[str, Any]],
    outlines: list[dict[str, Any]],
    components: list[dict[str, Any]],
    silkscreen: list[dict[str, Any]],
) -> dict[str, float]:
    xs: list[float] = []
    ys: list[float] = []

    def add(x: float, y: float, pad_r: float = 0.0) -> None:
        xs.append(x - pad_r)
        xs.append(x + pad_r)
        ys.append(y - pad_r)
        ys.append(y + pad_r)

    for seg in outlines:
        add(seg["x1"], seg["y1"], 10.0)
        add(seg["x2"], seg["y2"], 10.0)
    for t in tracks:
        hw = t["w"] / 2.0
        add(t["x1"], t["y1"], hw)
        add(t["x2"], t["y2"], hw)
    for v in vias:
        add(v["cx"], v["cy"], v["d"] / 2.0)
    for p in pads:
        r = math.hypot(p["w"], p["h"]) / 2.0
        add(p["cx"], p["cy"], r)
    for c in components:
        add(c["x"], c["y"], 25.0)
    if not xs:
        for s in silkscreen:
            add(s["x"], s["y"], 30.0)

    if not xs or not ys:
        return {"x": 0.0, "y": 0.0, "w": 1000.0, "h": 600.0, "board_w_mm": 0.0, "board_h_mm": 0.0}

    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    span_x = max(max_x - min_x, 120.0)
    span_y = max(max_y - min_y, 120.0)
    margin = max(span_x, span_y) * 0.07 + 20.0
    return {
        "x": _r(min_x - margin),
        "y": _r(min_y - margin),
        "w": _r(span_x + 2.0 * margin),
        "h": _r(span_y + 2.0 * margin),
        "board_w_mm": _r(span_x * MIL_TO_MM, 2),
        "board_h_mm": _r(span_y * MIL_TO_MM, 2),
    }


def resolve_finding_locator(finding: Finding, project: ProjectData | None = None) -> dict[str, Any]:
    """Map an AuditResult Finding to concrete PCB primitive/component/net highlight selectors."""
    ev = finding.evidence or {}
    rule_id = finding.rule_id
    target = finding.target or ""

    pids: list[str] = []
    designators: list[str] = []
    nets: list[str] = []
    silk_ids: list[str] = []
    highlight_outline = False
    measure_pair: list[str] = []

    def add_unique(bucket: list[str], value: Any) -> None:
        if isinstance(value, str) and value.strip():
            v = value.strip()
            if v not in bucket:
                bucket.append(v)

    # Direct primitive IDs
    for k in ("track_id", "other_track_id", "pad_id", "primitive_id"):
        add_unique(pids, ev.get(k))

    if rule_id in {"JLC-DFM-001", "JLC-DFM-002", "JLC-DFM-003", "JLC-DFM-004", "JLC-DFM-009", "JLC-SIPI-002"}:
        add_unique(pids, target)
        add_unique(nets, ev.get("net"))
    elif rule_id in {"JLC-DFM-006", "JLC-DFM-007"}:
        if "/" in target:
            for part in target.split("/"):
                add_unique(pids, part)
        add_unique(designators, ev.get("designator"))
    elif rule_id == "JLC-DFM-005":
        for ov in ev.get("overlaps") or []:
            if isinstance(ov, dict):
                add_unique(silk_ids, ov.get("silkscreen_id"))
                add_unique(pids, ov.get("pad_id"))
    elif rule_id == "JLC-DFM-008":
        highlight_outline = True
    elif rule_id == "JLC-SIPI-003":
        add_unique(nets, ev.get("positive"))
        add_unique(nets, ev.get("negative"))
        if "/" in target and not nets:
            for part in target.split("/"):
                add_unique(nets, part)
    elif rule_id == "JLC-SIPI-004":
        cry = ev.get("crystal")
        partner = ev.get("designator")
        add_unique(designators, cry)
        add_unique(designators, partner)
        if isinstance(cry, str) and isinstance(partner, str) and cry and partner:
            measure_pair = [cry, partner]
    elif rule_id == "JLC-SIPI-001":
        add_unique(designators, ev.get("ic"))
        add_unique(nets, ev.get("power_net"))
        if "@" in target and not designators:
            left, right = target.split("@", 1)
            add_unique(designators, left)
            add_unique(nets, right)
    elif rule_id == "JLC-ERC-002":
        add_unique(designators, ev.get("designator"))
        if target.startswith("NET:"):
            add_unique(nets, target[4:])
    elif rule_id in {"JLC-BOM-001", "JLC-BOM-002", "JLC-BOM-003", "JLC-ERC-001", "JLC-ERC-003", "JLC-QUA-001"}:
        add_unique(designators, target)

    # Check if any PCB geometry actually exists for this locator
    has_pcb_match = highlight_outline
    if project is not None and not has_pcb_match:
        track_ids = {t.primitive_id for t in project.tracks if t.has_geometry}
        via_ids = {v.primitive_id for v in project.vias}
        pad_ids = {p.primitive_id for p in project.pads}
        comp_des = {c.designator for c in project.components if c.has_pcb_pos} | {p.designator for p in project.pads if p.designator}
        net_set = (
            {t.net_name for t in project.tracks if t.has_geometry and t.net_name}
            | {v.net_name for v in project.vias if v.net_name}
            | {p.net_name for p in project.pads if p.net_name}
        )
        silk_set = {s.primitive_id for s in project.silkscreen_items}
        has_pcb_match = bool(
            (set(pids) & (track_ids | via_ids | pad_ids))
            or (set(designators) & comp_des)
            or (set(nets) & net_set)
            or (set(silk_ids) & silk_set)
        )

    return {
        "rule_id": rule_id,
        "severity": finding.severity,
        "target": target,
        "title": finding.title,
        "message": finding.message,
        "pids": pids,
        "designators": designators,
        "nets": nets,
        "silk_ids": silk_ids,
        "highlight_outline": highlight_outline,
        "measure_pair": measure_pair,
        "locatable": has_pcb_match,
    }


def build_pcb_scene(project: ProjectData, audit: AuditResult | None = None) -> dict[str, Any]:
    """Build a JSON-serializable PCB scene payload for the interactive SVG viewer."""
    outlines = [
        {
            "x1": _r(seg.start_x),
            "y1": _r(-seg.start_y),
            "x2": _r(seg.end_x),
            "y2": _r(-seg.end_y),
            "d": _outline_segment_svg_d(seg),
            "pcb": seg.pcb_group,
            "status": "normal",
        }
        for seg in project.board_outline_segments
    ]
    tracks = [_serialize_track(t) for t in project.tracks if t.has_geometry]
    vias = [_serialize_via(v) for v in project.vias]
    pads = [_serialize_pad(p) for p in project.pads]
    components = [_serialize_component(c) for c in project.components if c.has_pcb_pos]
    silkscreen = [
        {
            "id": s.primitive_id,
            "layer": s.layer_id,
            "x": _r(s.x),
            "y": _r(-s.y),
            "text": s.text,
            "size": _r(max(min(s.font_size_mil, 80.0), 16.0)),
        }
        for s in project.silkscreen_items
    ]

    viewbox = _compute_viewbox(tracks, vias, pads, outlines, components, silkscreen)
    locators = [resolve_finding_locator(f, project) for f in (audit.findings if audit is not None else [])]

    return {
        "mode": "audit",
        "project_name": project.name,
        "has_pcb": bool(project.has_pcb or tracks or vias or pads or outlines or components),
        "viewbox": viewbox,
        "counts": {
            "tracks": len(tracks),
            "vias": len(vias),
            "pads": len(pads),
            "outlines": len(outlines),
            "components": len(components),
            "silkscreen": len(silkscreen),
        },
        "outlines": outlines,
        "tracks": tracks,
        "vias": vias,
        "pads": pads,
        "components": components,
        "silkscreen": silkscreen,
        "locators": locators,
    }


def _track_sig(t: Track) -> tuple[Any, ...]:
    return (
        t.layer,
        t.net_name,
        round(t.width_mil, 2),
        round(t.start_x, 2),
        round(t.start_y, 2),
        round(t.end_x, 2),
        round(t.end_y, 2),
    )


def _via_sig(v: Via) -> tuple[Any, ...]:
    return (v.net_name, round(v.x, 2), round(v.y, 2), round(v.drill_mil, 2), round(v.diameter_mil, 2))


def _pad_sig(p: Pad) -> tuple[Any, ...]:
    return (
        p.layer_id,
        p.net_name,
        p.designator,
        p.num,
        round(p.center_x, 2),
        round(p.center_y, 2),
        round(p.width_mil, 2),
        round(p.height_mil, 2),
    )


def _outline_sig(seg: BoardOutlineSegment) -> tuple[Any, ...]:
    a = (round(seg.start_x, 2), round(seg.start_y, 2))
    b = (round(seg.end_x, 2), round(seg.end_y, 2))
    lo, hi = (a, b) if a <= b else (b, a)
    return (lo, hi, round(abs(seg.sweep_deg), 2))


def build_overlay_scene(
    old_project: ProjectData,
    new_project: ProjectData,
    diff: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a V1 -> V2 overlay diff scene (added=green, removed=red, modified=amber, unchanged=muted)."""
    old_tracks = {t.primitive_id: t for t in old_project.tracks if t.has_geometry}
    new_tracks = {t.primitive_id: t for t in new_project.tracks if t.has_geometry}
    tracks: list[dict[str, Any]] = []
    stats = {"added": 0, "removed": 0, "modified": 0, "unchanged": 0}

    for tid in sorted(set(old_tracks) | set(new_tracks)):
        ot = old_tracks.get(tid)
        nt = new_tracks.get(tid)
        if ot is None and nt is not None:
            tracks.append(_serialize_track(nt, "added"))
            stats["added"] += 1
        elif nt is None and ot is not None:
            tracks.append(_serialize_track(ot, "removed"))
            stats["removed"] += 1
        elif ot is not None and nt is not None:
            if _track_sig(ot) == _track_sig(nt):
                tracks.append(_serialize_track(nt, "unchanged"))
                stats["unchanged"] += 1
            else:
                old_rec = _serialize_track(ot, "modified_old")
                new_rec = _serialize_track(nt, "modified")
                new_rec["diff_note"] = f"线宽 {ot.width_mil:g}→{nt.width_mil:g} mil, 层 L{ot.layer}→L{nt.layer}"
                tracks.append(old_rec)
                tracks.append(new_rec)
                stats["modified"] += 1

    old_vias = {v.primitive_id: v for v in old_project.vias}
    new_vias = {v.primitive_id: v for v in new_project.vias}
    vias: list[dict[str, Any]] = []
    for vid in sorted(set(old_vias) | set(new_vias)):
        ov = old_vias.get(vid)
        nv = new_vias.get(vid)
        if ov is None and nv is not None:
            vias.append(_serialize_via(nv, "added"))
            stats["added"] += 1
        elif nv is None and ov is not None:
            vias.append(_serialize_via(ov, "removed"))
            stats["removed"] += 1
        elif ov is not None and nv is not None:
            if _via_sig(ov) == _via_sig(nv):
                vias.append(_serialize_via(nv, "unchanged"))
                stats["unchanged"] += 1
            else:
                old_rec = _serialize_via(ov, "modified_old")
                new_rec = _serialize_via(nv, "modified")
                new_rec["diff_note"] = f"孔径 {ov.drill_mil:g}→{nv.drill_mil:g} mil, 外径 {ov.diameter_mil:g}→{nv.diameter_mil:g} mil"
                vias.append(old_rec)
                vias.append(new_rec)
                stats["modified"] += 1

    def _pad_key(p: Pad) -> str:
        if p.designator and p.num:
            return f"des:{p.pcb_group}:{p.designator}.{p.num}"
        return f"id:{p.pcb_group}:{p.primitive_id}"

    old_pads: dict[str, Pad] = {}
    for p in old_project.pads:
        key = _pad_key(p)
        if key in old_pads:
            key = f"id:{p.pcb_group}:{p.primitive_id}"
        old_pads[key] = p
    new_pads: dict[str, Pad] = {}
    for p in new_project.pads:
        key = _pad_key(p)
        if key in new_pads:
            key = f"id:{p.pcb_group}:{p.primitive_id}"
        new_pads[key] = p
    pads: list[dict[str, Any]] = []
    for pid in sorted(set(old_pads) | set(new_pads)):
        op = old_pads.get(pid)
        np = new_pads.get(pid)
        if op is None and np is not None:
            pads.append(_serialize_pad(np, "added"))
            stats["added"] += 1
        elif np is None and op is not None:
            pads.append(_serialize_pad(op, "removed"))
            stats["removed"] += 1
        elif op is not None and np is not None:
            if _pad_sig(op) == _pad_sig(np):
                pads.append(_serialize_pad(np, "unchanged"))
                stats["unchanged"] += 1
            else:
                pads.append(_serialize_pad(op, "modified_old"))
                rec = _serialize_pad(np, "modified")
                rec["diff_note"] = f"网络 {op.net_name or '-'}→{np.net_name or '-'}"
                pads.append(rec)
                stats["modified"] += 1

    old_out = {_outline_sig(s): s for s in old_project.board_outline_segments}
    new_out = {_outline_sig(s): s for s in new_project.board_outline_segments}
    outlines: list[dict[str, Any]] = []
    for sig in sorted(set(old_out) | set(new_out)):
        os_ = old_out.get(sig)
        ns_ = new_out.get(sig)
        status = "unchanged" if (os_ and ns_) else ("added" if ns_ else "removed")
        seg = ns_ or os_
        assert seg is not None
        outlines.append(
            {
                "x1": _r(seg.start_x),
                "y1": _r(-seg.start_y),
                "x2": _r(seg.end_x),
                "y2": _r(-seg.end_y),
                "d": _outline_segment_svg_d(seg),
                "pcb": seg.pcb_group,
                "status": status,
            }
        )

    old_comps = {c.designator: c for c in old_project.components if c.has_pcb_pos}
    new_comps = {c.designator: c for c in new_project.components if c.has_pcb_pos}
    components: list[dict[str, Any]] = []
    for des in sorted(set(old_comps) | set(new_comps)):
        oc = old_comps.get(des)
        nc = new_comps.get(des)
        if oc is None and nc is not None:
            components.append(_serialize_component(nc, "added"))
        elif nc is None and oc is not None:
            components.append(_serialize_component(oc, "removed"))
        elif oc is not None and nc is not None:
            same = (
                round(oc.pcb_x, 2) == round(nc.pcb_x, 2)
                and round(oc.pcb_y, 2) == round(nc.pcb_y, 2)
                and oc.value == nc.value
                and oc.lcsc_part == nc.lcsc_part
            )
            components.append(_serialize_component(nc, "unchanged" if same else "modified"))

    silkscreen = [
        {
            "id": s.primitive_id,
            "layer": s.layer_id,
            "x": _r(s.x),
            "y": _r(-s.y),
            "text": s.text,
            "size": _r(max(min(s.font_size_mil, 80.0), 16.0)),
        }
        for s in new_project.silkscreen_items
    ]
    viewbox = _compute_viewbox(tracks, vias, pads, outlines, components, silkscreen)

    return {
        "mode": "overlay",
        "old_name": old_project.name,
        "new_name": new_project.name,
        "has_pcb": bool(tracks or vias or pads or outlines or components),
        "viewbox": viewbox,
        "diff_stats": stats,
        "summary": (diff or {}).get("summary", {}),
        "outlines": outlines,
        "tracks": tracks,
        "vias": vias,
        "pads": pads,
        "components": components,
        "silkscreen": silkscreen,
        "locators": [],
    }
