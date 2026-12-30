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
你必须通过调用下方工具获取真实工程证据后再下结论，严禁编造任何未在工具返回中出现过的器件位号、LCSC 料号、网络名或 API 名称。

可用工具：
- `audit_project`: 参数 `{}`，获取当前工程健康分、统计指标和全部规则告警（请第一步必调此工具）
- `inspect_component`: 参数 `{"designator": "U1"}`，查询器件属性、网络与焊盘
- `inspect_net`: 参数 `{"net_name": "3V3"}`，查询网络引脚、走线和过孔
- `lookup_eda_api`: 参数 `{"keyword": "pcb_PrimitiveLine"}`，查询真实 EasyEDA Pro 扩展 API 签名
- `diff_with_baseline`: 参数 `{}`，对比基线工程（仅当 has_baseline=true 时调用）
- `build_fix_plan`: 参数 `{}`，生成目标验收表与安全修复 JS 补丁统计

严格输出协议（每一步只返回一个合法 JSON 对象，不要输出额外解释文字；JSON 字符串内的换行请转义为 \\n）：
1. 调用工具时返回：
{"action": "tool", "thought": "简短思考", "tool": "工具名", "args": {}}
2. 收集足够证据后输出最终报告时返回：
{"action": "final", "thought": "简短思考", "analysis_markdown": "中文 Markdown 总结（若工程存在告警，请引用真实规则编号与位号/图元 ID；若告警为 0，切勿编造或提及未触发的规则编号，应重点总结基线变更与复核建议；包含：总体风险结论、Top 3 优先修复/复核建议、建议复核步骤）"}
"""

_KNOWN_TOOLS = {
    "audit_project",
    "inspect_component",
    "inspect_net",
    "lookup_eda_api",
    "diff_with_baseline",
    "build_fix_plan",
}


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
            "metrics": {key: value for key, value in audit.metrics.items() if key != "waived_findings"},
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


def _strip_reasoning_tags(text: str) -> str:
    """Strip inline `<think>...</think>` or `<reasoning>...</reasoning>` tags produced by reasoning models."""
    cleaned = re.sub(r"<(?:think|reasoning)>.*?</(?:think|reasoning)>", "", text, flags=re.DOTALL | re.IGNORECASE)
    return cleaned.strip()


def _escape_raw_newlines_in_json_strings(raw: str) -> str:
    """Repair JSON objects where an LLM emitted literal newlines/tabs inside double-quoted strings."""
    out: list[str] = []
    in_str = False
    escaped = False
    for ch in raw:
        if escaped:
            out.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_str:
            out.append(ch)
            escaped = True
            continue
        if ch == '"':
            in_str = not in_str
            out.append(ch)
            continue
        if in_str and ch == "\n":
            out.append("\\n")
        elif in_str and ch == "\r":
            out.append("\\r")
        elif in_str and ch == "\t":
            out.append("\\t")
        else:
            out.append(ch)
    return "".join(out)


def _balance_missing_closing_braces(raw: str) -> str:
    """Append missing trailing `}` when an LLM omits 1-2 closing braces on an otherwise valid JSON object."""
    depth = 0
    in_str = False
    escaped = False
    for ch in raw:
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_str:
            escaped = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if not in_str:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
    if not in_str and 0 < depth <= 2:
        return raw + ("}" * depth)
    return raw


def _try_loads_dict(candidate: str) -> tuple[dict[str, Any] | None, bool]:
    """Parse JSON dict directly, or after repairing raw newlines, trailing commas, or missing closing braces."""
    try:
        obj = json.loads(candidate)
        if isinstance(obj, dict):
            return obj, False
    except json.JSONDecodeError:
        pass

    repaired = _escape_raw_newlines_in_json_strings(candidate)
    repaired = re.sub(r",\s*([}\]])", r"\1", repaired)
    repaired = _balance_missing_closing_braces(repaired)
    try:
        obj = json.loads(repaired)
        if isinstance(obj, dict):
            return obj, True
    except json.JSONDecodeError:
        pass
    return None, False


def _scan_balanced_json_objects(text: str) -> list[str]:
    """Scan balanced `{ ... }` slices in text while respecting JSON string quoting."""
    slices: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        if text[i] != "{":
            i += 1
            continue
        depth = 0
        in_str = False
        escaped = False
        j = i
        while j < n:
            ch = text[j]
            if escaped:
                escaped = False
            elif ch == "\\" and in_str:
                escaped = True
            elif ch == '"':
                in_str = not in_str
            elif not in_str:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        slices.append(text[i : j + 1])
                        i = j
                        break
            j += 1
        i += 1
    return slices


def _normalize_agent_payload(obj: dict[str, Any]) -> dict[str, Any]:
    """Normalize minor schema variations across LLM vendors into `{action, thought, tool, args, analysis_markdown}`."""
    norm = dict(obj)
    action = str(norm.get("action") or "").strip().lower()
    tool_name = str(norm.get("tool") or norm.get("tool_name") or norm.get("name") or "").strip()

    if action in {"tool", "tool_call", "call_tool", "function"} or (not action and tool_name in _KNOWN_TOOLS):
        norm["action"] = "tool"
        norm["tool"] = tool_name
        raw_args = norm.get("args")
        if raw_args is None:
            for alt in ("arguments", "parameters", "params", "input"):
                if alt in norm:
                    raw_args = norm[alt]
                    break
        if isinstance(raw_args, str):
            parsed_args, _ = _try_loads_dict(raw_args)
            raw_args = parsed_args if parsed_args is not None else {}
        norm["args"] = raw_args if isinstance(raw_args, dict) else {}
        return norm

    if action in {"final", "answer", "finish", "done", "report"} or any(
        k in norm for k in ("analysis_markdown", "final_answer", "report", "summary")
    ):
        norm["action"] = "final"
        if not norm.get("analysis_markdown"):
            for alt in ("final_answer", "report", "markdown", "content", "summary"):
                if norm.get(alt):
                    norm["analysis_markdown"] = str(norm[alt])
                    break
        return norm

    return norm


def _extract_json_object_with_meta(text: str) -> tuple[dict[str, Any] | None, bool]:
    """Extract and normalize an Agent JSON object from arbitrary multi-vendor LLM output."""
    cleaned = _strip_reasoning_tags(text)
    if not cleaned:
        return None, False

    had_tags = cleaned != text.strip()

    # 1. Whole-string parse
    if cleaned.startswith("{"):
        obj, repaired = _try_loads_dict(cleaned)
        if obj is not None:
            return _normalize_agent_payload(obj), (repaired or had_tags)

    # 2. Fenced markdown code blocks (handles nested braces cleanly)
    for m in re.finditer(r"```(?:json|JSON)?\s*\n?(.*?)\n?```", cleaned, re.DOTALL):
        block = m.group(1).strip()
        if not block.startswith("{"):
            continue
        obj, repaired = _try_loads_dict(block)
        if obj is not None:
            return _normalize_agent_payload(obj), True

    # 3. Balanced-brace scan across preamble/epilogue prose
    candidates: list[tuple[dict[str, Any], bool]] = []
    for raw_slice in _scan_balanced_json_objects(cleaned):
        obj, _repaired = _try_loads_dict(raw_slice)
        if obj is not None:
            candidates.append((_normalize_agent_payload(obj), True))

    for obj, repaired in candidates:
        if obj.get("action") in {"tool", "final"}:
            return obj, repaired
    if candidates:
        return candidates[0]

    # 4. Fallback: prose prefix followed by an object missing 1-2 trailing closing braces
    first_brace = cleaned.find("{")
    if first_brace > 0:
        obj, _repaired = _try_loads_dict(cleaned[first_brace:])
        if obj is not None:
            return _normalize_agent_payload(obj), True
    return None, False


def _extract_json_object(text: str) -> dict[str, Any] | None:
    obj, _ = _extract_json_object_with_meta(text)
    return obj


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
            added_c = [d for c in baseline_diff.get("components", {}).get("added", []) if (d := c.get("designator"))]
            removed_c = [d for c in baseline_diff.get("components", {}).get("removed", []) if (d := c.get("designator"))]
            mod_c = [d for c in baseline_diff.get("components", {}).get("modified", []) if (d := c.get("designator"))]
            added_n = [n for n in baseline_diff.get("nets", {}).get("added", []) if n]
            mod_t = [
                tid
                for t in baseline_diff.get("tracks", {}).get("modified", [])
                if (tid := t.get("primitive_id") or t.get("id"))
            ]
            mod_v = [
                vid
                for v in baseline_diff.get("vias", {}).get("modified", [])
                if (vid := v.get("primitive_id") or v.get("id"))
            ]
            lines.append(
                f"版本对比摘要：相对基线 `{baseline_diff['old_project']}`，"
                f"器件 +{s['components_added']}/-{s['components_removed']}/~{s['components_modified']}，"
                f"网络 +{s['nets_added']}/-{s['nets_removed']}/~{s['nets_modified']}。"
            )
            detail_parts = []
            if added_c:
                detail_parts.append(f"新增器件 `{', '.join(added_c)}`")
            if removed_c:
                detail_parts.append(f"移除器件 `{', '.join(removed_c)}`")
            if mod_c:
                detail_parts.append(f"修改器件 `{', '.join(mod_c)}`")
            if added_n:
                detail_parts.append(f"新增网络 `{', '.join(added_n)}`")
            if mod_t:
                detail_parts.append(f"走线变更 `{', '.join(mod_t)}`")
            if mod_v:
                detail_parts.append(f"过孔变更 `{', '.join(mod_v)}`")
            if detail_parts:
                lines.append("主要变更项：" + "；".join(detail_parts) + "。")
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
            "- 若本机已安装嘉立创EDA专业版，通过 `jlc-guard fix-plan <project> --apply --auto-open` 执行经审阅的补丁并重跑 DRC。",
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
    base_url: str | None = None,
    api_key: str | None = None,
    timeout: int = 90,
    config_path: str | None = None,
    profile: str | None = None,
) -> dict[str, Any]:
    """Execute a multi-step tool-using Agent review loop."""
    project = load_project(project_path)
    audit = run_audit(project, strict=strict, config_path=config_path, profile=profile)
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
            "calls": 0,
            "latency_ms": 0,
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "reasoning_tokens": 0, "total_tokens": 0},
        }
    else:
        messages: list[dict[str, str]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "task": "请审查该嘉立创EDA工程，先调用工具获取真实证据，再输出中文总结与优先修复建议",
                        "project_name": audit.project_name,
                        "score": audit.score,
                        "summary": audit.summary,
                        "has_baseline": baseline_project is not None,
                    },
                    ensure_ascii=False,
                ),
            },
        ]
        total_usage: dict[str, Any] = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "reasoning_tokens": 0,
            "total_tokens": 0,
        }
        total_cost = 0.0
        has_cost = False
        total_latency_ms = 0
        llm_calls = 0
        json_repairs = 0
        temp_adjusted = False
        seen_calls: set[str] = set()

        def _invoke(msgs: list[dict[str, str]]) -> dict[str, Any]:
            nonlocal total_latency_ms, llm_calls, total_cost, has_cost, temp_adjusted
            res = complete_messages(
                provider=provider,
                messages=msgs,
                model=model,
                base_url=base_url,
                api_key=api_key,
                timeout=timeout,
            )
            llm_calls += 1
            total_latency_ms += int(res.get("latency_ms") or 0)
            if res.get("temperature_adjusted"):
                temp_adjusted = True
            u = res.get("usage") or {}
            for k in ("prompt_tokens", "completion_tokens", "reasoning_tokens", "total_tokens"):
                total_usage[k] += int(u.get(k) or 0)
            if isinstance(u.get("cost"), (int, float)):
                total_cost += float(u["cost"])
                has_cost = True
            return res

        try:
            chosen_model = model or ""
            for step in range(1, max_steps + 1):
                llm_res = _invoke(messages)
                chosen_model = llm_res["model"]
                content = llm_res["content"]
                parsed, repaired = _extract_json_object_with_meta(content)
                if repaired:
                    json_repairs += 1

                if parsed and parsed.get("action") == "tool":
                    tool_name = str(parsed.get("tool", ""))
                    tool_args = parsed.get("args") if isinstance(parsed.get("args"), dict) else {}
                    thought = str(parsed.get("thought", ""))
                    call_sig = f"{tool_name}:{json.dumps(tool_args, sort_keys=True, ensure_ascii=False)}"
                    fn = tools.get(tool_name)
                    if fn is None:
                        obs: Any = {"error": f"未知工具: {tool_name}，可用工具: {sorted(_KNOWN_TOOLS)}"}
                    elif call_sig in seen_calls:
                        obs = {"notice": f"你刚刚已调用过 `{tool_name}` 且参数相同，请不要重复调用，直接检查其他目标或输出 action=final 报告。"}
                    else:
                        seen_calls.add(call_sig)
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
                    analysis = _strip_reasoning_tags(content)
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

            # If max_steps were all tool calls, run one final synthesis turn instead of dropping LLM output.
            if not analysis:
                messages.append(
                    {
                        "role": "user",
                        "content": '工具调用步数已达上限。请不要再调用工具，直接输出最终 JSON：`{"action":"final","thought":"汇总所有工具结果","analysis_markdown":"..."}`。',
                    }
                )
                synth_res = _invoke(messages)
                chosen_model = synth_res["model"]
                synth_parsed, synth_repaired = _extract_json_object_with_meta(synth_res["content"])
                if synth_repaired:
                    json_repairs += 1
                if synth_parsed and synth_parsed.get("action") == "final" and synth_parsed.get("analysis_markdown"):
                    analysis = str(synth_parsed["analysis_markdown"]).strip()
                else:
                    analysis = _strip_reasoning_tags(synth_res["content"])
                agent_trace.append(
                    {
                        "step": len(agent_trace) + 1,
                        "thought": "工具步数达上限，执行最终证据汇总",
                        "tool": "final",
                        "args": {},
                        "observation_summary": "完成最终汇总",
                    }
                )

            if not analysis:
                analysis = _offline_reasoning(audit, baseline_diff)

            if has_cost:
                total_usage["cost"] = round(total_cost, 6)

            llm_meta = {
                "provider": provider.lower().strip(),
                "model": chosen_model,
                "mode": "live_llm",
                "calls": llm_calls,
                "latency_ms": total_latency_ms,
                "usage": total_usage,
                "json_repairs": json_repairs,
                "temperature_adjusted": temp_adjusted,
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
                "calls": llm_calls,
                "latency_ms": total_latency_ms,
                "usage": total_usage,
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
