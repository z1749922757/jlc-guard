"""GitHub pull-request review comment rendering."""

from __future__ import annotations

import json
from typing import Any

from .diff_engine import diff_projects
from .models import AuditResult, ProjectData

COMMENT_MARKER = "<!-- jlc-guard-pr-comment -->"

_PCB_METRIC_LABELS = {
    "track_count": "走线数量",
    "via_count": "过孔数量",
    "pad_count": "焊盘数量",
    "min_track_width_mil": "最小线宽 (mil)",
    "min_via_drill_mil": "最小过孔孔径 (mil)",
    "silkscreen_on_pad_count": "丝印上焊盘数",
    "unplaced_count": "未放置器件数",
}


def _finding_dicts(items: list[Any]) -> list[dict[str, Any]]:
    return [item.to_dict() if hasattr(item, "to_dict") else dict(item) for item in items]


def _md_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\r\n", "<br>").replace("\n", "<br>").replace("\r", "<br>")


def _semantic_payload(diff: dict[str, Any] | None) -> dict[str, Any]:
    if not diff:
        return {"available": False}
    summary = diff.get("summary", {})
    stats = diff.get("pcb_stats", {})
    return {
        "available": True,
        "components_added": summary.get("components_added", 0),
        "components_removed": summary.get("components_removed", 0),
        "components_modified": summary.get("components_modified", 0),
        "nets_added": summary.get("nets_added", 0),
        "nets_removed": summary.get("nets_removed", 0),
        "nets_modified": summary.get("nets_modified", 0),
        "tracks_modified": summary.get("tracks_modified", 0),
        "vias_modified": summary.get("vias_modified", 0),
        "rules_modified": summary.get("design_rules_changed", 0),
        "pcb_metrics": stats,
    }


def build_pr_comment_payload(
    result: AuditResult,
    *,
    raw_result: AuditResult | None = None,
    baseline_result: AuditResult | None = None,
    diff: dict[str, Any] | None = None,
    title: str = "jlc-guard 硬件 PR 审查报告",
) -> dict[str, Any]:
    metrics = result.metrics
    suppressed = metrics.get("baseline_suppressed_findings", [])
    resolved = metrics.get("baseline_resolved_findings", [])
    waived = metrics.get("waived_findings", [])
    board_score = raw_result.score if raw_result is not None else result.score
    return {
        "marker": COMMENT_MARKER,
        "title": title,
        "passed": result.passed,
        "score": board_score,
        "incremental_score": result.score,
        "before_score": baseline_result.score if baseline_result is not None else None,
        "after_score": board_score,
        "status": "passed" if result.passed else "failed",
        "kpis": {
            "new_issues": len(result.findings),
            "resolved_issues": len(resolved),
            "suppressed_preexisting_issues": len(suppressed),
            "waived_issues": len(waived),
        },
        "semantic_diff": _semantic_payload(diff),
        "new_findings": _finding_dicts(result.findings),
        "resolved_findings": resolved,
        "suppressed_findings": suppressed,
        "waived_findings": waived,
    }


def _finding_table(findings: list[dict[str, Any]], empty: str) -> list[str]:
    if not findings:
        return [empty]
    lines = ["| 级别 | 规则 | 目标 | 问题 | 建议 |", "| --- | --- | --- | --- | --- |"]
    for item in findings:
        title = _md_cell(item.get("title", ""))
        message = _md_cell(item.get("message", ""))
        issue = f"{title}：{message}" if title and message else (title or message)
        lines.append(
            f"| {_md_cell(item.get('severity', ''))} | `{_md_cell(item.get('rule_id', ''))}` | "
            f"`{_md_cell(item.get('target', ''))}` | {issue} | {_md_cell(item.get('suggestion', ''))} |"
        )
    return lines


def render_pr_comment_markdown(payload: dict[str, Any]) -> str:
    status = "✅ 通过" if payload["passed"] else "❌ 未通过"
    before = payload.get("before_score")
    score = f"{before} → {payload['after_score']}" if before is not None else str(payload["score"])
    kpis = payload["kpis"]
    lines = [
        COMMENT_MARKER,
        f"## {payload.get('title', 'jlc-guard 硬件 PR 审查报告')}",
        "",
        f"**门禁状态：** {status}  |  **工程健康分：** **{score} / 100**",
        "",
        "### 审查摘要",
        "",
        f"- **新增问题：** {kpis['new_issues']}",
        f"- **已修复问题：** {kpis['resolved_issues']}",
        f"- **存量抑制问题：** {kpis['suppressed_preexisting_issues']}",
        f"- **已豁免问题：** {kpis['waived_issues']}",
        "",
        "### 语义级硬件 Diff",
        "",
    ]
    semantic = payload["semantic_diff"]
    if not semantic.get("available"):
        lines.append("未提供基线工程目录/归档包，本次仅展示当前版本审查结果。")
    else:
        lines.extend(
            [
                f"- 器件变更：**+{semantic['components_added']} / -{semantic['components_removed']} / ~{semantic['components_modified']}**",
                f"- 网络变更：**+{semantic['nets_added']} / -{semantic['nets_removed']} / ~{semantic['nets_modified']}**",
                f"- 走线修改：**{semantic['tracks_modified']}** 条；过孔修改：**{semantic['vias_modified']}** 个；设计规则变更：**{semantic['rules_modified']}** 项",
            ]
        )
        lines.append("")
        lines.append("| PCB 指标 | 基线 | 目标 | 变化 |")
        lines.append("| --- | ---: | ---: | ---: |")
        for key, stat in semantic.get("pcb_metrics", {}).items():
            label = _PCB_METRIC_LABELS.get(key, key)
            before_value = stat.get("before")
            after_value = stat.get("after")
            try:
                raw_delta = after_value - before_value
                delta = f"+{round(raw_delta, 2):g}" if raw_delta > 0 else f"{round(raw_delta, 2):g}"
            except TypeError:
                delta = "-"
            lines.append(f"| {_md_cell(label)} | {before_value} | {after_value} | {delta} |")
    lines.extend(["", "### 新增问题清单", ""])
    lines.extend(_finding_table(payload["new_findings"], "未检测到新增问题。"))
    lines.extend(["", "<details>", f"<summary>已修复问题（{kpis['resolved_issues']}）</summary>", ""])
    lines.extend(_finding_table(payload["resolved_findings"], "本次变更无已消除的基线问题。"))
    lines.extend(["", "</details>", "", "<details>", f"<summary>存量抑制与已豁免问题（{kpis['suppressed_preexisting_issues'] + kpis['waived_issues']}）</summary>", ""])
    preexisting = payload["suppressed_findings"] + payload["waived_findings"]
    lines.extend(_finding_table(preexisting, "无存量抑制或已豁免问题。"))
    lines.extend(["", "</details>", ""])
    return "\n".join(lines)


def render_pr_comment(
    result: AuditResult,
    *,
    raw_result: AuditResult | None = None,
    baseline_result: AuditResult | None = None,
    diff: dict[str, Any] | None = None,
    output_format: str = "md",
    title: str = "jlc-guard 硬件 PR 审查报告",
) -> str:
    payload = build_pr_comment_payload(
        result,
        raw_result=raw_result,
        baseline_result=baseline_result,
        diff=diff,
        title=title,
    )
    if output_format == "json":
        return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    return render_pr_comment_markdown(payload)


def semantic_diff(old: ProjectData, new: ProjectData) -> dict[str, Any]:
    return diff_projects(old, new)
