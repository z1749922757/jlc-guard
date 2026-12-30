"""Minimal standards-compliant MCP Server (JSON-RPC 2.0 over stdio) for jlc-guard."""

from __future__ import annotations

import json
import sys
from typing import Any

from . import __version__
from .agent import run_agent_review
from .config import PROFILES
from .diff_engine import diff_projects, render_diff_markdown
from .eda_bridge import doctor, list_sessions, search_api_docs, validate_format, verify_patch_apis
from .fix_planner import apply_fix_plan, generate_fix_plan, render_fix_plan_markdown
from .llm_providers import list_providers
from .parser import ProjectParseError, load_project
from .sarif import render_sarif
from .rules import run_audit
from .snapshots import SnapshotError, list_snapshots, rollback_snapshot

_AUDIT_OPTIONS = {
    "config_path": {"type": "string", "description": "可选：指定 TOML 配置文件路径"},
    "profile": {"type": "string", "enum": list(PROFILES), "description": "可选：覆盖工艺档位"},
    "strict": {"type": "boolean", "description": "严格模式：警告也视为不通过", "default": False},
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "jlc_doctor",
        "description": "检测本地环境、嘉立创EDA专业版 CLI 可用性以及 jlc-guard 支持的能力与大模型配置。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "jlc_eda_sessions",
        "description": "通过 lceda-pro / easyeda-pro CLI 列出当前打开的嘉立创EDA专业版编辑器窗口会话。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "jlc_eda_api_search",
        "description": "通过 doc api --search 查询嘉立创EDA专业版真实扩展 API 签名。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "keyword": {"type": "string", "description": "API 关键字，例如 pcb_PrimitiveLine"},
            },
            "required": ["keyword"],
        },
    },
    {
        "name": "jlc_eda_verify_apis",
        "description": "通过本机嘉立创EDA CLI 核验全部补丁使用的扩展 API 签名是否有效。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "jlc_eda_validate_format",
        "description": "调用官方 lceda-pro format validate 校验 .esch2/.epcb2 V3 源文件结构与 Schema。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "V3 源文件路径"},
                "lenient": {"type": "boolean", "default": False},
            },
            "required": ["file_path"],
        },
    },
    {
        "name": "jlc_audit",
        "description": "离线审查嘉立创EDA专业版 .eprj3 目录或 .epro/.epro2 工程包，输出 ERC/DFM/BOM/SI-PI 问题与健康分。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string", "description": "工程目录 (.eprj3) 或归档包 (.epro/.epro2) 路径"},
                **_AUDIT_OPTIONS,
                "baseline_path": {"type": "string", "description": "可选：JSON 基线或 EasyEDA 基线工程"},
                "format": {"type": "string", "enum": ["json", "md", "sarif"], "default": "json"},
            },
            "required": ["project_path"],
        },
    },
    {
        "name": "jlc_diff",
        "description": "对比两个版本的嘉立创EDA专业版工程，输出语义级器件/网络/走线/过孔/PCB 指标差异报告。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "old_path": {"type": "string", "description": "基线工程路径"},
                "new_path": {"type": "string", "description": "目标工程路径"},
            },
            "required": ["old_path", "new_path"],
        },
    },
    {
        "name": "jlc_fix_plan",
        "description": "为审查结果生成包含目标验收表、影响范围、回滚说明与 lceda-pro invoke JS 补丁的安全修复计划。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string", "description": "工程路径"},
                **_AUDIT_OPTIONS,
            },
            "required": ["project_path"],
        },
    },
    {
        "name": "jlc_apply_fix_plan",
        "description": "执行在线修复闭环（默认 dry_run=true 安全预览；设 dry_run=false 时自动快照、执行补丁、保存落盘并重审对比）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string", "description": ".eprj3 工程目录路径"},
                **_AUDIT_OPTIONS,
                "dry_run": {"type": "boolean", "description": "默认 true（安全预览）", "default": True},
                "session_id": {"type": "string", "description": "可选：已有会话 ID", "default": ""},
                "auto_open": {"type": "boolean", "description": "无 session_id 时自动无头打开会话", "default": True},
                "engine": {"type": "string", "description": "执行引擎：auto | cli | source", "default": "auto"},
            },
            "required": ["project_path"],
        },
    },
    {
        "name": "jlc_rollback",
        "description": "列出或一键回滚 `.eprj3` 工程执行前快照。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string", "description": ".eprj3 工程目录路径"},
                "snapshot_id": {"type": "string", "description": "可选：指定快照 ID（留空恢复最新快照）"},
                "list_only": {"type": "boolean", "description": "仅列出快照不回滚", "default": False},
            },
            "required": ["project_path"],
        },
    },
    {
        "name": "jlc_agent_review",
        "description": "运行多步 Tool-Calling AI Agent 质检闭环（支持 deepseek/qwen/openai/claude/gemini/ollama/mock）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string", "description": "工程路径"},
                "baseline_path": {"type": "string", "description": "可选：基线工程路径"},
                **_AUDIT_OPTIONS,
                "provider": {"type": "string", "description": "大模型提供商", "default": "mock"},
                "model": {"type": "string", "description": "可选模型名"},
            },
            "required": ["project_path"],
        },
    },
]


