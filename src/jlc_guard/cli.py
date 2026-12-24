"""Command-line interface for jlc-guard."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .agent import run_agent_review
from .diff_engine import diff_projects, render_diff_markdown
from .eda_bridge import doctor, list_sessions, search_api_docs
from .fix_planner import apply_fix_plan, generate_fix_plan, render_fix_plan_markdown
from .llm_providers import list_providers
from .mcp_server import serve_stdio
from .parser import ProjectParseError, load_project
from .report_html import render_audit_html
from .rules import run_audit


def _write_output(text: str, output: str | None) -> None:
    if output:
        path = Path(output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"已写入报告: {path}")
    else:
        print(text)


def _format_audit_markdown(result: dict) -> str:
    s = result["summary"]
    m = result["metrics"]
    lines = [
        f"# 工程审查报告：{result['project_name']}",
        "",
        f"- 工程路径：`{result['source_path']}`（`.{result['source_format']}` / `{m.get('format_dialect', 'v3_log')}`）",
        f"- 健康分：**{result['score']} / 100**（{'通过' if result['passed'] else '未通过'}）",
        f"- 问题统计：严重 **{s['critical']}** / 警告 **{s['warning']}** / 提示 **{s['info']}**",
        f"- 工程指标：器件 {m['active_component_count']}（BOM {m.get('bom_component_count', m['active_component_count'])}），网络 {m['net_count']}，走线 {m['track_count']}，过孔 {m['via_count']}，焊盘 {m.get('pad_count', 0)}，LCSC 覆盖率 {m['lcsc_coverage_pct']}%",
        "",
    ]
    if not result["findings"]:
        lines.append("未检测到任何 ERC/DFM/BOM/SI-PI 问题。")
        return "\n".join(lines) + "\n"

    lines.extend(["| 级别 | 规则 | 类别 | 目标 | 问题 | 建议 |", "| --- | --- | --- | --- | --- | --- |"])
    for f in result["findings"]:
        lines.append(
            f"| {f['severity']} | `{f['rule_id']}` | {f['category']} | `{f['target']}` | {f['title']}：{f['message']} | {f['suggestion']} |"
        )
    return "\n".join(lines) + "\n"


def _format_trace_markdown(trace: list[dict]) -> str:
    if not trace:
        return ""
    lines = [
        "## Agent 推理轨迹（Tool-Calling Trace）",
        "| 步骤 | 工具 | 思考 | 观察摘要 |",
        "| --- | --- | --- | --- |",
    ]
    for item in trace:
        lines.append(
            f"| {item['step']} | `{item['tool']}` | {item.get('thought', '')} | `{item.get('observation_summary', '')}` |"
        )
    return "\n".join(lines) + "\n\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jlc-guard",
        description="面向嘉立创EDA专业版的 AI 硬件质检、语义 Diff、安全修复与 MCP 闭环 Agent",
    )
    parser.add_argument("--version", action="version", version=f"jlc-guard {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    # doctor
    sub.add_parser("doctor", help="检测嘉立创EDA CLI 环境与大模型配置状态")

    # eda bridge helpers
    p_eda = sub.add_parser("eda", help="调用嘉立创EDA专业版内置 CLI (easyeda-pro) 桥接能力")
    eda_sub = p_eda.add_subparsers(dest="eda_command", required=True)
    eda_sub.add_parser("sessions", help="列出当前打开的嘉立创EDA专业版窗口会话")
    p_api = eda_sub.add_parser("api-search", help="通过 easyeda-pro doc api --search 查询扩展 API")
    p_api.add_argument("keyword", help="API 搜索关键字，如 pcb_PrimitiveLine")

    # audit
    p_audit = sub.add_parser("audit", help="离线审查 .eprj3 目录或 .epro 归档包")
    p_audit.add_argument("project", help="工程路径 (.eprj3 目录 / .eprj3 文件 / .epro 压缩包)")
    p_audit.add_argument("--strict", action="store_true", help="严格模式：警告也返回非零退出码")
    p_audit.add_argument("--format", choices=["json", "md", "html"], default="md", help="输出格式")
    p_audit.add_argument("--output", help="输出文件路径（不指定则打印到 stdout）")

    # diff
    p_diff = sub.add_parser("diff", help="语义级对比两个工程版本")
    p_diff.add_argument("old", help="基线工程路径")
    p_diff.add_argument("new", help="目标工程路径")
    p_diff.add_argument("--format", choices=["json", "md"], default="md", help="输出格式")
    p_diff.add_argument("--output", help="输出文件路径")

    # fix-plan
    p_fix = sub.add_parser("fix-plan", help="生成安全修复计划、目标验收表与 JS 补丁")
    p_fix.add_argument("project", help="工程路径")
    p_fix.add_argument("--apply", action="store_true", help="实际通过 easyeda-pro invoke 执行可自动修复的补丁（默认 dry-run）")
    p_fix.add_argument("--session", default="", help="嘉立创EDA 窗口会话 ID（配合 --apply 使用）")
    p_fix.add_argument("--format", choices=["json", "md"], default="md", help="输出格式")
    p_fix.add_argument("--output", help="输出文件路径")

    # agent
    p_agent = sub.add_parser("agent", help="运行多步 Tool-Calling AI Agent 完整质检与修复建议闭环")
    p_agent.add_argument("project", help="工程路径")
    p_agent.add_argument("--baseline", help="可选：基线工程路径，Agent 会自动执行语义 Diff")
    p_agent.add_argument(
        "--provider",
        choices=["mock", "deepseek", "qwen", "openai", "claude", "gemini", "ollama"],
        default="mock",
        help="大模型提供商（默认 mock 离线确定性推理）",
    )
    p_agent.add_argument("--model", help="可选：覆盖默认模型名")
    p_agent.add_argument("--strict", action="store_true", help="严格模式")
    p_agent.add_argument("--format", choices=["json", "md", "html"], default="md", help="输出格式")
    p_agent.add_argument("--output", help="输出文件路径")

    # mcp
    sub.add_parser("mcp", help="以标准 MCP Server (stdio JSON-RPC 2.0) 模式启动")

    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "doctor":
            payload = {"version": __version__, "doctor": doctor(), "llm_providers": list_providers()}
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0

        if args.command == "eda":
            if args.eda_command == "sessions":
                res = list_sessions()
            else:
                res = search_api_docs(args.keyword)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res.get("ok") else 1

        if args.command == "audit":
            project = load_project(args.project)
            audit = run_audit(project, strict=args.strict)
            if args.format == "json":
                _write_output(json.dumps(audit.to_dict(), ensure_ascii=False, indent=2), args.output)
            elif args.format == "html":
                plan = generate_fix_plan(audit)
                _write_output(render_audit_html(audit, fix_plan=plan), args.output)
            else:
                _write_output(_format_audit_markdown(audit.to_dict()), args.output)
            return 0 if audit.passed else 2

        if args.command == "diff":
            old_p = load_project(args.old)
            new_p = load_project(args.new)
            diff = diff_projects(old_p, new_p)
            if args.format == "json":
                _write_output(json.dumps(diff, ensure_ascii=False, indent=2), args.output)
            else:
                _write_output(render_diff_markdown(diff), args.output)
            return 0

        if args.command == "fix-plan":
            project = load_project(args.project)
            audit = run_audit(project)
            plan = generate_fix_plan(audit)
            if args.apply:
                if not args.session:
                    print("[jlc-guard 错误] 使用 --apply 时必须通过 --session <id> 指定嘉立创EDA 会话 ID。", file=sys.stderr)
                    return 1
                exec_res = apply_fix_plan(plan, session_id=args.session, dry_run=False)
                output_payload = {"plan": plan, "execution": exec_res}
                _write_output(json.dumps(output_payload, ensure_ascii=False, indent=2), args.output)
                return 0 if exec_res["failed"] == 0 else 2
            if args.format == "json":
                _write_output(json.dumps(plan, ensure_ascii=False, indent=2), args.output)
            else:
                _write_output(render_fix_plan_markdown(plan), args.output)
            return 0

        if args.command == "agent":
            review = run_agent_review(
                project_path=args.project,
                provider=args.provider,
                model=args.model,
                strict=args.strict,
                baseline_path=args.baseline,
            )
            audit_obj = review.pop("audit_result")
            if args.format == "json":
                _write_output(json.dumps(review, ensure_ascii=False, indent=2), args.output)
            elif args.format == "html":
                _write_output(
                    render_audit_html(
                        audit_obj,
                        fix_plan=review["fix_plan"],
                        analysis_md=review["analysis_markdown"],
                        agent_trace=review["agent_trace"],
                    ),
                    args.output,
                )
            else:
                text = (
                    f"# jlc-guard AI Agent 报告：{review['audit']['project_name']}\n\n"
                    f"- 推理模式：`{review['llm']['mode']}`（provider: `{review['llm']['provider']}`, model: `{review['llm']['model']}`）\n"
                    f"- 工程健康分：**{review['audit']['score']} / 100**\n\n"
                    f"## Agent 分析结论\n\n{review['analysis_markdown']}\n\n"
                    + _format_trace_markdown(review["agent_trace"])
                    + render_fix_plan_markdown(review["fix_plan"])
                )
                _write_output(text, args.output)
            return 0 if audit_obj.passed else 2

        if args.command == "mcp":
            return serve_stdio()

    except ProjectParseError as exc:
        print(f"[jlc-guard 错误] {exc}", file=sys.stderr)
        return 1

    return 0
