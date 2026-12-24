"""Safe, reviewable fix plan generator producing escaped EasyEDA Pro CLI `invoke` JS patches."""

from __future__ import annotations

import json
from typing import Any

from .eda_bridge import invoke_js
from .models import AuditResult, Finding, FixAction


def _js_str(value: Any) -> str:
    """Safely encode any value as a JavaScript string literal."""
    return json.dumps(str(value), ensure_ascii=False)


def _build_action(index: int, finding: Finding) -> FixAction:
    action_id = f"FIX-{index:03d}"
    rule_id = finding.rule_id
    target = finding.target
    t_js = _js_str(target)

    if rule_id in {"JLC-DFM-001", "JLC-DFM-002"}:
        limit = float(finding.evidence.get("limit_mil") or finding.evidence.get("recommended_mil") or 12.0)
        js = (
            f"// Target: {target} ({rule_id})\n"
            f"const id = {t_js};\n"
            f"const line = await eda.pcb_PrimitiveLine.get(id);\n"
            f"if (!line) return {{ ok: false, target: id, reason: 'line_not_found' }};\n"
            f"await eda.pcb_PrimitiveLine.modify(id, {{ lineWidth: {limit} }});\n"
            f"const refreshed = await eda.pcb_PrimitiveLine.get(id);\n"
            f"return {{ ok: Boolean(refreshed), target: id, widthMil: refreshed?.getState_LineWidth?.() ?? {limit} }};"
        )
        return FixAction(
            action_id=action_id,
            rule_id=rule_id,
            risk="medium",
            target=target,
            description=f"将走线 `{target}` 线宽调整至 {limit} mil。",
            impact_scope="仅修改该 PCB 走线图元线宽，需重新跑 DRC 检查间距。",
            verification_basis=f"重新运行 `jlc-guard audit` 后 {rule_id} 告警消失，且嘉立创EDA DRC 无间距报错。",
            easyeda_js=js,
            rollback_note="在嘉立创EDA 中执行 Ctrl+Z 撤销，或通过 Git 还原对应 `.epcb2` 文件。",
            automatable=True,
        )

    if rule_id == "JLC-DFM-003":
        limit = float(finding.evidence.get("limit_mil") or 12.0)
        diameter = float(max(limit + 8.0, finding.evidence.get("diameter_mil") or 24.0))
        js = (
            f"// Target: {target} ({rule_id})\n"
            f"const id = {t_js};\n"
            f"const via = await eda.pcb_PrimitiveVia.get(id);\n"
            f"if (!via) return {{ ok: false, target: id, reason: 'via_not_found' }};\n"
            f"await eda.pcb_PrimitiveVia.modify(id, {{ holeDiameter: {limit}, diameter: {diameter} }});\n"
            f"const refreshed = await eda.pcb_PrimitiveVia.get(id);\n"
            f"return {{ ok: Boolean(refreshed), target: id, diameterMil: refreshed?.getState_Diameter?.() ?? {diameter}, drillMil: {limit} }};"
        )
        return FixAction(
            action_id=action_id,
            rule_id=rule_id,
            risk="medium",
            target=target,
            description=f"将过孔 `{target}` 孔径调整为 {limit} mil、外径 {diameter} mil。",
            impact_scope="修改单个过孔钻孔与外径尺寸，需复核周边间距。",
            verification_basis="重新运行 `jlc-guard audit` 确认过孔孔径与焊环规则均通过。",
            easyeda_js=js,
            rollback_note="在嘉立创EDA 中执行 Ctrl+Z 或还原 `.epcb2`。",
            automatable=True,
        )

    if rule_id == "JLC-DFM-004":
        drill = float(finding.evidence.get("drill_mil") or 12.0)
        limit_ring = float(finding.evidence.get("limit_mil") or 3.94)
        new_diameter = float(
            finding.evidence.get("recommended_diameter_mil") or round(drill + 2.0 * limit_ring, 2)
        )
        js = (
            f"// Target: {target} ({rule_id}) - preserve drill, widen outer diameter\n"
            f"const id = {t_js};\n"
            f"const via = await eda.pcb_PrimitiveVia.get(id);\n"
            f"if (!via) return {{ ok: false, target: id, reason: 'via_not_found' }};\n"
            f"await eda.pcb_PrimitiveVia.modify(id, {{ diameter: {new_diameter} }});\n"
            f"const refreshed = await eda.pcb_PrimitiveVia.get(id);\n"
            f"return {{ ok: Boolean(refreshed), target: id, diameterMil: refreshed?.getState_Diameter?.() ?? {new_diameter}, minAnnularRingMil: {limit_ring} }};"
        )
        return FixAction(
            action_id=action_id,
            rule_id=rule_id,
            risk="medium",
            target=target,
            description=f"增大过孔 `{target}` 外径至 {new_diameter} mil，保证单边焊环 >= {limit_ring} mil。",
            impact_scope="修改过孔外径，需确认不与相邻网络短路。",
            verification_basis="重新运行 DRC 与 `jlc-guard audit` 确认焊环满足工艺下限。",
            easyeda_js=js,
            rollback_note="在嘉立创EDA 中执行 Ctrl+Z 或还原 `.epcb2`。",
            automatable=True,
        )

    if rule_id in {"JLC-BOM-001", "JLC-BOM-002", "JLC-QUA-001"}:
        val_js = _js_str(finding.evidence.get("value", ""))
        rule_js = _js_str(rule_id)
        return FixAction(
            action_id=action_id,
            rule_id=rule_id,
            risk="low",
            target=target,
            description=finding.suggestion,
            impact_scope="仅更新器件 BOM 属性字段，不改变电气连接与 PCB 几何图形。",
            verification_basis="重新运行 `jlc-guard audit`，确认 LCSC 编号匹配 `^C\\d{4,}$` 且标称值完整。",
            easyeda_js=(
                f"// Verify API signature via: easyeda-pro doc api --search sch_PrimitiveComponent\n"
                f"return {{ manualPartReview: true, rule: {rule_js}, designator: {t_js}, value: {val_js} }};"
            ),
            rollback_note="恢复原 Supplier Part 或 Value 属性。",
            automatable=False,
        )

    rule_js = _js_str(rule_id)
    return FixAction(
        action_id=action_id,
        rule_id=rule_id,
        risk="high" if finding.severity == "critical" else "low",
        target=target,
        description=finding.suggestion,
        impact_scope=f"涉及 {finding.category} 项 `{target}`，建议在嘉立创EDA 界面人工确认后执行。",
        verification_basis=f"重新运行 `jlc-guard audit`，确认 {rule_id} 针对 `{target}` 的告警已消除。",
        easyeda_js=(
            f"// Guided manual step for {rule_id} on {target}\n"
            f"return {{ manualAction: true, rule: {rule_js}, target: {t_js} }};"
        ),
        rollback_note="修改前建议先提交一次 Git 快照或备份工程目录。",
        automatable=False,
    )