def _handle_tool_call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    try:
        audit_options = {key: args[key] for key in _AUDIT_OPTIONS if key in args}
        if name == "jlc_doctor":
            payload = {"doctor": doctor(), "llm_providers": list_providers()}
            return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}]}

        if name == "jlc_eda_sessions":
            return {"content": [{"type": "text", "text": json.dumps(list_sessions(), ensure_ascii=False, indent=2)}]}

        if name == "jlc_eda_api_search":
            res = search_api_docs(str(args["keyword"]))
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}]}

        if name == "jlc_eda_verify_apis":
            return {"content": [{"type": "text", "text": json.dumps(verify_patch_apis(), ensure_ascii=False, indent=2)}]}

        if name == "jlc_eda_validate_format":
            res = validate_format(args["file_path"], lenient=bool(args.get("lenient", False)))
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}]}

        if name == "jlc_audit":
            project = load_project(args["project_path"])
            if args.get("baseline_path"):
                audit_options["baseline_path"] = args["baseline_path"]
            result = run_audit(project, **audit_options)
            output_format = str(args.get("format", "json"))
            if output_format == "sarif":
                text = render_sarif(result, project=project)
            elif output_format == "md":
                from .cli import _format_audit_markdown

                text = _format_audit_markdown(result.to_dict())
            else:
                text = json.dumps(result.to_dict(), ensure_ascii=False, indent=2)
            return {"content": [{"type": "text", "text": text}]}

        if name == "jlc_diff":
            old_p = load_project(args["old_path"])
            new_p = load_project(args["new_path"])
            diff = diff_projects(old_p, new_p)
            return {"content": [{"type": "text", "text": render_diff_markdown(diff)}]}

        if name in {"jlc_fix_plan", "jlc_apply_fix_plan"}:
            project = load_project(args["project_path"])
            audit = run_audit(project, **audit_options)
            plan = generate_fix_plan(audit)
            if name == "jlc_fix_plan":
                return {"content": [{"type": "text", "text": render_fix_plan_markdown(plan)}]}
            res = apply_fix_plan(
                plan,
                session_id=str(args.get("session_id", "")),
                dry_run=bool(args.get("dry_run", True)),
                project_path=project.source_path,
                auto_open=bool(args.get("auto_open", True)),
                engine=str(args.get("engine", "auto")),
                **audit_options,
            )
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}]}

        if name == "jlc_rollback":
            if bool(args.get("list_only", False)):
                payload = list_snapshots(args["project_path"])
            else:
                payload = rollback_snapshot(args["project_path"], snapshot_id=args.get("snapshot_id") or None)
            return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}]}

        if name == "jlc_agent_review":
            review = run_agent_review(
                project_path=args["project_path"],
                provider=str(args.get("provider", "mock")),
                model=args.get("model"),
                baseline_path=args.get("baseline_path"),
                **audit_options,
            )
            review.pop("audit_result", None)
            return {"content": [{"type": "text", "text": json.dumps(review, ensure_ascii=False, indent=2)}]}

        return {"isError": True, "content": [{"type": "text", "text": f"未知工具: {name}"}]}
    except (ProjectParseError, SnapshotError, KeyError, ValueError, OSError) as exc:
        return {"isError": True, "content": [{"type": "text", "text": f"执行失败: {exc}"}]}


def handle_request(req: dict[str, Any]) -> dict[str, Any] | None:
    """Process a single JSON-RPC 2.0 MCP message."""
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "jlc-guard-mcp", "version": __version__},
            },
        }
    if method == "notifications/initialized":
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        result = _handle_tool_call(str(params.get("name", "")), params.get("arguments") or {})
        return {"jsonrpc": "2.0", "id": req_id, "result": result}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if req_id is None:
        return None
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio() -> int:
    """Run MCP server reading newline-delimited JSON-RPC messages from stdin."""
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
            sys.stdout.write(json.dumps(err) + "\n")
            sys.stdout.flush()
            continue
        resp = handle_request(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0
