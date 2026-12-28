"""Command-line interface for jlc-guard."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .agent import run_agent_review
from .baseline import BaselineError, apply_baseline, apply_baseline_path, load_baseline, save_baseline
from .config import PROFILES, ConfigError
from .diff_engine import diff_projects, render_diff_markdown
from .eda_bridge import doctor, list_sessions, search_api_docs, validate_format, verify_patch_apis
from .fix_planner import (
    apply_fix_plan,
    generate_fix_plan,
    render_apply_report_markdown,
    render_audit_settings_markdown,
    render_fix_plan_markdown,
)
from .llm_providers import list_providers
from .mcp_server import serve_stdio
from .parser import ProjectParseError, load_project
from .pr_comment import render_pr_comment
from .precommit import install_hook, run_pre_commit
from .report_html import render_audit_html, render_diff_html
from .rules import RULE_CATALOG, run_audit
from .sarif import render_sarif
from .snapshots import SnapshotError, create_snapshot, list_snapshots, rollback_snapshot
from .web_viewer import render_workbench_html, serve_workbench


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
        *render_audit_settings_markdown(m).splitlines(),
        f"- 工程指标：器件 {m['active_component_count']}（BOM {m.get('bom_component_count', m['active_component_count'])}），网络 {m['net_count']}，走线 {m['track_count']}，过孔 {m['via_count']}，焊盘 {m.get('pad_count', 0)}，LCSC 覆盖率 {m['lcsc_coverage_pct']}%",
        "",
    ]
    if m.get("baseline_path"):
        lines.insert(
            5,
            f"- Baseline：`{m['baseline_path']}`；已抑制 **{m.get('baseline_suppressed_count', 0)}**，已解决 **{m.get('baseline_resolved_count', 0)}**",
        )
    if not result["findings"]:
        lines.append("没有待处理的 ERC/DFM/BOM/SI-PI 问题。")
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
    p_eda = sub.add_parser("eda", help="调用嘉立创EDA专业版内置 CLI (lceda-pro / easyeda-pro) 桥接能力")
    eda_sub = p_eda.add_subparsers(dest="eda_command", required=True)
    eda_sub.add_parser("sessions", help="列出当前打开的嘉立创EDA专业版窗口会话")
    p_api = eda_sub.add_parser("api-search", help="通过 doc api --search 查询扩展 API")
    p_api.add_argument("keyword", help="API 搜索关键字，如 pcb_PrimitiveLine")
    eda_sub.add_parser("verify-apis", help="核验全部修复补丁使用的扩展 API 签名")
    p_val = eda_sub.add_parser("validate", help="调用官方 lceda-pro format validate 校验 .esch2/.epcb2 源文件")
    p_val.add_argument("file", help="V3 源文件路径（如 pcb/PCB1.epcb2）")
    p_val.add_argument("--lenient", action="store_true", help="将旧版缺失必填字段降级为警告")

    # audit
    p_audit = sub.add_parser("audit", help="离线审查 .eprj3 目录或 .epro/.epro2 归档包")
    p_audit.add_argument("project", help="工程路径 (.eprj3 目录 / .eprj3 文件 / .epro/.epro2 压缩包)")
    p_audit.add_argument("--strict", action="store_true", help="严格模式：警告也返回非零退出码")
    p_audit.add_argument("--format", choices=["json", "md", "html", "sarif"], default="md", help="输出格式")
    p_audit.add_argument("--output", help="输出文件路径（不指定则打印到 stdout）")
    p_audit.add_argument("--baseline", help="仅报告新增问题：接受 JSON 基线或 EasyEDA 工程")
    p_audit.add_argument("--save-baseline", help="将当前活动问题保存为确定性的 JSON 基线")

    p_rules = sub.add_parser("rules", help="列出全部审查规则")
    p_rules.add_argument("--format", choices=["json", "md"], default="md", help="输出格式")
    p_rules.add_argument("--output", help="输出文件路径")

    # diff
    p_diff = sub.add_parser("diff", help="语义级对比两个工程版本")
    p_diff.add_argument("old", help="基线工程路径")
    p_diff.add_argument("new", help="目标工程路径")
    p_diff.add_argument("--format", choices=["json", "md", "html"], default="md", help="输出格式")
    p_diff.add_argument("--output", help="输出文件路径")

    # fix-plan
    p_fix = sub.add_parser("fix-plan", help="生成安全修复计划、目标验收表，并支持 CLI 在线执行闭环")
    p_fix.add_argument("project", help="工程路径")
    p_fix.add_argument("--apply", action="store_true", help="执行可自动修复补丁（默认 dry-run）")
    p_fix.add_argument("--engine", choices=["auto", "cli", "source"], default="auto", help="执行引擎：auto（优先 CLI 会话，未登录自动回退 V3 追加补丁+官方校验）| cli | source")
    p_fix.add_argument("--session", default="", help="已有嘉立创EDA 会话 ID（不传且开启 --auto-open 则自动无头打开）")
    p_fix.add_argument("--auto-open", action="store_true", help="自动打开 `.eprj3` 会话执行修复、保存落盘并关闭会话")
    p_fix.add_argument("--no-headless", action="store_true", help="配合 --auto-open 显示可见编辑器窗口（默认无头）")
    p_fix.add_argument("--no-snapshot", action="store_true", help="跳过执行前自动快照备份（不推荐）")
    p_fix.add_argument("--no-recheck", action="store_true", help="跳过落盘后重审对比")
    p_fix.add_argument("--strict", action="store_true", help="重审时使用严格模式")
    p_fix.add_argument("--format", choices=["json", "md"], default="md", help="输出格式")
    p_fix.add_argument("--output", help="输出文件路径")

    # rollback / snapshot
    p_rb = sub.add_parser("rollback", help="管理或一键回滚 `.eprj3` 执行前快照")
    p_rb.add_argument("project", help="`.eprj3` 工程目录路径")
    p_rb.add_argument("--snapshot", default="", help="指定快照 ID（默认恢复最新快照）")
    p_rb.add_argument("--list", action="store_true", help="仅列出全部可用快照")
    p_rb.add_argument("--create", action="store_true", help="手动创建一个当前状态快照")

    # agent
    p_agent = sub.add_parser("agent", help="运行多步 Tool-Calling AI Agent 完整质检与修复建议闭环")
    p_agent.add_argument("project", help="工程路径")
    p_agent.add_argument("--baseline", help="可选：基线工程路径，Agent 会自动执行语义 Diff")
    p_agent.add_argument(
        "--provider",
        choices=[
            "mock",
            "deepseek",
            "qwen",
            "glm",
            "kimi",
            "minimax",
            "ling",
            "openai",
            "openai_compat",
            "claude",
            "gemini",
            "ollama",
        ],
        default="mock",
        help="大模型提供商（默认 mock 离线确定性推理）",
    )
    p_agent.add_argument("--model", help="可选：覆盖默认模型名")
    p_agent.add_argument("--base-url", help="可选：覆盖 OpenAI 兼容网关地址（如 https://host/v1）")
    p_agent.add_argument("--strict", action="store_true", help="严格模式")
    p_agent.add_argument("--format", choices=["json", "md", "html"], default="md", help="输出格式")
    p_agent.add_argument("--output", help="输出文件路径")

    p_pr = sub.add_parser("pr-comment", help="生成 GitHub PR sticky review comment")
    p_pr.add_argument("project", help="目标工程路径")
    p_pr.add_argument("--baseline", help="旧版本工程或 JSON 基线")
    p_pr.add_argument("--config", help="指定 TOML 配置文件")
    p_pr.add_argument("--profile", choices=tuple(PROFILES), help="覆盖工艺档位")
    p_pr.add_argument("--strict", action="store_true", help="严格模式")
    p_pr.add_argument("--title", default="jlc-guard 硬件 PR 审查报告", help="PR 评论标题")
    p_pr.add_argument("--format", choices=["md", "json"], default="md", help="输出格式")
    p_pr.add_argument("--output", help="输出文件路径")
    p_pr.add_argument("--fail-on-findings", action="store_true", help="有新增问题时返回 2")

    p_pre = sub.add_parser("pre-commit", help="审查 Git staged 文件所属的 EasyEDA 工程")
    p_pre.add_argument("files", nargs="*", help="改动的 EasyEDA 文件")
    p_pre.add_argument("--staged", action="store_true", help="无文件传入时查询 git diff --cached")
    p_pre.add_argument("--strict", action="store_true", help="严格模式")
    p_pre.add_argument("--profile", choices=tuple(PROFILES), help="工艺档位")
    p_pre.add_argument("--config", help="TOML 配置路径")
    p_pre.add_argument("--baseline", help="指定基线 JSON/工程")
    p_pre.add_argument("--no-baseline", action="store_true", help="禁用工程目录中的自动基线")

    p_hook = sub.add_parser("install-hook", help="安装无需 pre-commit pip 包的 Git hook")
    p_hook.add_argument("--repo", default=".", help="Git repository directory")
    p_hook.add_argument("--strict", action="store_true", help="严格模式")
    p_hook.add_argument("--profile", choices=tuple(PROFILES), help="工艺档位")
    p_hook.add_argument("--config", help="TOML 配置路径")

    for command in (p_audit, p_fix, p_agent):
        command.add_argument("--config", help="指定 TOML 配置文件（默认查找工程目录下的 jlc-guard.toml）")
        command.add_argument("--profile", choices=tuple(PROFILES), help="覆盖配置中的工艺档位")

    # serve & viewer (v0.7 visual PCB workbench)
    p_serve = sub.add_parser("serve", help="启动本地拖拽式可视化 PCB 审查与 V1→V2 叠加对比工作台")
    p_serve.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    p_serve.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765）")
    p_serve.add_argument("--open", dest="open_browser", action="store_true", help="启动后自动打开默认浏览器")

    p_viewer = sub.add_parser("viewer", help="导出纯前端离线拖拽式 PCB 预览 HTML 页面")
    p_viewer.add_argument("--output", help="输出 HTML 文件路径（不指定则打印到 stdout）")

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
            elif args.eda_command == "verify-apis":
                res = verify_patch_apis()
            elif args.eda_command == "validate":
                res = validate_format(args.file, lenient=args.lenient)
            else:
                res = search_api_docs(args.keyword)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res.get("ok") else 1

        if args.command == "rules":
            catalog = list(RULE_CATALOG.values())
            if args.format == "json":
                text = json.dumps(catalog, ensure_ascii=False, indent=2)
            else:
                lines = [f"# 审查规则（{len(catalog)} 条）", "", "| 规则 | 类别 | 级别 | 标题 |", "| --- | --- | --- | --- |"]
                lines.extend(f"| `{rule['rule_id']}` | {rule['category']} | {rule['severity']} | {rule['title']} |"
                             for rule in catalog)
                text = "\n".join(lines) + "\n"
            _write_output(text, args.output)
            return 0

        if args.command == "audit":
            project = load_project(args.project)
            raw_audit = run_audit(project, strict=args.strict, config_path=args.config, profile=args.profile)
            if args.save_baseline:
                save_baseline(raw_audit, args.save_baseline)
            audit = (
                apply_baseline_path(
                    raw_audit,
                    args.baseline,
                    strict=args.strict,
                    config_path=args.config,
                    profile=args.profile,
                )
                if args.baseline
                else raw_audit
            )
            if args.format == "json":
                _write_output(json.dumps(audit.to_dict(), ensure_ascii=False, indent=2), args.output)
            elif args.format == "html":
                plan = generate_fix_plan(audit)
                base_proj = None
                sem_diff = None
                if args.baseline and not str(args.baseline).lower().endswith(".json"):
                    base_proj = load_project(args.baseline)
                    sem_diff = diff_projects(base_proj, project)
                _write_output(
                    render_audit_html(
                        audit,
                        fix_plan=plan,
                        project=project,
                        baseline_project=base_proj,
                        diff=sem_diff,
                    ),
                    args.output,
                )
            elif args.format == "sarif":
                _write_output(render_sarif(audit, project=project), args.output)
            else:
                _write_output(_format_audit_markdown(audit.to_dict()), args.output)
            return 0 if audit.passed else 2

        if args.command == "pr-comment":
            project = load_project(args.project)
            raw_audit = run_audit(project, strict=args.strict, config_path=args.config, profile=args.profile)
            baseline_result = None
            semantic = None
            if args.baseline:
                baseline_findings, baseline_meta = load_baseline(
                    args.baseline,
                    strict=args.strict,
                    config_path=args.config,
                    profile=args.profile,
                )
                audit = apply_baseline(raw_audit, baseline_findings, baseline_path=args.baseline)
                baseline_result = baseline_meta.get("audit_result")
                if baseline_result is not None:
                    semantic = diff_projects(load_project(args.baseline), project)
            else:
                audit = raw_audit
            text = render_pr_comment(
                audit,
                raw_result=raw_audit,
                baseline_result=baseline_result,
                diff=semantic,
                output_format=args.format,
                title=args.title,
            )
            _write_output(text, args.output)
            return 2 if args.fail_on_findings and not audit.passed else 0

        if args.command == "pre-commit":
            code, _ = run_pre_commit(
                args.files,
                staged=args.staged,
                strict=args.strict,
                profile=args.profile,
                config_path=args.config,
                baseline_path=args.baseline,
                no_baseline=args.no_baseline,
            )
            return code

        if args.command == "install-hook":
            destination = install_hook(
                args.repo,
                strict=args.strict,
                profile=args.profile,
                config_path=args.config,
            )
            print(f"已安装 Git hook: {destination}")
            return 0

        if args.command == "diff":
            old_p = load_project(args.old)
            new_p = load_project(args.new)
            diff = diff_projects(old_p, new_p)
            if args.format == "json":
                _write_output(json.dumps(diff, ensure_ascii=False, indent=2), args.output)
            elif args.format == "html":
                _write_output(render_diff_html(old_p, new_p, diff), args.output)
            else:
                _write_output(render_diff_markdown(diff), args.output)
            return 0

        if args.command == "fix-plan":
            project = load_project(args.project)
            audit = run_audit(project, strict=args.strict, config_path=args.config, profile=args.profile)
            plan = generate_fix_plan(audit)
            if args.apply:
                if args.engine == "cli" and not args.session and not args.auto_open:
                    print(
                        "[jlc-guard 错误] --engine cli 使用 --apply 时请指定 --session <id> 或添加 --auto-open。",
                        file=sys.stderr,
                    )
                    return 1
                exec_res = apply_fix_plan(
                    plan,
                    session_id=args.session,
                    dry_run=False,
                    project_path=project.source_path,
                    config_path=args.config,
                    profile=args.profile,
                    auto_open=args.auto_open,
                    headless=not args.no_headless,
                    snapshot=not args.no_snapshot,
                    recheck=not args.no_recheck,
                    strict=args.strict,
                    engine=args.engine,
                )
                if args.format == "json":
                    _write_output(json.dumps({"plan": plan, "execution": exec_res}, ensure_ascii=False, indent=2), args.output)
                else:
                    _write_output(render_apply_report_markdown(plan, exec_res), args.output)
                return 0 if exec_res.get("ok") else 2
            if args.format == "json":
                _write_output(json.dumps(plan, ensure_ascii=False, indent=2), args.output)
            else:
                _write_output(render_fix_plan_markdown(plan), args.output)
            return 0

        if args.command == "rollback":
            if args.create:
                meta = create_snapshot(args.project, note="manual snapshot")
                print(json.dumps(meta, ensure_ascii=False, indent=2))
                return 0
            if args.list:
                print(json.dumps(list_snapshots(args.project), ensure_ascii=False, indent=2))
                return 0
            res = rollback_snapshot(args.project, snapshot_id=args.snapshot or None)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0

        if args.command == "agent":
            review = run_agent_review(
                project_path=args.project,
                provider=args.provider,
                model=args.model,
                strict=args.strict,
                baseline_path=args.baseline,
                base_url=args.base_url,
                config_path=args.config,
                profile=args.profile,
            )
            audit_obj = review.pop("audit_result")
            if args.format == "json":
                _write_output(json.dumps(review, ensure_ascii=False, indent=2), args.output)
            elif args.format == "html":
                proj_obj = load_project(args.project)
                base_obj = load_project(args.baseline) if args.baseline else None
                sem_diff = diff_projects(base_obj, proj_obj) if base_obj is not None else None
                _write_output(
                    render_audit_html(
                        audit_obj,
                        fix_plan=review["fix_plan"],
                        analysis_md=review["analysis_markdown"],
                        agent_trace=review["agent_trace"],
                        project=proj_obj,
                        baseline_project=base_obj,
                        diff=sem_diff,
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

        if args.command == "serve":
            return serve_workbench(host=args.host, port=args.port, open_browser=args.open_browser)

        if args.command == "viewer":
            _write_output(render_workbench_html(server_mode=False), args.output)
            return 0

        if args.command == "mcp":
            return serve_stdio()

    except (ProjectParseError, SnapshotError, ConfigError, BaselineError) as exc:
        print(f"[jlc-guard 错误] {exc}", file=sys.stderr)
        return 1

    return 0