def generate_fix_plan(audit: AuditResult) -> dict[str, Any]:
    """Generate a structured fix plan with acceptance table and dry-run patches."""
    actions = [_build_action(i + 1, f) for i, f in enumerate(audit.findings)]
    return {
        "project_name": audit.project_name,
        "source_path": audit.source_path,
        "score_before": audit.score,
        "total_actions": len(actions),
        "automatable_actions": sum(1 for a in actions if a.automatable),
        "risk_breakdown": {
            "low": sum(1 for a in actions if a.risk == "low"),
            "medium": sum(1 for a in actions if a.risk == "medium"),
            "high": sum(1 for a in actions if a.risk == "high"),
        },
        "dry_run_default": True,
        "acceptance_table": [
            {
                "action_id": a.action_id,
                "rule_id": a.rule_id,
                "target": a.target,
                "expected_goal": a.description,
                "impact_scope": a.impact_scope,
                "verification_basis": a.verification_basis,
                "risk": a.risk,
                "automatable": a.automatable,
            }
            for a in actions
        ],
        "actions": [a.to_dict() for a in actions],
    }


def apply_fix_plan(plan: dict[str, Any], session_id: str, dry_run: bool = True) -> dict[str, Any]:
    """Apply automatable JS patches via EasyEDA Pro CLI `invoke`, or preview in dry-run mode."""
    results: list[dict[str, Any]] = []
    for action in plan.get("actions", []):
        if not action.get("automatable"):
            results.append(
                {
                    "action_id": action["action_id"],
                    "rule_id": action["rule_id"],
                    "target": action["target"],
                    "status": "skipped_manual",
                }
            )
            continue

        if dry_run:
            results.append(
                {
                    "action_id": action["action_id"],
                    "rule_id": action["rule_id"],
                    "target": action["target"],
                    "status": "dry_run",
                    "easyeda_js": action["easyeda_js"],
                }
            )
            continue

        res = invoke_js(session_id, action["easyeda_js"])
        results.append(
            {
                "action_id": action["action_id"],
                "rule_id": action["rule_id"],
                "target": action["target"],
                "status": "applied" if res.get("ok") else "failed",
                "cli_result": res,
            }
        )

    return {
        "dry_run": dry_run,
        "session_id": session_id,
        "total": len(results),
        "applied": sum(1 for r in results if r["status"] == "applied"),
        "failed": sum(1 for r in results if r["status"] == "failed"),
        "skipped_manual": sum(1 for r in results if r["status"] == "skipped_manual"),
        "results": results,
    }


def render_fix_plan_markdown(plan: dict[str, Any]) -> str:
    """Render the fix plan and acceptance checklist as Chinese Markdown."""
    lines = [
        f"# 安全修复计划与目标验收表：{plan['project_name']}",
        "",
        f"- 工程路径：`{plan['source_path']}`",
        f"- 修复前健康分：**{plan['score_before']} / 100**",
        f"- 修复动作总数：**{plan['total_actions']}**（可自动执行 {plan.get('automatable_actions', 0)} / 风险分布：低 {plan['risk_breakdown']['low']} · 中 {plan['risk_breakdown']['medium']} · 高 {plan['risk_breakdown']['high']}）",
        "- 默认模式：`dry-run`（仅生成审查补丁，不直接改写源文件；传 `--apply --session <id>` 才执行）",
        "",
        "## 目标验收表",
        "| 编号 | 规则 | 目标 | 预期目标 | 操作影响范围 | 检验依据 | 风险 | 自动 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in plan["acceptance_table"]:
        auto_tag = "是" if row.get("automatable") else "人工"
        lines.append(
            f"| {row['action_id']} | `{row['rule_id']}` | `{row['target']}` | {row['expected_goal']} | "
            f"{row['impact_scope']} | {row['verification_basis']} | {row['risk']} | {auto_tag} |"
        )
    if not plan["acceptance_table"]:
        lines.append("| - | - | - | 当前工程未发现需要修复的问题 | 无 | `jlc-guard audit` 保持通过 | - | - |")

    if plan["actions"]:
        lines.extend(["", "## 建议补丁预览（供 `easyeda-pro invoke` 执行）"])
        for action in plan["actions"][:12]:
            lines.extend(
                [
                    f"### {action['action_id']} · `{action['rule_id']}` → `{action['target']}`",
                    f"- 回滚方式：{action['rollback_note']}",
                    "```javascript",
                    action["easyeda_js"],
                    "```",
                    "",
                ]
            )
    return "\n".join(lines) + "\n"
