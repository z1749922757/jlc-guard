"""Unified multi-model benchmark harness for jlc-guard (Milestone v0.3).

Evaluates multiple LLM vendors on identical JLCEDA hardware review & semantic-diff tasks,
measuring tool-calling compliance, evidence grounding, rule hallucination resistance,
JSON parsing robustness, latency, token usage (including reasoning tokens), and cost.

Security:
  - API keys are read exclusively from environment variables and NEVER persisted to disk.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from jlc_guard.agent import run_agent_review  # noqa: E402
from jlc_guard.diff_engine import diff_projects  # noqa: E402
from jlc_guard.parser import load_project  # noqa: E402
from jlc_guard.rules import run_audit  # noqa: E402

DEFAULT_TASKS: list[dict[str, Any]] = [
    {
        "id": "T1_esp32_defects",
        "title": "ESP32 缺陷工程全量审查（20条规则 / 含重复位号、未放置器件与DFM红线）",
        "project": "examples/case1_esp32_iot_defects",
        "baseline": None,
        "max_steps": 5,
    },
    {
        "id": "T2_buck_v1_v2_diff",
        "title": "DC-DC 电源板 V1→V2 语义级变更回归审查",
        "project": "examples/case2_power_buck_v2",
        "baseline": "examples/case2_power_buck_v1",
        "max_steps": 5,
    },
]

DEFAULT_SPECS: list[dict[str, str]] = [
    {"vendor": "DeepSeek", "provider": "deepseek", "model": "deepseek-v4.1-flash-1214"},
    {"vendor": "通义千问 Qwen", "provider": "qwen", "model": "qwen4-max"},
    {"vendor": "智谱 GLM", "provider": "glm", "model": "glm-5.4"},
    {"vendor": "月之暗面 Kimi", "provider": "kimi", "model": "kimi-k3.1-pro"},
    {"vendor": "MiniMax", "provider": "minimax", "model": "minimax-m4"},
    {"vendor": "蚂蚁百灵 Ling", "provider": "ling", "model": "ling-3.2-air"},
    {"vendor": "离线确定性基线 (Mock)", "provider": "mock", "model": "deterministic-offline-v1"},
]

_RULE_RE = re.compile(r"\bJLC-[A-Z]+-\d{3}\b")
_LCSC_RE = re.compile(r"\bC\d{5,}\b")


def _collect_task_ground_truth(task: dict[str, Any]) -> dict[str, Any]:
    proj_path = ROOT / task["project"]
    project = load_project(proj_path)
    audit = run_audit(project)
    valid_rules = {f.rule_id for f in audit.findings}
    valid_targets = {f.target for f in audit.findings}
    for f in audit.findings:
        if f.target.startswith("NET:"):
            valid_targets.add(f.target[4:])
    valid_designators = {c.designator for c in project.components if c.designator}
    valid_nets = set(project.nets.keys())
    valid_lcsc = {c.lcsc_part for c in project.components if c.lcsc_part}
    diff_targets: set[str] = set()

    if task.get("baseline"):
        base_proj = load_project(ROOT / task["baseline"])
        valid_designators |= {c.designator for c in base_proj.components if c.designator}
        valid_nets |= set(base_proj.nets.keys())
        valid_lcsc |= {c.lcsc_part for c in base_proj.components if c.lcsc_part}
        diff = diff_projects(base_proj, project)
        for item in diff.get("components", {}).get("added", []):
            diff_targets.add(str(item.get("designator") or ""))
        for item in diff.get("components", {}).get("removed", []):
            diff_targets.add(str(item.get("designator") or ""))
        for item in diff.get("components", {}).get("modified", []):
            diff_targets.add(str(item.get("designator") or ""))
        for n in diff.get("nets", {}).get("added", []):
            diff_targets.add(str(n))
        for item in diff.get("tracks", {}).get("modified", []):
            diff_targets.add(str(item.get("id") or ""))
        for item in diff.get("vias", {}).get("modified", []):
            diff_targets.add(str(item.get("id") or ""))
        diff_targets.discard("")

    return {
        "score": audit.score,
        "valid_rules": sorted(valid_rules),
        "valid_targets": sorted(valid_targets),
        "valid_designators": sorted(valid_designators),
        "valid_nets": sorted(valid_nets),
        "valid_lcsc": sorted(valid_lcsc),
        "diff_targets": sorted(diff_targets),
    }


def _score_review(review: dict[str, Any], task: dict[str, Any], truth: dict[str, Any]) -> dict[str, Any]:
    analysis = str(review.get("analysis_markdown") or "")
    trace = review.get("agent_trace") or []
    tools_called = [str(step.get("tool")) for step in trace if step.get("tool") and step.get("tool") != "final"]
    unique_tools = sorted(set(tools_called))

    mentioned_rules = sorted(set(_RULE_RE.findall(analysis)))
    valid_rules_set = set(truth["valid_rules"])
    cited_valid_rules = sorted(r for r in mentioned_rules if r in valid_rules_set)
    hallucinated_rules = sorted(r for r in mentioned_rules if r not in valid_rules_set)

    # Check real targets / designators / diff symbols cited in analysis
    all_real_refs = set(truth["valid_targets"]) | set(truth["diff_targets"]) | set(truth["valid_designators"])
    cited_targets = sorted(
        ref
        for ref in all_real_refs
        if len(ref) >= 2 and re.search(rf"(?<![A-Za-z0-9_]){re.escape(ref)}(?![A-Za-z0-9_])", analysis)
    )

    mentioned_lcsc = sorted(set(_LCSC_RE.findall(analysis)))
    known_lcsc = set(truth["valid_lcsc"])
    unverified_lcsc = sorted(code for code in mentioned_lcsc if code not in known_lcsc)

    used_audit = "audit_project" in unique_tools
    has_baseline = bool(task.get("baseline"))
    used_diff = "diff_with_baseline" in unique_tools
    deep_tools = {"inspect_component", "inspect_net", "lookup_eda_api", "build_fix_plan", "diff_with_baseline"}
    used_deep_tool = any(t in deep_tools for t in unique_tools)

    # Deterministic 0-100 grounding score
    score = 0
    if used_audit:
        score += 25
    if has_baseline:
        if used_diff:
            score += 25
        cited_diff = sorted(t for t in truth["diff_targets"] if t in cited_targets)
        if len(cited_diff) >= 2:
            score += 25
        if not hallucinated_rules and len(cited_targets) >= 2:
            score += 25
    else:
        if used_deep_tool:
            score += 25
        if len(cited_valid_rules) >= 2:
            score += 25
        if not hallucinated_rules and len(cited_targets) >= 2:
            score += 25

    llm = review.get("llm") or {}
    mode = str(llm.get("mode") or "")
    passed = (
        mode in {"live_llm", "deterministic_offline"}
        and bool(analysis.strip())
        and score >= 75
        and not hallucinated_rules
    )

    return {
        "passed": passed,
        "grounding_score": score,
        "mode": mode,
        "tools_called": tools_called,
        "unique_tools": unique_tools,
        "tool_call_count": len(tools_called),
        "used_audit_project": used_audit,
        "used_diff_with_baseline": used_diff if has_baseline else None,
        "cited_valid_rules": cited_valid_rules,
        "hallucinated_rules": hallucinated_rules,
        "cited_targets_count": len(cited_targets),
        "cited_targets_sample": cited_targets[:10],
        "unverified_lcsc_mentioned": unverified_lcsc,
        "analysis_chars": len(analysis),
        "calls": int(llm.get("calls") or 0),
        "latency_ms": int(llm.get("latency_ms") or 0),
        "usage": llm.get("usage") or {},
        "json_repairs": int(llm.get("json_repairs") or 0),
        "temperature_adjusted": bool(llm.get("temperature_adjusted")),
        "fallback_reason": llm.get("fallback_reason"),
    }


def _run_one(
    spec: dict[str, str],
    task: dict[str, Any],
    truth: dict[str, Any],
    base_url: str | None,
    api_key: str | None,
    timeout: int,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    provider = spec["provider"]
    model = spec["model"]
    use_base = None if provider == "mock" else base_url
    use_key = None if provider == "mock" else api_key
    try:
        review = run_agent_review(
            project_path=str(ROOT / task["project"]),
            provider=provider,
            model=model,
            baseline_path=str(ROOT / task["baseline"]) if task.get("baseline") else None,
            max_steps=int(task.get("max_steps") or 5),
            fallback_offline=False,
            base_url=use_base,
            api_key=use_key,
            timeout=timeout,
        )
        metrics = _score_review(review, task, truth)
        return {
            "vendor": spec["vendor"],
            "provider": provider,
            "model": model,
            "task_id": task["id"],
            "task_title": task["title"],
            "status": "ok",
            "wall_ms": int((time.perf_counter() - t0) * 1000),
            "metrics": metrics,
            "agent_trace": review.get("agent_trace", []),
            "analysis_excerpt": str(review.get("analysis_markdown") or "")[:600],
        }
    except Exception as exc:
        return {
            "vendor": spec["vendor"],
            "provider": provider,
            "model": model,
            "task_id": task["id"],
            "task_title": task["title"],
            "status": "error",
            "error": str(exc),
            "wall_ms": int((time.perf_counter() - t0) * 1000),
            "metrics": {
                "passed": False,
                "grounding_score": 0,
                "mode": "error",
                "tool_call_count": 0,
                "hallucinated_rules": [],
                "usage": {},
            },
            "agent_trace": [],
            "analysis_excerpt": "",
        }


def render_summary_markdown(report: dict[str, Any]) -> str:
    lines = [
        f"# 多模型统一任务实测摘要（{report['generated_at']}）",
        "",
        f"- 网关端点：`{report.get('base_url') or '各厂商官方默认端点'}`",
        f"- 评测任务数：**{len(report['tasks'])}** ｜ 参测模型数：**{len(report['models'])}**",
        "",
        "## 逐项实测结果矩阵",
        "| 厂商 | 模型 | 任务 | 结果 | 证据对齐分 | 工具调用轨迹 | 引用真实规则 / 幻觉规则 | 耗时 (s) | 总 Token (思考 Token) | 适配触发 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in report["results"]:
        m = r["metrics"]
        u = m.get("usage") or {}
        tok = int(u.get("total_tokens") or 0)
        rtok = int(u.get("reasoning_tokens") or 0)
        tok_str = f"{tok} ({rtok})" if tok else "-"
        sec = f"{r['wall_ms'] / 1000:.1f}"
        tools_str = " → ".join(m.get("tools_called", [])) or "-"
        rules_str = f"{len(m.get('cited_valid_rules', []))} / {len(m.get('hallucinated_rules', []))}"
        adapt_flags = []
        if m.get("temperature_adjusted"):
            adapt_flags.append("温度自适应")
        if m.get("json_repairs", 0) > 0:
            adapt_flags.append(f"JSON修复×{m['json_repairs']}")
        adapt_str = "、".join(adapt_flags) if adapt_flags else "-"
        badge = "✅ 通过" if m.get("passed") else ("❌ 异常" if r["status"] == "error" else "⚠️ 偏低")
        lines.append(
            f"| {r['vendor']} | `{r['model']}` | `{r['task_id']}` | {badge} | **{m.get('grounding_score', 0)}/100** | "
            f"`{tools_str}` | {rules_str} | {sec} | {tok_str} | {adapt_str} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass

    parser = argparse.ArgumentParser(description="在统一硬件审查任务上批量评测多家大模型兼容性")
    parser.add_argument("--base-url", default=os.environ.get("OPENAI_COMPAT_BASE_URL", ""), help="OpenAI 兼容网关地址")
    parser.add_argument(
        "--api-key-env",
        default="OPENAI_COMPAT_API_KEY",
        help="保存网关 API Key 的环境变量名（不落盘、不打印）",
    )
    parser.add_argument(
        "--models",
        default="",
        help="可选：自定义模型列表，格式 vendor:provider:model 逗号分隔；留空使用内置 6 厂商 + mock 清单",
    )
    parser.add_argument("--workers", type=int, default=4, help="并发线程数（默认 4）")
    parser.add_argument("--timeout", type=int, default=120, help="单次请求超时秒数（默认 120）")
    parser.add_argument(
        "--output-json",
        default="docs/eval_logs/v0.3_multi_model_eval.json",
        help="结构化评测日志输出路径",
    )
    parser.add_argument("--output-md", default="", help="可选：同时导出 Markdown 汇总表路径")
    args = parser.parse_args(argv)

    api_key = os.environ.get(args.api_key_env, "").strip() or None
    base_url = args.base_url.strip() or None

    specs = list(DEFAULT_SPECS)
    if args.models.strip():
        specs = []
        for item in args.models.split(","):
            parts = [p.strip() for p in item.split(":")]
            if len(parts) == 3:
                specs.append({"vendor": parts[0], "provider": parts[1], "model": parts[2]})
            elif len(parts) == 2:
                specs.append({"vendor": parts[0], "provider": parts[0], "model": parts[1]})

    truths = {t["id"]: _collect_task_ground_truth(t) for t in DEFAULT_TASKS}
    jobs = [(spec, task) for spec in specs for task in DEFAULT_TASKS]

    print(f"[eval_models] Starting {len(jobs)} evaluations across {len(specs)} models (workers={args.workers})...", flush=True)
    ordered_results: list[dict[str, Any] | None] = [None] * len(jobs)

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        fut_map = {
            pool.submit(_run_one, spec, task, truths[task["id"]], base_url, api_key, args.timeout): idx
            for idx, (spec, task) in enumerate(jobs)
        }
        for fut in as_completed(fut_map):
            idx = fut_map[fut]
            res = fut.result()
            ordered_results[idx] = res
            m = res["metrics"]
            print(
                f"  -> {res['vendor']} ({res['model']}) [{res['task_id']}]: "
                f"status={res['status']} passed={m.get('passed')} score={m.get('grounding_score')} "
                f"tools={m.get('tools_called')} wall={res['wall_ms']}ms"
                + (f" err={res.get('error')}" if res.get("error") else ""),
                flush=True,
            )

    results = [r for r in ordered_results if r is not None]
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "base_url": base_url,
        "tasks": DEFAULT_TASKS,
        "models": specs,
        "ground_truth": truths,
        "results": results,
    }

    out_json = ROOT / args.output_json
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[eval_models] Saved structured log -> {out_json}")

    md = render_summary_markdown(report)
    if args.output_md:
        out_md = ROOT / args.output_md
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text(md, encoding="utf-8")
        print(f"[eval_models] Saved markdown summary -> {out_md}")
    else:
        print("\n" + md)

    live_passed_vendors = {
        r["vendor"]
        for r in results
        if r["provider"] != "mock" and r["metrics"].get("passed")
    }
    print(f"[eval_models] Live passed distinct vendors: {len(live_passed_vendors)} -> {sorted(live_passed_vendors)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
