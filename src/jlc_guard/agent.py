"""AI Agent orchestrator combining deterministic EDA evidence with multi-model LLM reasoning."""

from __future__ import annotations

import json
from typing import Any

from .fix_planner import generate_fix_plan
from .llm_providers import LLMProviderError, complete_chat
from .models import AuditResult
from .parser import load_project
from .rules import run_audit

SYSTEM_PROMPT = (
    "你是嘉立创EDA专业版硬件设计与可制造性（DFM/ERC/BOM/SI-PI）首席审查 Agent。\n"
    "你会收到一份确定性规则引擎从 `.eprj3`/`.epro` 工程中提取的客观问题证据。\n"
    "请严格基于给定证据输出简洁的中文分析，禁止编造不存在的器件、料号或 API：\n"
    "1. 总体风险结论（1-2句话）\n"
    "2. Top 3 优先修复建议（按打样/功能风险从高到低）\n"
    "3. 建议复核的嘉立创EDA验证步骤。"
)


def _offline_reasoning(audit: AuditResult) -> str:
    if not audit.findings:
        return (
            f"总体结论：工程 `{audit.project_name}` 健康分为 **{audit.score}/100**，未检测到阻断性 ERC/DFM/BOM 问题，"
            "满足打样前基础验收条件。\n"
            "建议复核步骤：\n"
            "1. 在嘉立创EDA专业版中再执行一次原生 DRC 与飞线清零确认。\n"
            "2. 导出 Gerber、BOM 与坐标文件前核对立创商城实时库存。"
        )

    ordered = sorted(
        audit.findings,
        key=lambda f: {"critical": 0, "warning": 1, "info": 2}.get(f.severity, 3),
    )
    top = ordered[:3]
    lines = [
        f"总体结论：工程 `{audit.project_name}` 健康分为 **{audit.score}/100**，"
        f"共发现 **{audit.summary['critical']} 项严重问题、{audit.summary['warning']} 项警告、{audit.summary['info']} 项提示**，"
        + ("建议修复严重项后再提交打样。" if audit.summary["critical"] > 0 else "基础制造红线已通过，可优先优化警告项。"),
        "",
        "Top 优先修复建议：",
    ]
    for idx, f in enumerate(top, start=1):
        lines.append(f"{idx}. **[{f.rule_id}] {f.title}（{f.target}）**：{f.suggestion}")
    lines.extend(
        [
            "",
            "建议复核步骤：",
            "- 使用 `jlc-guard fix-plan` 生成的目标验收表逐项确认影响范围。",
            "- 若本机已安装嘉立创EDA专业版，通过 `easyeda-pro invoke` 执行经审阅的补丁并重跑 DRC。",
            "- 再次运行 `jlc-guard audit --strict` 验证问题已闭环清零。",
        ]
    )
    return "\n".join(lines)


def run_agent_review(
    project_path: str,
    provider: str = "mock",
    model: str | None = None,
    strict: bool = False,
    fallback_offline: bool = True,
) -> dict[str, Any]:
    """Execute the full Agent loop: parse -> audit -> fix plan -> LLM synthesis."""
    project = load_project(project_path)
    audit = run_audit(project, strict=strict)
    fix_plan = generate_fix_plan(audit)

    user_prompt = json.dumps(
        {
            "project_name": audit.project_name,
            "score": audit.score,
            "summary": audit.summary,
            "metrics": audit.metrics,
            "findings": [f.to_dict() for f in audit.findings[:20]],
        },
        ensure_ascii=False,
        indent=2,
    )

    llm_meta: dict[str, Any]
    try:
        llm_res = complete_chat(provider=provider, system_prompt=SYSTEM_PROMPT, user_prompt=user_prompt, model=model)
        if llm_res.get("live_llm"):
            analysis = llm_res["content"]
            llm_meta = {
                "provider": llm_res["provider"],
                "model": llm_res["model"],
                "mode": "live_llm",
            }
        else:
            analysis = _offline_reasoning(audit)
            llm_meta = {
                "provider": llm_res["provider"],
                "model": llm_res["model"],
                "mode": "deterministic_offline",
            }
    except LLMProviderError as exc:
        if not fallback_offline:
            raise
        analysis = _offline_reasoning(audit)
        llm_meta = {
            "provider": provider,
            "model": model or "",
            "mode": "fallback_offline",
            "fallback_reason": str(exc),
        }

    return {
        "agent": "jlc-guard-agent",
        "llm": llm_meta,
        "audit": audit.to_dict(),
        "analysis_markdown": analysis,
        "fix_plan": fix_plan,
    }
