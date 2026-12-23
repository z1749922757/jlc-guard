"""Bridge wrapper for EasyEDA Pro / JLCEDA Pro built-in CLI (`easyeda-pro`)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

DEFAULT_CANDIDATES = [
    r"C:\Program Files\easyeda-pro\easyeda-pro.exe",
    r"C:\Program Files (x86)\easyeda-pro\easyeda-pro.exe",
    r"C:\Program Files\lceda-pro\lceda-pro.exe",
    r"/Applications/EasyEDA Pro.app/Contents/MacOS/easyeda-pro",
    r"/usr/bin/easyeda-pro",
]


def find_easyeda_cli() -> str | None:
    """Locate the EasyEDA Pro CLI binary via env var, PATH, or standard install paths."""
    env_path = os.environ.get("EASYEDA_PRO_CLI")
    if env_path and Path(env_path).exists():
        return env_path

    for binary in ("easyeda-pro", "lceda-pro"):
        found = shutil.which(binary)
        if found:
            return found

    for candidate in DEFAULT_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    return None


def _run_cli(args: list[str], timeout: int = 15) -> dict[str, Any]:
    cli = find_easyeda_cli()
    if not cli:
        return {
            "ok": False,
            "installed": False,
            "error": "未检测到嘉立创EDA专业版 CLI (easyeda-pro)。离线解析/审查/Diff/MCP 仍可完整使用；如需在线执行 invoke，请安装嘉立创EDA专业版 V4.1.70+ 或设置 EASYEDA_PRO_CLI 环境变量。",
        }

    try:
        proc = subprocess.run(
            [cli, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "installed": True, "cli": cli, "error": str(exc)}

    stdout = proc.stdout.strip()
    parsed: Any = stdout
    if stdout.startswith(("{", "[")):
        try:
            parsed = json.loads(stdout)
        except json.JSONDecodeError:
            pass

    return {
        "ok": proc.returncode == 0,
        "installed": True,
        "cli": cli,
        "returncode": proc.returncode,
        "data": parsed,
        "stderr": proc.stderr.strip(),
    }


def doctor() -> dict[str, Any]:
    """Check both EasyEDA Pro CLI availability and offline capabilities."""
    cli = find_easyeda_cli()
    if not cli:
        return {
            "ok": True,
            "mode": "offline",
            "easyeda_cli_installed": False,
            "easyeda_cli_path": None,
            "capabilities": {
                "offline_eprj3_epro_audit": True,
                "semantic_diff": True,
                "fix_plan_generation": True,
                "multi_llm_agent": True,
                "mcp_server_stdio": True,
                "live_cli_invoke": False,
            },
            "hint": "安装嘉立创EDA专业版 V4.1.70+ 或设置 EASYEDA_PRO_CLI 后即可启用在线 invoke 闭环。",
        }

    probe = _run_cli(["doctor"])
    return {
        "ok": probe.get("ok", False),
        "mode": "hybrid",
        "easyeda_cli_installed": True,
        "easyeda_cli_path": cli,
        "capabilities": {
            "offline_eprj3_epro_audit": True,
            "semantic_diff": True,
            "fix_plan_generation": True,
            "multi_llm_agent": True,
            "mcp_server_stdio": True,
            "live_cli_invoke": True,
        },
        "cli_doctor": probe,
    }


def list_sessions() -> dict[str, Any]:
    return _run_cli(["session", "list"])


def search_api_docs(keyword: str) -> dict[str, Any]:
    return _run_cli(["doc", "api", "--search", keyword])


def invoke_js(session_id: str, js_code: str) -> dict[str, Any]:
    return _run_cli(["invoke", session_id, js_code], timeout=30)
