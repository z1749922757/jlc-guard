"""Multi-step tool-using AI Agent for JLCEDA Pro hardware audit, inspection, diff, and fix planning."""

from __future__ import annotations

import json
import re
from typing import Any

from .diff_engine import diff_projects
from .eda_bridge import find_easyeda_cli, search_api_docs
from .fix_planner import generate_fix_plan
from .llm_providers import LLMProviderError, complete_messages
from .models import AuditResult, ProjectData
from .parser import load_project
from .rules import run_audit

LOCAL_API_DOCS: dict[str, dict[str, Any]] = {
    "pcb_PrimitiveLine": {
        "class": "PCB_PrimitiveLine",
        "instance": "eda.pcb_PrimitiveLine",
        "methods": [
            "get(primitiveIds): Promise<IPCB_PrimitiveLine | undefined>",
            "getAll(net?, layer?, primitiveLock?): Promise<IPCB_PrimitiveLine[]>",
            "modify(primitiveId, property: { lineWidth?, endX?, endY?, net?, layer? }): Promise<IPCB_PrimitiveLine | undefined>",
        ],
        "unit": "mil",
    },
    "pcb_PrimitiveVia": {
        "class": "PCB_PrimitiveVia",
        "instance": "eda.pcb_PrimitiveVia",
        "methods": [
            "get(primitiveIds): Promise<IPCB_PrimitiveVia | undefined>",
            "modify(primitiveId, property: { net?, diameter?, holeDiameter? }): Promise<IPCB_PrimitiveVia | undefined>",
        ],
        "unit": "mil",
    },
    "pcb_PrimitivePad": {
        "class": "PCB_PrimitivePad",
        "instance": "eda.pcb_PrimitivePad",
        "methods": [
            "get(primitiveIds): Promise<IPCB_PrimitivePad | undefined>",
            "getAll(net?, layer?): Promise<IPCB_PrimitivePad[]>",
        ],
        "unit": "mil",
    },
    "sch_PrimitiveComponent": {
        "class": "SCH_PrimitiveComponent",
        "instance": "eda.sch_PrimitiveComponent",
        "methods": [
            "get(primitiveIds): Promise<ISCH_PrimitiveComponent | undefined>",
            "getAll(): Promise<ISCH_PrimitiveComponent[]>",
            "modify(primitiveId, property): Promise<ISCH_PrimitiveComponent | undefined>",
        ],
        "unit": "0.01 inch (10 mil)",
    },
}

SYSTEM_PROMPT = """你是嘉立创EDA专业版硬件设计与可制造性（DFM/ERC/BOM/SI-PI）首席审查 Agent。
你可以通过调用以下工具获取工程证据，严禁编造器件、料号或 API：
- `audit_project`: 获取当前工程的健康分、统计指标和全部规则告警
- `inspect_component`: 参数 `{"designator": "U1"}`，查询器件属性、网络与焊盘
- `inspect_net`: 参数 `{"net_name": "3V3"}`，查询网络引脚、走线和过孔
- `lookup_eda_api`: 参数 `{"keyword": "pcb_PrimitiveLine"}`，查询真实 EasyEDA Pro 扩展 API 签名
- `diff_with_baseline`: 对比基线工程（仅当提供了 baseline_path 时可用）
- `build_fix_plan`: 生成目标验收表与安全修复 JS 补丁

每一步请只返回一个 JSON 对象：
- 调用工具：`{"action": "tool", "thought": "简短思考", "tool": "工具名", "args": {...}}`
- 输出最终报告：`{"action": "final", "thought": "简短思考", "analysis_markdown": "中文 Markdown 总结（含总体风险结论、Top 3 优先修复建议、建议复核步骤）"}`
"""


def _summarize_obs(obs: Any, limit: int = 220) -> str:
    txt = json.dumps(obs, ensure_ascii=False)
    return txt if len(txt) <= limit else txt[: limit - 3] + "..."


