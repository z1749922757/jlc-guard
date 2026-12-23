"""Safe, reviewable fix plan generator producing EasyEDA Pro CLI `invoke` JS patches."""

from __future__ import annotations

from typing import Any

from .models import AuditResult, Finding, FixAction


def _build_action(index: int, finding: Finding) -> FixAction:
    action_id = f"FIX-{index:03d}"
    rule_id = finding.rule_id
    target = finding.target

    if rule_id in {"JLC-DFM-001", "JLC-DFM-002"}:
        limit = finding.evidence.get("limit_mil") or finding.evidence.get("recommended_mil") or 12.0
        js = (
            f"// Target: {target} ({rule_id})\n"
            f"const line = await eda.pcb_PrimitiveLine.get('{target}');\n"
            f"if (line) {{ await eda.pcb_PrimitiveLine.modify('{target}', {{ lineWidth: {limit} }}); }}\n"
            f"return {{ ok: Boolean(line), target: '{target}', newWidthMil: {limit} }};"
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
        )

    if rule_id == "JLC-DFM-003":
        limit = finding.evidence.get("limit_mil") or 12.0
        diameter = max(limit + 8.0, finding.evidence.get("diameter_mil") or 24.0)
        js = (
            f"// Target: {target} ({rule_id})\n"
            f"const via = await eda.pcb_PrimitiveVia.get('{target}');\n"
            f"if (via) {{ await eda.pcb_PrimitiveVia.modify('{target}', {{ holeDiameter: {limit}, diameter: {diameter} }}); }}\n"
            f"return {{ ok: Boolean(via), target: '{target}', drillMil: {limit}, diameterMil: {diameter} }};"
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
        )

    if rule_id == "JLC-DFM-004":
        limit = finding.evidence.get("limit_mil") or 3.94
        return FixAction(
            action_id=action_id,
            rule_id=rule_id,
            risk="medium",
            target=target,
            description=f"增大过孔 `{target}` 外径，保证单边焊环 >= {limit} mil。",
            impact_scope="修改过孔外径，需确认不与相邻网络短路。",
            verification_basis="重新运行 DRC 与 `jlc-guard audit`。",
            easyeda_js=(
                f"// Verify API signature first via: easyeda-pro doc api --search pcb_PrimitiveVia\n"
                f"return {{ manualReviewRequired: true, target: '{target}', minAnnularRingMil: {limit} }};"
            ),
            rollback_note="使用 Git 还原 `.epcb2` 文件。",
        )

    if rule_id in {"JLC-BOM-001", "JLC-BOM-002"}:
        return FixAction(
            action_id=action_id,
            rule_id=rule_id,
            risk="low",
            target=target,
            description=f"为器件 `{target}` 查询并绑定有效的立创商城料号 (LCSC Part)。",
            impact_scope="仅更新器件 BOM 属性字段，不改变电气连接与 PCB 几何图形。",
            verification_basis="LCSC 编号匹配 `^C\\d{4,}$`，且在立创商城可检索到对应封装与参数。",
            easyeda_js=(
                f"// Lookup part via library API before updating attribute:\n"
                f"// easyeda-pro doc api --search sch_PrimitiveComponent\n"
                f"return {{ manualPartSelection: true, designator: '{target}', value: '{finding.evidence.get('value', '')}' }};"
            ),
            rollback_note="清空或恢复原 Supplier Part 属性。",
        )

    return FixAction(
        action_id=action_id,
        rule_id=rule_id,
        risk="high" if finding.severity == "critical" else "low",
        target=target,
        description=finding.suggestion,
        impact_scope=f"涉及 {finding.category} 项 `{target}`，建议在嘉立创EDA 界面人工确认后执行。",
        verification_basis=f"重新运行 `jlc-guard audit`，确认 {rule_id} 针对 `{target}` 的告警已消除。",
        easyeda_js=f"// Guided manual step for {rule_id} on {target}\nreturn {{ manualAction: true, rule: '{rule_id}', target: '{target}' }};",
        rollback_note="修改前建议先提交一次 Git 快照或备份工程目录。",
    )


def generate_fix_plan(audit: AuditResult) -> dict[str, Any]:
    """Generate a structured fix plan with acceptance table and dry-run patches."""
    actions = [_build_action(i + 1, f) for i, f in enumerate(audit.findings)]
    return {
        "project_name": audit.project_name,
        "source_path": audit.source_path,
        "score_before": audit.score,
        "total_actions": len(actions),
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
            }
            for a in actions
        ],
        "actions": [a.to_dict() for a in actions],
    }


def render_fix_plan_markdown(plan: dict[str, Any]) -> str:
    """Render the fix plan and acceptance checklist as Chinese Markdown."""
    lines = [
        f"# 安全修复计划与目标验收表：{plan['project_name']}",
        "",
        f"- 工程路径：`{plan['source_path']}`",
        f"- 修复前健康分：**{plan['score_before']} / 100**",
        f"- 修复动作总数：**{plan['total_actions']}**（低风险 {plan['risk_breakdown']['low']} / 中风险 {plan['risk_breakdown']['medium']} / 高风险 {plan['risk_breakdown']['high']}）",
        "- 默认模式：`dry-run`（仅生成审查补丁，不直接改写源文件）",
        "",
        "## 目标验收表",
        "| 编号 | 规则 | 目标 | 预期目标 | 操作影响范围 | 检验依据 | 风险 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in plan["acceptance_table"]:
        lines.append(
            f"| {row['action_id']} | `{row['rule_id']}` | `{row['target']}` | {row['expected_goal']} | "
            f"{row['impact_scope']} | {row['verification_basis']} | {row['risk']} |"
        )
    if not plan["acceptance_table"]:
        lines.append("| - | - | - | 当前工程未发现需要修复的问题 | 无 | `jlc-guard audit` 保持通过 | - |")

    if plan["actions"]:
        lines.extend(["", "## 建议补丁预览（供 `easyeda-pro invoke` 执行）"])
        for action in plan["actions"][:8]:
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
