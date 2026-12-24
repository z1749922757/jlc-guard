"""Deterministic ERC / DFM / BOM / SI-PI rule engine for JLCEDA Pro projects."""

from __future__ import annotations

import re
from collections import Counter

from .models import AuditResult, Component, Finding, ProjectData
from .parser import is_power_net

LCSC_PART_RE = re.compile(r"^C\d{4,}$", re.IGNORECASE)
IC_DESIGNATOR_RE = re.compile(r"^(U|IC)\d+", re.IGNORECASE)
CAP_DESIGNATOR_RE = re.compile(r"^C\d+", re.IGNORECASE)
NON_BOM_DESIGNATOR_RE = re.compile(r"^(TP|H|MH|M|FID|MARK|NT|LOGO)\d*$", re.IGNORECASE)
GROUND_NET_RE = re.compile(r"^(GND|AGND|DGND|PGND|VSS|0V|COM)$", re.IGNORECASE)
CAP_VALUE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(p|n|u|µ|μ|m)?f?", re.IGNORECASE)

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


def _is_ground_net(net_name: str) -> bool:
    return bool(GROUND_NET_RE.match(net_name.strip()))


def _parse_capacitance_nf(value: str) -> float | None:
    """Parse a capacitor value string (e.g. '100nF', '0.1uF', '10pF') into nanofarads."""
    if not value:
        return None
    m = CAP_VALUE_RE.search(value.strip())
    if not m:
        return None
    num = float(m.group(1))
    unit = (m.group(2) or "").lower()
    if unit == "p":
        return num / 1000.0
    if unit == "n":
        return num
    if unit in {"u", "µ", "μ"}:
        return num * 1000.0
    if unit == "m":
        return num * 1_000_000.0
    # Ambiguous unitless number
    return None


def _is_testpoint_designator(designator: str) -> bool:
    return bool(re.match(r"^TP\d*$", designator.strip(), re.IGNORECASE))


def run_audit(project: ProjectData, strict: bool = False) -> AuditResult:
    """Run all deterministic hardware quality rules on a parsed project."""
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
    rules = project.design_rules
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
        if via.drill_mil <= 0 or via.drill_mil < rules.min_via_drill_mil:
            findings.append(
                Finding(
                    rule_id="JLC-DFM-003",
                    severity="critical",
                    category="DFM",
                    title="过孔孔径低于嘉立创常规工艺" if via.drill_mil > 0 else "过孔孔径异常（<= 0 mil）",
                    message=(
                        f"过孔 {via.primitive_id} (网络 `{via.net_name or '无网络'}`) 钻孔 {via.drill_mil:.2f} mil "
                        f"小于常规标准 {rules.min_via_drill_mil:.2f} mil (~0.30 mm)，会增加打样成本或制板风险。"
                    ),
                    target=via.primitive_id,
                    suggestion=f"将过孔孔径调整为 >= {rules.min_via_drill_mil:.1f} mil（常用 12 mil / 0.30 mm）。",
                    evidence={
                        "net": via.net_name,
                        "drill_mil": via.drill_mil,
                        "diameter_mil": via.diameter_mil,
                        "limit_mil": rules.min_via_drill_mil,
                    },
                )
            )
        annular_ring = (via.diameter_mil - via.drill_mil) / 2.0
        if annular_ring < rules.min_annular_ring_mil:
            min_outer = round(max(via.drill_mil, rules.min_via_drill_mil) + 2 * rules.min_annular_ring_mil, 2)
            findings.append(
                Finding(
                    rule_id="JLC-DFM-004",
                    severity="critical",
                    category="DFM",
                    title="过孔焊环过窄",
                    message=(
                        f"过孔 {via.primitive_id} 单边焊环仅 {annular_ring:.2f} mil "
                        f"小于下限 {rules.min_annular_ring_mil:.2f} mil，钻偏时易破环开路。"
                    ),
                    target=via.primitive_id,
                    suggestion=f"增大过孔外径至 >= {min_outer:.1f} mil（推荐外径 24 mil / 0.60 mm）。",
                    evidence={
                        "net": via.net_name,
                        "drill_mil": via.drill_mil,
                        "diameter_mil": via.diameter_mil,
                        "annular_ring_mil": round(annular_ring, 2),
                        "limit_mil": rules.min_annular_ring_mil,
                        "recommended_diameter_mil": max(min_outer, 24.0),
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

    return AuditResult(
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