def _build_tool_registry(
    project: ProjectData,
    audit: AuditResult,
    baseline_project: ProjectData | None,
) -> dict[str, Any]:
    def tool_audit_project(_args: dict[str, Any]) -> dict[str, Any]:
        return {
            "project_name": audit.project_name,
            "score": audit.score,
            "passed": audit.passed,
            "summary": audit.summary,
            "metrics": audit.metrics,
            "top_findings": [f.to_dict() for f in audit.findings[:12]],
        }

    def tool_inspect_component(args: dict[str, Any]) -> dict[str, Any]:
        des = str(args.get("designator", "")).strip()
        matches = [c.to_dict() for c in project.components if c.designator == des]
        nets = sorted(n for n, conns in project.nets.items() if any(c.designator == des for c in conns))
        pads = [p.to_dict() for p in project.pads if p.designator == des]
        return {"designator": des, "instances": matches, "nets": nets, "pads": pads}

    def tool_inspect_net(args: dict[str, Any]) -> dict[str, Any]:
        net_name = str(args.get("net_name", "")).strip()
        conns = [c.to_dict() for c in project.nets.get(net_name, [])]
        tracks = [t.to_dict() for t in project.tracks if t.net_name == net_name]
        vias = [v.to_dict() for v in project.vias if v.net_name == net_name]
        return {"net_name": net_name, "connections": conns, "tracks": tracks, "vias": vias}

    def tool_lookup_eda_api(args: dict[str, Any]) -> dict[str, Any]:
        keyword = str(args.get("keyword", "")).strip()
        if find_easyeda_cli():
            cli_res = search_api_docs(keyword)
            if cli_res.get("ok"):
                return {"source": "easyeda-pro cli", "keyword": keyword, "result": cli_res.get("data")}
        for k, doc in LOCAL_API_DOCS.items():
            if keyword.lower() in k.lower() or k.lower() in keyword.lower():
                return {"source": "verified_local_reference", "keyword": keyword, "doc": doc}
        return {
            "source": "verified_local_reference",
            "keyword": keyword,
            "available_keywords": list(LOCAL_API_DOCS.keys()),
        }

    def tool_diff_with_baseline(_args: dict[str, Any]) -> dict[str, Any]:
        if baseline_project is None:
            return {"error": "未提供基线工程 baseline_path。"}
        return diff_projects(baseline_project, project)

    def tool_build_fix_plan(_args: dict[str, Any]) -> dict[str, Any]:
        plan = generate_fix_plan(audit)
        return {
            "total_actions": plan["total_actions"],
            "automatable_actions": plan["automatable_actions"],
            "risk_breakdown": plan["risk_breakdown"],
        }

    return {
        "audit_project": tool_audit_project,
        "inspect_component": tool_inspect_component,
        "inspect_net": tool_inspect_net,
        "lookup_eda_api": tool_lookup_eda_api,
        "diff_with_baseline": tool_diff_with_baseline,
        "build_fix_plan": tool_build_fix_plan,
    }


def _extract_json_object(text: str) -> dict[str, Any] | None:
    stripped = text.strip()
    if stripped.startswith("{"):
        try:
            obj = json.loads(stripped)
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            pass
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", stripped, re.DOTALL)
    if m:
        try:
            obj = json.loads(m.group(1))
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            pass
    return None


def _offline_reasoning(
    audit: AuditResult,
    baseline_diff: dict[str, Any] | None = None,
) -> str:
    if not audit.findings:
        lines = [
            f"总体结论：工程 `{audit.project_name}` 健康分为 **{audit.score}/100**，未检测到阻断性 ERC/DFM/BOM 问题，"
            "满足打样前基础验收条件。",
        ]
        if baseline_diff and baseline_diff.get("has_changes"):
            s = baseline_diff["summary"]
            lines.append(
                f"版本对比摘要：相对基线 `{baseline_diff['old_project']}`，"
                f"器件 +{s['components_added']}/-{s['components_removed']}/~{s['components_modified']}，"
                f"网络 +{s['nets_added']}/-{s['nets_removed']}/~{s['nets_modified']}。"
            )
        lines.extend(
            [
                "",
                "建议复核步骤：",
                "1. 在嘉立创EDA专业版中再执行一次原生 DRC 与飞线清零确认。",
                "2. 导出 Gerber、BOM 与坐标文件前核对立创商城实时库存。",
            ]
        )
        return "\n".join(lines)

    ordered = sorted(
        audit.findings,
        key=lambda f: {"critical": 0, "warning": 1, "info": 2}.get(f.severity, 3),
    )
    top = ordered[:3]
    lines = [
        f"总体结论：工程 `{audit.project_name}` 健康分为 **{audit.score}/100**，"
        f"共发现 **{audit.summary['critical']} 项严重问题、{audit.summary['warning']} 项警告、{audit.summary['info']} 项提示**，"
        + ("建议修复严重项后再提交打样。" if audit.summary["critical"] > 0 else "基础制造红线已通过，可优先优化警告项。"),
    ]
    if baseline_diff and baseline_diff.get("has_changes"):
        s = baseline_diff["summary"]
        lines.append(
            f"版本对比摘要：相对基线 `{baseline_diff['old_project']}`，"
            f"器件 +{s['components_added']}/-{s['components_removed']}/~{s['components_modified']}，"
            f"网络 +{s['nets_added']}/-{s['nets_removed']}/~{s['nets_modified']}。"
        )
    lines.extend(["", "Top 优先修复建议："])
    for idx, f in enumerate(top, start=1):
        lines.append(f"{idx}. **[{f.rule_id}] {f.title}（{f.target}）**：{f.suggestion}")
    lines.extend(
        [
            "",
            "建议复核步骤：",
            "- 使用 `jlc-guard fix-plan` 生成的目标验收表逐项确认影响范围。",
            "- 若本机已安装嘉立创EDA专业版，通过 `jlc-guard fix-plan <project> --apply --session <id>` 执行经审阅的补丁并重跑 DRC。",
            "- 再次运行 `jlc-guard audit --strict` 验证问题已闭环清零。",
        ]
    )
    return "\n".join(lines)


