"""Deterministic ERC / DFM / BOM / SI-PI rule engine for JLCEDA Pro projects."""

from __future__ import annotations

import re
from collections import Counter

from .models import AuditResult, Component, Finding, ProjectData
from .parser import is_power_net

LCSC_PART_RE = re.compile(r"^C\d{4,}$", re.IGNORECASE)
IC_DESIGNATOR_RE = re.compile(r"^(U|IC)\d+", re.IGNORECASE)
CAP_DESIGNATOR_RE = re.compile(r"^C\d+", re.IGNORECASE)

SEVERITY_PENALTY = {
    "critical": 15,
    "warning": 5,
    "info": 1,
}


def _is_ic_component(comp: Component) -> bool:
    if comp.category.lower() in {"ic", "mcu", "soc", "regulator", "pmic", "opamp"}:
        return True
    return bool(IC_DESIGNATOR_RE.match(comp.designator))


def _is_capacitor(comp: Component) -> bool:
    if comp.category.lower() in {"capacitor", "cap"}:
        return True
    return bool(CAP_DESIGNATOR_RE.match(comp.designator))


def run_audit(project: ProjectData, strict: bool = False) -> AuditResult:
    """Run all deterministic hardware quality rules on a parsed project."""
    findings: list[Finding] = []
    active_components = [c for c in project.components if not c.dnp]

    # JLC-BOM-001: Missing or malformed LCSC part number
    for comp in active_components:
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

    # JLC-BOM-003: Missing footprint
    for comp in active_components:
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

    # JLC-ERC-001: Duplicate designators
    des_counts = Counter(c.designator for c in project.components)
    for des, count in sorted(des_counts.items()):
        if count > 1:
            findings.append(
                Finding(
                    rule_id="JLC-ERC-001",
                    severity="critical",
                    category="ERC",
                    title="位号重复",
                    message=f"位号 {des} 在工程中出现了 {count} 次，会导致网表冲突与贴片错误。",
                    target=des,
                    suggestion=f"使用嘉立创EDA 重新标注位号功能，确保 {des} 全局唯一。",
                    evidence={"count": count},
                )
            )

    # JLC-ERC-002: Single-pin (floating) nets
    for net_name, conns in sorted(project.nets.items()):
        if net_name.upper().startswith(("NC", "NO_CONNECT")):
            continue
        if len(conns) == 1:
            only = conns[0]
            findings.append(
                Finding(
                    rule_id="JLC-ERC-002",
                    severity="critical",
                    category="ERC",
                    title="疑似悬空单节点网络",
                    message=f"网络 `{net_name}` 仅连接到 {only.designator}.{only.pin or '?'}，可能存在漏连或网络标签拼写错误。",
                    target=f"NET:{net_name}",
                    suggestion=f"检查 `{net_name}` 的拼写与原理图连线；若确为悬空引脚请放置 NC 标识。",
                    evidence={"designator": only.designator, "pin": only.pin, "sheet": only.sheet},
                )
            )

    # JLC-ERC-003: Unplaced components on PCB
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
                evidence={"pcb_title": project.pcb_title},
            )
        )

    # JLC-SIPI-001: Power decoupling capacitor check per active IC
    caps_by_net: dict[str, list[str]] = {}
    for net_name, conns in project.nets.items():
        if not is_power_net(net_name):
            continue
        for conn in conns:
            comp = next((c for c in active_components if c.designator == conn.designator), None)
            if comp and _is_capacitor(comp):
                caps_by_net.setdefault(net_name, []).append(comp.designator)

    for comp in active_components:
        if not _is_ic_component(comp):
            continue
        ic_power_nets = sorted(
            {
                net_name
                for net_name, conns in project.nets.items()
                if is_power_net(net_name) and any(c.designator == comp.designator for c in conns)
            }
        )
        for pnet in ic_power_nets:
            if not caps_by_net.get(pnet):
                findings.append(
                    Finding(
                        rule_id="JLC-SIPI-001",
                        severity="warning",
                        category="SI/PI",
                        title="IC 电源网络缺少去耦电容",
                        message=f"芯片 {comp.designator} ({comp.value or 'IC'}) 的供电网络 `{pnet}` 未检测到任何去耦电容，可能引起上电毛刺或复位异常。",
                        target=f"{comp.designator}@{pnet}",
                        suggestion=f"在 {comp.designator} 的 `{pnet}` 引脚附近就近放置 0.1uF (100nF) 陶瓷去耦电容到 GND。",
                        evidence={"ic": comp.designator, "power_net": pnet},
                    )
                )

    # JLC-DFM-001: Minimum track width & JLC-DFM-002: Power track width
    rules = project.design_rules
    for track in project.tracks:
        if track.width_mil < rules.min_track_width_mil:
            findings.append(
                Finding(
                    rule_id="JLC-DFM-001",
                    severity="critical",
                    category="DFM",
                    title="走线线宽低于工艺下限",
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

    # JLC-DFM-003: Via drill size & JLC-DFM-004: Via annular ring
    for via in project.vias:
        if via.drill_mil < rules.min_via_drill_mil:
            findings.append(
                Finding(
                    rule_id="JLC-DFM-003",
                    severity="critical",
                    category="DFM",
                    title="过孔孔径低于嘉立创常规工艺",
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
                    suggestion=f"增大过孔外径至 >= {via.drill_mil + 2 * rules.min_annular_ring_mil:.1f} mil（推荐外径 24 mil / 0.60 mm）。",
                    evidence={
                        "net": via.net_name,
                        "annular_ring_mil": round(annular_ring, 2),
                        "limit_mil": rules.min_annular_ring_mil,
                    },
                )
            )

    # JLC-DFM-005: Silkscreen overlapping pads
    if project.silkscreen_on_pad_count > 0:
        findings.append(
            Finding(
                rule_id="JLC-DFM-005",
                severity="info",
                category="DFM",
                title="丝印上焊盘提示",
                message=f"检测到 {project.silkscreen_on_pad_count} 处丝印与焊盘重叠，板厂会自动裁切丝印但可能影响位号可读性。",
                target="SILKSCREEN",
                suggestion="调整丝印位置，确保位号丝印与焊盘保持 >= 6 mil 安全距离。",
                evidence={"count": project.silkscreen_on_pad_count},
            )
        )

    # JLC-QUA-001: Missing value attribute
    for comp in active_components:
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

    penalty = sum(SEVERITY_PENALTY.get(f.severity, 1) for f in findings)
    score = max(0, 100 - penalty)
    passed = summary["critical"] == 0 and (summary["warning"] == 0 if strict else True)

    metrics = {
        "component_count": len(project.components),
        "active_component_count": len(active_components),
        "net_count": len(project.nets),
        "track_count": len(project.tracks),
        "via_count": len(project.vias),
        "lcsc_coverage_pct": round(
            100.0 * sum(1 for c in active_components if LCSC_PART_RE.match(c.lcsc_part)) / len(active_components),
            1,
        )
        if active_components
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
