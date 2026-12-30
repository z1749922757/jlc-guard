"""Deterministic ERC / DFM / BOM / SI-PI rule engine for JLCEDA Pro projects."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .config import PROFILES, DiffPair, GuardConfig, NetClass, load_config
from .geometry import clearance_violations, has_closed_contour
from .models import AuditResult, BoardOutlineSegment, Component, Finding, Pad, ProjectData, Track, is_ignore_attribute
from .parser import is_power_net
from .rule_catalog import RULE_CATALOG

LCSC_PART_RE = re.compile(r"^C\d{4,}$", re.IGNORECASE)
IC_DESIGNATOR_RE = re.compile(r"^(U|IC)\d+", re.IGNORECASE)
CAP_DESIGNATOR_RE = re.compile(r"^C\d+", re.IGNORECASE)
NON_BOM_DESIGNATOR_RE = re.compile(r"^(TP|H|MH|M|FID|MARK|NT|LOGO)\d*$", re.IGNORECASE)
GROUND_NET_RE = re.compile(r"^(GND|AGND|DGND|PGND|VSS|0V|COM)$", re.IGNORECASE)
CAP_VALUE_RE = re.compile(
    r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*(?:(p|n|u|µ|μ)f?|(m)?f)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
CAP_RKM_RE = re.compile(r"(?<![A-Za-z0-9.])(\d+)(p|n|u|µ|μ)(\d+)(?![A-Za-z0-9])", re.IGNORECASE)
CAP_EIA3_RE = re.compile(r"^([1-9]\d)([0-6])$")

MIN_DECOUPLING_CAP_NF = 10.0  # >= 0.01 uF (filters out e.g. 10pF crystal/RF caps)

SEVERITY_PENALTY = {
    "critical": 15,
    "warning": 5,
    "info": 1,
}

# Cap per-rule penalty so a single noisy rule (e.g. 100 short 10mil power stubs) doesn't zero out an otherwise healthy board
RULE_PENALTY_CAP = {
    "critical": 45,
    "warning": 20,
    "info": 5,
}

MULTI_UNIT_PART_RE = re.compile(r"^(.+)\.(\d+)$")


def _is_valid_multi_unit_set(part_ids: list[str]) -> bool:
    """Return True only when all instances are distinct numbered sub-units of the same symbol (e.g. `LM358.1`, `LM358.2`)."""
    if len(part_ids) <= 1 or not all(part_ids):
        return False
    bases: set[str] = set()
    units: set[str] = set()
    for pid in part_ids:
        m = MULTI_UNIT_PART_RE.match(pid.strip())
        if not m:
            return False
        bases.add(m.group(1))
        units.add(m.group(2))
    return len(bases) == 1 and len(units) == len(part_ids)


def _is_non_bom_component(comp: Component) -> bool:
    if not comp.add_into_bom:
        return True
    if NON_BOM_DESIGNATOR_RE.match(comp.designator.strip()):
        return True
    if comp.category.lower() in {"testpoint", "mounting_hole", "fiducial", "mechanical", "logo"}:
        return True
    return False


def _is_ic_component(comp: Component) -> bool:
    if comp.category.lower() in {"ic", "mcu", "soc", "regulator", "pmic", "opamp"}:
        return True
    return bool(IC_DESIGNATOR_RE.match(comp.designator))


def _is_capacitor(comp: Component) -> bool:
    if comp.category.lower() in {"capacitor", "cap"}:
        return True
    return bool(CAP_DESIGNATOR_RE.match(comp.designator))


def _is_crystal_component(comp: Component) -> bool:
    category = comp.category.strip().lower()
    if category in {"crystal", "oscillator", "xtal"}:
        return True
    if _is_ic_component(comp) or _is_capacitor(comp) or _is_non_bom_component(comp):
        return False
    if category in {"passive", "resistor", "inductor", "diode", "transistor", "switch", "led", "fuse", "conn"}:
        return False
    if any(kind in category for kind in ("connector", "header", "terminal")):
        return False
    designator = comp.designator.strip().upper()
    if designator.startswith(("R", "L", "D", "Q", "J", "CON", "SW", "F")):
        return False
    return bool(re.match(r"^(?:Y|XTAL|OSC|X)\d+", designator)
                or re.search(r"crystal|xtal|oscillator|晶振|晶体谐振器", f"{category} {comp.value}", re.I))


def _is_ground_net(net_name: str) -> bool:
    return bool(GROUND_NET_RE.match(net_name.strip()))


def _parse_capacitance_nf(value: str) -> float | None:
    """Parse a capacitor value string (e.g. '100nF', '50V 10pF', '4u7', '104') into nanofarads."""
    if not value:
        return None
    stripped = value.strip()
    m = CAP_VALUE_RE.search(stripped)
    if m:
        num = float(m.group(1))
        unit = (m.group(2) or m.group(3) or "").lower()
        if unit == "p":
            return num / 1000.0
        if unit == "n":
            return num
        if unit in {"u", "µ", "μ"}:
            return num * 1000.0
        if unit == "m":
            return num * 1_000_000.0
        return num * 1_000_000_000.0  # Farads (e.g. 1F supercap)

    rkm = CAP_RKM_RE.search(stripped)
    if rkm:
        num = float(f"{rkm.group(1)}.{rkm.group(3)}")
        unit = rkm.group(2).lower()
        if unit == "p":
            return num / 1000.0
        if unit == "n":
            return num
        if unit in {"u", "µ", "μ"}:
            return num * 1000.0

    eia = CAP_EIA3_RE.fullmatch(stripped)
    if eia:
        pf = int(eia.group(1)) * (10 ** int(eia.group(2)))
        return pf / 1000.0

    # Ambiguous unitless number
    return None


def _is_testpoint_designator(designator: str) -> bool:
    return bool(re.match(r"^TP\d*$", designator.strip(), re.IGNORECASE))


def _geometry_findings(project: ProjectData, config: GuardConfig) -> Iterator[Finding]:
    rules = config.design_rules
    limit = rules.min_clearance_mil
    for track, other, gap in clearance_violations(project.tracks, project.pads, limit):
        is_pad = isinstance(other, Pad)
        rule_id = "JLC-DFM-007" if is_pad else "JLC-DFM-006"
        yield Finding(
            **RULE_CATALOG[rule_id],
            target=f"{track.primitive_id}/{other.primitive_id}",
            message=(f"第 {track.layer} 层走线 `{track.net_name}` 与{'焊盘' if is_pad else '走线'} "
                     f"`{other.net_name}` 边缘间距 {gap:.3f} mil，低于 {limit:g} mil。"),
            suggestion=f"移动走线或重新布线，确保异网铜间距 >= {limit:g} mil。",
            evidence={"track_id": track.primitive_id, "pad_id" if is_pad else "other_track_id": other.primitive_id,
                      "net": track.net_name, "other_net": other.net_name, "layer": track.layer,
                      "clearance_mil": gap, "limit_mil": limit, "pcb": track.pcb_group,
                      "designator": other.designator if is_pad else ""},
        )

    if not project.has_pcb:
        return
    outlines: dict[str, list[BoardOutlineSegment]] = defaultdict(list)
    for segment in project.board_outline_segments:
        outlines[segment.pcb_group].append(segment)
    groups = project.pcb_primitive_groups | outlines.keys()
    if not groups and (project.tracks or project.vias or project.pads or project.silkscreen_items
                       or project.pcb_designators or any(comp.has_pcb_pos or comp.source_doc in ("pcb", "merged")
                                                         for comp in project.components)):
        groups.add("")
    for group in sorted(groups):
        segments = outlines[group]
        if segments:
            if has_closed_contour(segments):
                continue
            problem = "板框端点未形成有面积的闭合轮廓"
        elif rules.board_width_mm > 0 and rules.board_height_mm > 0:
            continue
        else:
            problem = "未找到板框或有效的板宽、板高"
        yield Finding(
            **RULE_CATALOG["JLC-DFM-008"], target=group or "BOARD",
            message=problem + "，无法确定加工边界。",
            suggestion="在 Board Outline 层绘制闭合板框，并检查端点缝隙。",
            evidence={"segment_count": len(segments), "tolerance_mil": 2.0, "pcb": group},
        )


def ipc2221_min_width_mil(
    current_a: float, temp_rise_c: float = 10.0, copper_oz: float = 1.0, internal: bool = False,
) -> float:
    """IPC-2221 trace width estimate for a specified current and temperature rise."""
    coefficient = 0.024 if internal else 0.048
    area = (current_a / (coefficient * temp_rise_c ** 0.44)) ** (1.0 / 0.725)
    return area / (1.378 * copper_oz)


def _net_width_findings(tracks: list[Track], config: GuardConfig) -> Iterator[Finding]:
    if not config.net_classes and not config.net_currents:
        return
    matching: dict[str, list[tuple[str, NetClass]]] = {}
    for track in tracks:
        net = track.net_name
        if not net:
            continue
        if net not in matching:
            matching[net] = [(name, policy) for name, policy in config.net_classes.items() if policy.matches(net)]
        classes = matching[net]
        width, class_name = max(((policy.min_width_mil, name) for name, policy in classes
                                 if policy.min_width_mil is not None), default=(0.0, ""))
        if class_name and track.width_mil < width:
            yield Finding(
                **RULE_CATALOG["JLC-DFM-009"], target=track.primitive_id,
                message=f"网络 `{net}` 线宽 {track.width_mil:g} mil，低于类别 `{class_name}` 下限 {width:g} mil。",
                suggestion=f"将此网络走线加宽至 >= {width:g} mil。",
                evidence={"net": net, "net_class": class_name, "width_mil": track.width_mil, "limit_mil": width},
            )

        explicit = config.net_currents.get(net.casefold())
        estimates = []
        for name, policy in classes or [("", NetClass(()))]:
            current = explicit if explicit is not None else policy.current_a
            if not current:
                continue
            rise = policy.temp_rise_c or config.temp_rise_c
            copper = policy.copper_oz or config.copper_oz
            required = ipc2221_min_width_mil(current, rise, copper, internal=track.layer not in (1, 2))
            estimates.append((required, name, current, rise, copper))
        if not estimates:
            continue
        required, name, current, rise, copper = max(estimates)
        if track.width_mil < required:
            yield Finding(
                **RULE_CATALOG["JLC-SIPI-002"], target=track.primitive_id,
                message=(f"网络 `{net}` 在 {current:g} A、{copper:g} oz、温升 {rise:g} °C 下需要 "
                         f"{required:.2f} mil，实际为 {track.width_mil:g} mil。"),
                suggestion="按 IPC-2221 估算加宽走线，或复核电流、温升与铜厚。",
                evidence={"net": net, "net_class": name, "current_a": current, "temp_rise_c": rise,
                          "copper_oz": copper, "layer": track.layer, "width_mil": track.width_mil,
                          "required_width_mil": required, "limit_mil": required},
            )


_PAIR_SUFFIXES = (("_P", "_N"), ("+", "-"), ("DP", "DM"), ("TXP", "TXN"),
                  ("RXP", "RXN"), ("CLKP", "CLKN"), (".P", ".N"), ("-P", "-N"))
_SUPPLY_PAIR = re.compile(r"^(?:V?BAT(?:TERY)?|VCC|VDD|VBUS|VIN|VOUT|PWR|POWER|B|\d+(?:\.\d+)?V)\+$")


def _diff_pair_findings(tracks: list[Track], config: GuardConfig) -> Iterator[Finding]:
    lengths: dict[str, Counter[str]] = defaultdict(Counter)
    for track in tracks:
        length = track.length_mil
        if not length and track.has_geometry:
            length = math.hypot(track.end_x - track.start_x, track.end_y - track.start_y)
        if length > 0 and track.net_name:
            lengths[track.pcb_group][track.net_name] += length

    for group, routed in lengths.items():
        names = {net.upper(): net for net in routed}
        pairs = list(config.diff_pairs)
        for net in names:
            if _SUPPLY_PAIR.fullmatch(net):
                continue
            for suffix, complement in _PAIR_SUFFIXES:
                if net.endswith(suffix):
                    base = net[:-len(suffix)]
                    if not any(char.isalnum() for char in base) or (suffix == "+" and is_power_net(base)):
                        break
                    negative = base + complement
                    if negative in names:
                        pairs.append(DiffPair(names[net], names[negative]))
                    break
        seen = set()
        for pair in pairs:
            positive = names.get(pair.positive.upper())
            negative = names.get(pair.negative.upper())
            if not positive or not negative:
                continue
            key = frozenset((positive, negative))
            if key in seen:
                continue
            seen.add(key)
            limit = pair.max_skew_mil if pair.max_skew_mil is not None else config.max_diff_pair_skew_mil
            skew = abs(routed[positive] - routed[negative])
            if skew > limit + 1e-9:
                yield Finding(
                    **RULE_CATALOG["JLC-SIPI-003"], target=f"{positive}/{negative}",
                    message=(f"差分对 `{positive}` / `{negative}` 长度差 {skew:.3f} mil，超过 {limit:g} mil。"),
                    suggestion="调整走线路径并进行差分等长调节。",
                    evidence={"positive": positive, "negative": negative, "positive_length_mil": routed[positive],
                              "negative_length_mil": routed[negative], "skew_mil": skew, "limit_mil": limit, "pcb": group},
                )


def _crystal_findings(
    components: list[Component], comp_nets: dict[str, set[str]], config: GuardConfig,
) -> Iterator[Finding]:
    placed = [comp for comp in components if comp.has_pcb_pos]
    for crystal in placed:
        if not _is_crystal_component(crystal):
            continue
        signals = {net for net in comp_nets.get(crystal.designator, ()) if net and not _is_ground_net(net) and not is_power_net(net)}
        if not signals:
            continue
        for partner in placed:
            if partner is crystal or partner.pcb_group != crystal.pcb_group:
                continue
            nets = comp_nets.get(partner.designator, set())
            if signals.isdisjoint(nets):
                continue
            if _is_capacitor(partner) and any(_is_ground_net(net) for net in nets):
                role, limit = "负载电容", config.max_crystal_cap_distance_mm
            elif _is_ic_component(partner):
                role, limit = "主控芯片", config.max_crystal_ic_distance_mm
            else:
                continue
            distance = math.hypot(crystal.pcb_x - partner.pcb_x, crystal.pcb_y - partner.pcb_y) * 0.0254
            if distance > limit + 1e-9:
                yield Finding(
                    **RULE_CATALOG["JLC-SIPI-004"], target=f"{crystal.designator}/{partner.designator}",
                    message=(f"晶振 {crystal.designator} 到{role} {partner.designator} 距离 {distance:.2f} mm，"
                             f"超过 {limit:g} mm。"),
                    suggestion=f"将{role}靠近晶振放置，缩短振荡回路。",
                    evidence={"crystal": crystal.designator, "designator": partner.designator, "role": role,
                              "nets": sorted(signals & nets), "distance_mm": distance, "limit_mm": limit},
                )


def _apply_waivers(
    findings: list[Finding], components: list[Component], config: GuardConfig,
) -> tuple[list[Finding], list[dict[str, Any]]]:
    ignores: dict[str, set[str]] = defaultdict(set)
    for comp in components:
        for key, value in comp.attributes.items():
            if is_ignore_attribute(key):
                ignores[comp.designator].update(item.upper() for item in re.split(r"[,;\s]+", str(value)) if item)
    active = []
    waived = []
    for finding in findings:
        waiver = next((item for item in config.waivers if item.matches(finding.rule_id, finding.target)), None)
        if waiver:
            waived.append({**finding.to_dict(), "source": "config", "reason": waiver.reason})
            continue
        owners = [finding.evidence.get(key) for key in ("designator", "ic", "crystal")]
        if finding.category in ("BOM", "ERC", "QUALITY"):
            owners.append(finding.target)
        for owner in owners:
            if owner and ignores.get(owner, set()) & {"*", finding.rule_id}:
                waived.append({**finding.to_dict(), "source": "component", "reason": f"{owner}: jlc_guard_ignore"})
                break
        else:
            active.append(finding)
    return active, waived


def run_audit(
    project: ProjectData,
    strict: bool = False,
    config_path: str | Path | None = None,
    profile: str | None = None,
    baseline_path: str | Path | None = None,
) -> AuditResult:
    """Run all deterministic hardware quality rules on a parsed project."""
    config = load_config(project.source_path, config_path, profile, project.design_rules)
    findings: list[Finding] = []
    active_components = [c for c in project.components if not c.dnp]
    bom_components = [c for c in active_components if not _is_non_bom_component(c)]

    # JLC-BOM-001 / JLC-BOM-002: Missing or malformed LCSC part number (exclude TP/H/FID/non-BOM)
    for comp in bom_components:
        if not comp.lcsc_part:
            findings.append(
                Finding(
                    rule_id="JLC-BOM-001",
                    severity="warning",
                    category="BOM",
                    title="缺失立创商城料号 (LCSC Part)",
                    message=f"器件 {comp.designator} ({comp.value or '未填值'}) 未绑定立创商城料号，可能导致嘉立创 SMT 贴片无法自动匹配物料。",
                    target=comp.designator,
                    suggestion=f"在嘉立创EDA专业版属性面板中为 {comp.designator} 绑定有效 LCSC 编号（例如 C1525）。",
                    evidence={"value": comp.value, "footprint": comp.footprint, "sheet": comp.sheet},
                )
            )
        elif not LCSC_PART_RE.match(comp.lcsc_part):
            findings.append(
                Finding(
                    rule_id="JLC-BOM-002",
                    severity="warning",
                    category="BOM",
                    title="立创商城料号格式异常",
                    message=f"器件 {comp.designator} 的 LCSC 料号 `{comp.lcsc_part}` 不符合 `C` + 至少4位数字的标准格式。",
                    target=comp.designator,
                    suggestion=f"核对并修正 {comp.designator} 的 Supplier Part / LCSC 料号。",
                    evidence={"lcsc_part": comp.lcsc_part, "value": comp.value},
                )
            )

    # JLC-BOM-003: Missing footprint (exclude purely virtual/non-PCB components)
    for comp in active_components:
        if not comp.convert_to_pcb:
            continue
        if _is_non_bom_component(comp) and not comp.footprint.strip():
            # Non-BOM items like TP/H may be placed directly on PCB without schematic footprint attr
            continue
        if not comp.footprint.strip():
            findings.append(
                Finding(
                    rule_id="JLC-BOM-003",
                    severity="critical",
                    category="BOM",
                    title="器件缺失 PCB 封装",
                    message=f"器件 {comp.designator} ({comp.value or '未填值'}) 没有绑定封装，无法正常更新到 PCB。",
                    target=comp.designator,
                    suggestion=f"为 {comp.designator} 指定匹配的封装（例如 R0603、C0402、QFN-48 等）。",
                    evidence={"sheet": comp.sheet},
                )
            )

    # JLC-ERC-001: Duplicate designators counted separately per schematic/PCB board group
    # Multi-unit symbols (same designator, DIFFERENT non-empty part_id within same group) are valid.
    dup_reported: set[str] = set()
    if project.sch_designators_by_group:
        for grp, items in sorted(project.sch_designators_by_group.items()):
            by_des: dict[str, list[str]] = {}
            for des, pid in items:
                by_des.setdefault(des, []).append(pid)
            for des, pids in sorted(by_des.items()):
                if len(pids) <= 1:
                    continue
                # Valid multi-unit symbol sub-parts (e.g. LM358.1 + LM358.2) share base name and distinct unit numbers
                if _is_valid_multi_unit_set(pids):
                    continue
                dup_reported.add(des)
                findings.append(
                    Finding(
                        rule_id="JLC-ERC-001",
                        severity="critical",
                        category="ERC",
                        title="原理图位号重复",
                        message=f"位号 {des} 在原理图 `{grp}` 中出现了 {len(pids)} 次，会导致网表冲突与贴片错误。",
                        target=des,
                        suggestion=f"使用嘉立创EDA 重新标注位号功能，确保 {des} 在同一原理图内唯一。",
                        evidence={"count": len(pids), "domain": "sch", "group": grp},
                    )
                )
    elif project.sch_designators:
        sch_counts = Counter(project.sch_designators)
        for des, count in sorted(sch_counts.items()):
            if count > 1:
                dup_reported.add(des)
                findings.append(
                    Finding(
                        rule_id="JLC-ERC-001",
                        severity="critical",
                        category="ERC",
                        title="原理图位号重复",
                        message=f"位号 {des} 在原理图中出现了 {count} 次，会导致网表冲突与贴片错误。",
                        target=des,
                        suggestion=f"使用嘉立创EDA 重新标注位号功能，确保 {des} 全局唯一。",
                        evidence={"count": count, "domain": "sch"},
                    )
                )
    if project.pcb_designators_by_group:
        for grp, des_list in sorted(project.pcb_designators_by_group.items()):
            pcb_counts = Counter(des_list)
            for des, count in sorted(pcb_counts.items()):
                if count > 1 and des not in dup_reported:
                    dup_reported.add(des)
                    findings.append(
                        Finding(
                            rule_id="JLC-ERC-001",
                            severity="critical",
                            category="ERC",
                            title="PCB 位号重复",
                            message=f"位号 {des} 在 PCB `{grp}` 中出现了 {count} 次，会导致贴片坐标与焊盘归属冲突。",
                            target=des,
                            suggestion=f"在嘉立创EDA PCB 中核对并重新标注重复位号 {des}。",
                            evidence={"count": count, "domain": "pcb", "group": grp},
                        )
                    )
    elif project.pcb_designators:
        pcb_counts = Counter(project.pcb_designators)
        for des, count in sorted(pcb_counts.items()):
            if count > 1 and des not in dup_reported:
                findings.append(
                    Finding(
                        rule_id="JLC-ERC-001",
                        severity="critical",
                        category="ERC",
                        title="PCB 位号重复",
                        message=f"位号 {des} 在 PCB 中出现了 {count} 次，会导致贴片坐标与焊盘归属冲突。",
                        target=des,
                        suggestion=f"在嘉立创EDA PCB 中核对并重新标注重复位号 {des}。",
                        evidence={"count": count, "domain": "pcb"},
                    )
                )

    # JLC-ERC-002: Floating single-pin nets (deduplicated by (designator, pin))
    for net_name, conns in sorted(project.nets.items()):
        if not conns or net_name.upper().startswith(("NC", "NO_CONNECT")):
            continue
        unique_pins = sorted({(c.designator, c.pin) for c in conns if c.designator})
        if len(unique_pins) == 1:
            des, pin = unique_pins[0]
            if _is_testpoint_designator(des):
                continue
            findings.append(
                Finding(
                    rule_id="JLC-ERC-002",
                    severity="critical",
                    category="ERC",
                    title="疑似悬空单节点网络",
                    message=f"网络 `{net_name}` 仅连接到 {des}.{pin or '?'}，可能存在漏连或网络标签拼写错误。",
                    target=f"NET:{net_name}",
                    suggestion=f"检查 `{net_name}` 的拼写与原理图连线；若确为悬空引脚请放置 NC 标识。",
                    evidence={"designator": des, "pin": pin, "sheet": conns[0].sheet},
                )
            )

    # JLC-ERC-003: Unplaced components on PCB (real Sch <-> PCB reconciliation)
    for des in project.unplaced_components:
        findings.append(
            Finding(
                rule_id="JLC-ERC-003",
                severity="critical",
                category="ERC",
                title="器件未放置到 PCB",
                message=f"原理图器件 {des} 尚未同步/布局到 PCB 中，直接出 Gerber 会缺失焊盘。",
                target=des,
                suggestion=f"在嘉立创EDA 中执行“设计 -> 从原理图更新 PCB”，并完成 {des} 的布局布线。",
                evidence={"pcb_title": project.pcb_title, "reconciled": project.has_schematic and project.has_pcb},
            )
        )

    # JLC-SIPI-001: Real decoupling capacitor check (must bridge power net <-> GND and >= 10nF)
    comp_nets: dict[str, set[str]] = {}
    for net_name, conns in project.nets.items():
        for conn in conns:
            comp_nets.setdefault(conn.designator, set()).add(net_name)

    decoupling_caps_by_net: dict[str, list[str]] = {}
    for comp in active_components:
        if not _is_capacitor(comp):
            continue
        cap_nf = _parse_capacitance_nf(comp.value)
        if cap_nf is not None and cap_nf < MIN_DECOUPLING_CAP_NF:
            continue  # Skip small RF/crystal caps like 10pF
        nets_attached = comp_nets.get(comp.designator, set())
        if not any(_is_ground_net(n) for n in nets_attached):
            continue  # Must connect to GND to act as decoupling capacitor
        for net_name in nets_attached:
            if is_power_net(net_name):
                decoupling_caps_by_net.setdefault(net_name, []).append(comp.designator)

    for comp in active_components:
        if not _is_ic_component(comp):
            continue
        ic_power_nets = sorted(
            n for n in comp_nets.get(comp.designator, set()) if is_power_net(n)
        )
        for pnet in ic_power_nets:
            if not decoupling_caps_by_net.get(pnet):
                findings.append(
                    Finding(
                        rule_id="JLC-SIPI-001",
                        severity="warning",
                        category="SI/PI",
                        title="IC 电源网络缺少有效去耦电容",
                        message=(
                            f"芯片 {comp.designator} ({comp.value or 'IC'}) 的供电网络 `{pnet}` "
                            "未检测到跨接至 GND 且容值 >= 10nF 的去耦电容，可能引起上电毛刺或复位异常。"
                        ),
                        target=f"{comp.designator}@{pnet}",
                        suggestion=f"在 {comp.designator} 的 `{pnet}` 引脚附近就近放置 100nF (0.1uF) 陶瓷去耦电容到 GND。",
                        evidence={"ic": comp.designator, "power_net": pnet, "min_cap_nf": MIN_DECOUPLING_CAP_NF},
                    )
                )

    # JLC-DFM-001: Minimum track width (catches <= 0 too!) & JLC-DFM-002: Power track width
    rules = config.design_rules
    for track in project.tracks:
        if track.width_mil <= 0 or track.width_mil < rules.min_track_width_mil:
            findings.append(
                Finding(
                    rule_id="JLC-DFM-001",
                    severity="critical",
                    category="DFM",
                    title="走线线宽低于工艺下限" if track.width_mil > 0 else "走线线宽异常（<= 0 mil）",
                    message=(
                        f"走线 {track.primitive_id} (网络 `{track.net_name or '无网络'}`) 线宽 {track.width_mil:.2f} mil "
                        f"低于当前规则下限 {rules.min_track_width_mil:.2f} mil。"
                    ),
                    target=track.primitive_id,
                    suggestion=f"将该走线加宽至 >= {rules.min_track_width_mil:.1f} mil（嘉立创常规推荐 >= 6 mil）。",
                    evidence={
                        "net": track.net_name,
                        "layer": track.layer,
                        "width_mil": track.width_mil,
                        "limit_mil": rules.min_track_width_mil,
                    },
                )
            )
        elif track.is_power and track.width_mil < rules.min_power_track_width_mil:
            findings.append(
                Finding(
                    rule_id="JLC-DFM-002",
                    severity="warning",
                    category="DFM",
                    title="电源走线偏细",
                    message=(
                        f"电源走线 {track.primitive_id} (网络 `{track.net_name}`) 线宽仅 {track.width_mil:.2f} mil，"
                        f"低于建议电源线宽 {rules.min_power_track_width_mil:.2f} mil，可能带来较大压降和发热。"
                    ),
                    target=track.primitive_id,
                    suggestion=f"将电源网络 `{track.net_name}` 走线加宽至 >= {rules.min_power_track_width_mil:.1f} mil 或改用覆铜。",
                    evidence={
                        "net": track.net_name,
                        "layer": track.layer,
                        "width_mil": track.width_mil,
                        "recommended_mil": rules.min_power_track_width_mil,
                    },
                )
            )

    # JLC-DFM-003: Via drill size (catches <= 0 too!) & JLC-DFM-004: Via annular ring
    for via in project.vias:
        drill_small = via.drill_mil <= 0 or via.drill_mil < rules.min_via_drill_mil
        min_outer = max(rules.min_via_diameter_mil,
                        max(via.drill_mil, rules.min_via_drill_mil) + 2 * rules.min_annular_ring_mil)
        if drill_small:
            findings.append(
                Finding(
                    rule_id="JLC-DFM-003",
                    severity="critical",
                    category="DFM",
                    title="过孔孔径低于工艺下限" if via.drill_mil > 0 else "过孔孔径异常（<= 0 mil）",
                    message=(
                        f"过孔 {via.primitive_id} (网络 `{via.net_name or '无网络'}`) 钻孔 {via.drill_mil:.2f} mil "
                        f"小于当前下限 {rules.min_via_drill_mil:.2f} mil，会增加打样成本或制板风险。"
                    ),
                    target=via.primitive_id,
                    suggestion=f"将过孔孔径调整为 >= {rules.min_via_drill_mil:g} mil、外径 >= {min_outer:g} mil。",
                    evidence={
                        "net": via.net_name,
                        "drill_mil": via.drill_mil,
                        "diameter_mil": via.diameter_mil,
                        "limit_mil": rules.min_via_drill_mil,
                        "recommended_diameter_mil": min_outer,
                    },
                )
            )
        annular_ring = (via.diameter_mil - via.drill_mil) / 2.0
        ring_small = annular_ring < rules.min_annular_ring_mil - 1e-9
        if ring_small or (not drill_small and via.diameter_mil < rules.min_via_diameter_mil):
            standard_or_larger = rules.min_via_diameter_mil >= PROFILES["standard"].min_via_diameter_mil
            findings.append(
                Finding(
                    rule_id="JLC-DFM-004",
                    severity="critical",
                    category="DFM",
                    title="过孔焊环过窄" if ring_small else "过孔外径不足",
                    message=(
                        f"过孔 {via.primitive_id} 单边焊环仅 {annular_ring:.2f} mil "
                        f"小于下限 {rules.min_annular_ring_mil:.2f} mil，钻偏时易破环开路。" if ring_small else
                        f"过孔 {via.primitive_id} 外径 {via.diameter_mil:g} mil 低于下限 {rules.min_via_diameter_mil:g} mil。"
                    ),
                    target=via.primitive_id,
                    suggestion=f"增大过孔外径至 >= {min_outer:g} mil。",
                    evidence={
                        "net": via.net_name,
                        "drill_mil": via.drill_mil,
                        "diameter_mil": via.diameter_mil,
                        "annular_ring_mil": round(annular_ring, 2),
                        "limit_mil": rules.min_annular_ring_mil,
                        "min_diameter_mil": rules.min_via_diameter_mil,
                        "recommended_diameter_mil": max(min_outer, 24.0) if standard_or_larger else round(min_outer, 2),
                    },
                )
            )

    # JLC-DFM-005: Silkscreen overlapping pads (with real geometric overlap evidence)
    if project.silkscreen_on_pad_count > 0:
        detail = ""
        if project.silkscreen_overlaps:
            samples = [f"`{o.text}`↔`{o.pad_id}`" for o in project.silkscreen_overlaps[:5]]
            detail = "（示例：" + "，".join(samples) + "）"
        findings.append(
            Finding(
                rule_id="JLC-DFM-005",
                severity="info",
                category="DFM",
                title="丝印上焊盘提示",
                message=f"检测到 {project.silkscreen_on_pad_count} 处丝印与焊盘重叠{detail}，板厂会自动裁切丝印但可能影响位号可读性。",
                target="SILKSCREEN",
                suggestion="调整丝印位置，确保位号丝印与焊盘保持 >= 6 mil 安全距离。",
                evidence={
                    "count": project.silkscreen_on_pad_count,
                    "overlaps": [o.to_dict() for o in project.silkscreen_overlaps[:10]],
                },
            )
        )

    # JLC-QUA-001: Missing value attribute (exclude non-BOM items)
    for comp in bom_components:
        if not comp.value.strip():
            findings.append(
                Finding(
                    rule_id="JLC-QUA-001",
                    severity="info",
                    category="QUALITY",
                    title="器件未填写标称值",
                    message=f"器件 {comp.designator} 未填写 Value 属性，不利于 BOM 审阅与维修定位。",
                    target=comp.designator,
                    suggestion=f"为 {comp.designator} 补充清晰的参数值或型号。",
                    evidence={"footprint": comp.footprint},
                )
            )

    findings.extend(_geometry_findings(project, config))
    findings.extend(_net_width_findings(project.tracks, config))
    findings.extend(_diff_pair_findings(project.tracks, config))
    findings.extend(_crystal_findings(active_components, comp_nets, config))
    findings, waived = _apply_waivers(findings, project.components, config)

    summary = {"critical": 0, "warning": 0, "info": 0}
    for f in findings:
        summary[f.severity] = summary.get(f.severity, 0) + 1

    penalty_by_rule: dict[str, int] = {}
    for f in findings:
        step = SEVERITY_PENALTY.get(f.severity, 1)
        cap = RULE_PENALTY_CAP.get(f.severity, 10)
        penalty_by_rule[f.rule_id] = min(cap, penalty_by_rule.get(f.rule_id, 0) + step)
    penalty = sum(penalty_by_rule.values())
    score = max(0, 100 - penalty)
    passed = summary["critical"] == 0 and (summary["warning"] == 0 if strict else True)

    metrics = {
        "strict": strict,
        "profile": config.profile,
        "config_path": config.config_path,
        "rule_count": len(RULE_CATALOG),
        "waived_count": len(waived),
        "waived_findings": waived,
        "component_count": len(project.components),
        "active_component_count": len(active_components),
        "bom_component_count": len(bom_components),
        "net_count": len(project.nets),
        "track_count": len(project.tracks),
        "via_count": len(project.vias),
        "pad_count": len(project.pads),
        "silkscreen_overlaps": project.silkscreen_on_pad_count,
        "format_dialect": project.format_dialect,
        "ticket_deletions": project.ticket_deletions,
        "lcsc_coverage_pct": round(
            100.0 * sum(1 for c in bom_components if LCSC_PART_RE.match(c.lcsc_part)) / len(bom_components),
            1,
        )
        if bom_components
        else 100.0,
        "board_layers": project.design_rules.board_layers,
        "files_parsed": len(project.files_parsed),
    }

    result = AuditResult(
        project_name=project.name,
        source_path=project.source_path,
        source_format=project.source_format,
        score=score,
        passed=passed,
        summary=summary,
        findings=findings,
        metrics=metrics,
        warnings=list(project.warnings),
    )
    if baseline_path:
        from .baseline import apply_baseline_path

        return apply_baseline_path(
            result,
            baseline_path,
            strict=strict,
            config_path=config_path,
            profile=profile,
        )
    return result