def _run_offline_trace(
    audit: AuditResult,
    tools: dict[str, Any],
    baseline_project: ProjectData | None,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    trace: list[dict[str, Any]] = []
    step = 1

    obs = tools["audit_project"]({})
    trace.append(
        {
            "step": step,
            "thought": "先执行确定性规则审查，获取工程健康分与缺陷清单。",
            "tool": "audit_project",
            "args": {},
            "observation_summary": _summarize_obs({"score": obs["score"], "summary": obs["summary"]}),
        }
    )
    step += 1

    # Inspect top critical component or net if present
    target_comp = next((f.target for f in audit.findings if f.category in {"ERC", "BOM"} and not f.target.startswith("NET:")), None)
    if target_comp:
        obs_c = tools["inspect_component"]({"designator": target_comp})
        trace.append(
            {
                "step": step,
                "thought": f"深入检查高优先级问题器件 `{target_comp}` 的实例、网络与焊盘。",
                "tool": "inspect_component",
                "args": {"designator": target_comp},
                "observation_summary": _summarize_obs({"instances": len(obs_c["instances"]), "nets": obs_c["nets"]}),
            }
        )
        step += 1

    target_net = next((f.target[4:] for f in audit.findings if f.target.startswith("NET:")), None)
    if not target_net:
        target_net = next((str(f.evidence.get("power_net")) for f in audit.findings if f.evidence.get("power_net")), None)
    if target_net:
        obs_n = tools["inspect_net"]({"net_name": target_net})
        trace.append(
            {
                "step": step,
                "thought": f"核查问题网络 `{target_net}` 的引脚连接与走线/过孔情况。",
                "tool": "inspect_net",
                "args": {"net_name": target_net},
                "observation_summary": _summarize_obs(
                    {"connections": len(obs_n["connections"]), "tracks": len(obs_n["tracks"]), "vias": len(obs_n["vias"])}
                ),
            }
        )
        step += 1

    baseline_diff: dict[str, Any] | None = None
    if baseline_project is not None:
        baseline_diff = tools["diff_with_baseline"]({})
        trace.append(
            {
                "step": step,
                "thought": "对比基线版本工程，识别本轮改动范围。",
                "tool": "diff_with_baseline",
                "args": {},
                "observation_summary": _summarize_obs(baseline_diff.get("summary", {})),
            }
        )
        step += 1

    if any(f.rule_id in {"JLC-DFM-001", "JLC-DFM-002", "JLC-DFM-003", "JLC-DFM-004"} for f in audit.findings):
        obs_api = tools["lookup_eda_api"]({"keyword": "pcb_PrimitiveLine"})
        trace.append(
            {
                "step": step,
                "thought": "核对 EasyEDA Pro 扩展 API 签名，防止生成幻觉补丁。",
                "tool": "lookup_eda_api",
                "args": {"keyword": "pcb_PrimitiveLine"},
                "observation_summary": _summarize_obs({"source": obs_api["source"]}),
            }
        )
        step += 1

    obs_plan = tools["build_fix_plan"]({})
    trace.append(
        {
            "step": step,
            "thought": "生成目标验收表与安全修复补丁（默认 dry-run）。",
            "tool": "build_fix_plan",
            "args": {},
            "observation_summary": _summarize_obs(obs_plan),
        }
    )
    return trace, baseline_diff


def run_agent_review(
    project_path: str,
    provider: str = "mock",
    model: str | None = None,
    strict: bool = False,
    baseline_path: str | None = None,
    max_steps: int = 5,
    fallback_offline: bool = True,
) -> dict[str, Any]:
    """Execute a multi-step tool-using Agent review loop."""
    project = load_project(project_path)
    audit = run_audit(project, strict=strict)
    fix_plan = generate_fix_plan(audit)
    baseline_project = load_project(baseline_path) if baseline_path else None
    tools = _build_tool_registry(project, audit, baseline_project)

    agent_trace: list[dict[str, Any]] = []
    baseline_diff: dict[str, Any] | None = None
    analysis = ""
    llm_meta: dict[str, Any]

    if provider.lower().strip() == "mock":
        agent_trace, baseline_diff = _run_offline_trace(audit, tools, baseline_project)
        analysis = _offline_reasoning(audit, baseline_diff)
        llm_meta = {
            "provider": "mock",
            "model": model or "deterministic-offline-v1",
            "mode": "deterministic_offline",
        }
    else:
        messages: list[dict[str, str]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "task": "请审查该嘉立创EDA工程并输出中文总结与修复建议",
                        "project_name": audit.project_name,
                        "score": audit.score,
                        "summary": audit.summary,
                        "has_baseline": baseline_project is not None,
                    },
                    ensure_ascii=False,
                ),
            },
        ]
        try:
            chosen_model = model or ""
            for step in range(1, max_steps + 1):
                llm_res = complete_messages(provider=provider, messages=messages, model=model)
                chosen_model = llm_res["model"]
                content = llm_res["content"]
                parsed = _extract_json_object(content)

                if parsed and parsed.get("action") == "tool":
                    tool_name = str(parsed.get("tool", ""))
                    tool_args = parsed.get("args") if isinstance(parsed.get("args"), dict) else {}
                    thought = str(parsed.get("thought", ""))
                    fn = tools.get(tool_name)
                    if fn is None:
                        obs: Any = {"error": f"未知工具: {tool_name}"}
                    else:
                        obs = fn(tool_args)
                        if tool_name == "diff_with_baseline" and isinstance(obs, dict) and "summary" in obs:
                            baseline_diff = obs
                    agent_trace.append(
                        {
                            "step": step,
                            "thought": thought,
                            "tool": tool_name,
                            "args": tool_args,
                            "observation_summary": _summarize_obs(obs),
                        }
                    )
                    messages.append({"role": "assistant", "content": content})
                    messages.append(
                        {
                            "role": "user",
                            "content": f"工具 `{tool_name}` 返回结果：\n{json.dumps(obs, ensure_ascii=False)}",
                        }
                    )
                    continue

                if parsed and parsed.get("action") == "final":
                    analysis = str(parsed.get("analysis_markdown") or "").strip()
                    agent_trace.append(
                        {
                            "step": step,
                            "thought": str(parsed.get("thought", "汇总证据生成最终审查结论")),
                            "tool": "final",
                            "args": {},
                            "observation_summary": "完成分析报告",
                        }
                    )
                else:
                    analysis = content.strip()
                    agent_trace.append(
                        {
                            "step": step,
                            "thought": "模型直接输出审查报告",
                            "tool": "final",
                            "args": {},
                            "observation_summary": "完成分析报告",
                        }
                    )
                break

            if not analysis:
                analysis = _offline_reasoning(audit, baseline_diff)

            llm_meta = {
                "provider": provider.lower().strip(),
                "model": chosen_model,
                "mode": "live_llm",
            }
        except LLMProviderError as exc:
            if not fallback_offline:
                raise
            agent_trace, baseline_diff = _run_offline_trace(audit, tools, baseline_project)
            analysis = _offline_reasoning(audit, baseline_diff)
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
        "audit_result": audit,
        "agent_trace": agent_trace,
        "baseline_diff": baseline_diff,
        "analysis_markdown": analysis,
        "fix_plan": fix_plan,
    }
