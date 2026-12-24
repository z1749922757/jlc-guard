"""Bridge wrapper for EasyEDA Pro / JLCEDA Pro built-in CLI (`easyeda-pro` / `lceda-pro`).

Verified against JLCEDA Pro 4.1.140 (`lceda-pro --help` & `lceda-pro doc api`).
"""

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


def _find_via_windows_registry() -> str | None:
    if os.name != "nt":
        return None
    try:
        import winreg  # type: ignore[import-not-found]
    except ImportError:
        return None

    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hive, subkey in roots:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                count = winreg.QueryInfoKey(key)[0]
                for i in range(count):
                    try:
                        name = winreg.EnumKey(key, i)
                        with winreg.OpenKey(key, name) as item:
                            display_name = ""
                            install_loc = ""
                            try:
                                display_name = str(winreg.QueryValueEx(item, "DisplayName")[0])
                            except OSError:
                                pass
                            try:
                                install_loc = str(winreg.QueryValueEx(item, "InstallLocation")[0])
                            except OSError:
                                pass
                            if install_loc and any(k in display_name.lower() for k in ("lceda", "easyeda", "嘉立创eda")):
                                for exe in ("lceda-pro.exe", "easyeda-pro.exe"):
                                    cand = Path(install_loc) / exe
                                    if cand.exists():
                                        return str(cand)
                    except OSError:
                        continue
        except OSError:
            continue
    return None


def find_easyeda_cli() -> str | None:
    """Locate the EasyEDA Pro CLI binary via env var, PATH, Windows Registry, or standard install paths."""
    env_path = os.environ.get("EASYEDA_PRO_CLI")
    if env_path and Path(env_path).exists():
        return env_path

    for binary in ("easyeda-pro", "lceda-pro"):
        found = shutil.which(binary)
        if found:
            return found

    reg_found = _find_via_windows_registry()
    if reg_found:
        return reg_found

    for candidate in DEFAULT_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    return None


def _run_cli(args: list[str], timeout: int = 20, stdin_text: str | None = None) -> dict[str, Any]:
    cli = find_easyeda_cli()
    if not cli:
        return {
            "ok": False,
            "installed": False,
            "error": "未检测到嘉立创EDA专业版 CLI (easyeda-pro / lceda-pro)。离线解析/审查/Diff/MCP 仍可完整使用；如需在线执行 invoke，请安装嘉立创EDA专业版 V4.1.70+ 或设置 EASYEDA_PRO_CLI 环境变量。",
        }

    try:
        proc = subprocess.run(
            [cli, *args],
            input=stdin_text,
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

    envelope_ok = proc.returncode == 0
    if isinstance(parsed, dict) and "ok" in parsed:
        envelope_ok = envelope_ok and bool(parsed.get("ok"))

    return {
        "ok": envelope_ok,
        "installed": True,
        "cli": cli,
        "returncode": proc.returncode,
        "data": parsed,
        "stderr": proc.stderr.strip(),
    }


def _resolve_eprj3_file(project_path: str | Path) -> Path:
    p = Path(project_path).resolve()
    if p.is_file() and p.suffix.lower() in {".eprj3", ".eprj2", ".eprj", ".elib"}:
        return p
    if p.is_dir():
        cands = sorted(p.glob("*.eprj3"))
        if cands:
            return cands[0]
    raise FileNotFoundError(f"未在 {project_path} 找到 `.eprj3` 工程索引文件。")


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


def open_project(project_path: str | Path, headless: bool = True, mode: str = "half_offline") -> dict[str, Any]:
    """Open an `.eprj3` project in EasyEDA Pro CLI and return its session envelope."""
    try:
        eprj_file = _resolve_eprj3_file(project_path)
    except FileNotFoundError as exc:
        return {"ok": False, "error": str(exc)}

    # Use forward slashes per official cli-for-ai.md Rule #5
    fwd_path = eprj_file.as_posix()
    args = ["open", "--path", fwd_path, "--mode", mode]
    args.append("--headless" if headless else "--no-headless")
    return _run_cli(args, timeout=60)


def close_session(session_id: str, destroy: bool = True) -> dict[str, Any]:
    """Close a CLI session (pass destroy=True to avoid leaking windows)."""
    args = ["session", "close", "--session", str(session_id)]
    if destroy:
        args.append("--destroy")
    return _run_cli(args, timeout=20)


def search_api_docs(keyword: str) -> dict[str, Any]:
    return _run_cli(["doc", "api", "--search", keyword])


def get_api_doc(class_name: str, method_name: str | None = None) -> dict[str, Any]:
    args = ["doc", "api", "--class-name", class_name]
    if method_name:
        args.extend(["--method-name", method_name])
    return _run_cli(args)


def invoke_js(session_id: str, js_code: str, timeout: int = 60) -> dict[str, Any]:
    """Execute async JS snippet in an EasyEDA Pro session via stdin (`--code-file -`)."""
    return _run_cli(
        ["invoke", "--session", str(session_id), "--code-file", "-", "--timeout", str(timeout * 1000)],
        timeout=timeout + 10,
        stdin_text=js_code,
    )


def validate_format(file_path: str | Path, lenient: bool = False) -> dict[str, Any]:
    """Validate an `.esch2` / `.epcb2` / `.epan2` V3 source file via official `lceda-pro format validate`."""
    p = Path(file_path).resolve()
    if not p.exists():
        return {"ok": False, "error": f"文件不存在: {file_path}"}
    args = ["format", "validate", "--file", p.as_posix()]
    if lenient:
        args.append("--lenient")
    res = _run_cli(args, timeout=30)
    if res.get("ok") and isinstance(res.get("data"), dict):
        inner = res["data"].get("value")
        if isinstance(inner, dict) and "ok" in inner:
            res["ok"] = bool(inner["ok"])
    return res


def ensure_pcb_ready(session_id: str, pcb_index: int = 0) -> dict[str, Any]:
    """Open, activate, and wait until the target PCB document is ready for primitive edits."""
    js = (
        "const user = await eda.sys_Environment.getUserInfo?.();\n"
        "const readyOk = await eda.dmt_Project.waitForReady(undefined, 8000);\n"
        "const readyState = await eda.dmt_Project.getReadyState?.();\n"
        "const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();\n"
        "if (!pcbs || pcbs.length === 0) {\n"
        "  const notLoggedIn = !user || (!user.customerCode && (user.username === 'LCSC' || !user.username));\n"
        "  const hint = notLoggedIn ? '检测到嘉立创EDA 客户端尚未登录账号（readyState=' + readyState + '，无法加载工程树），请先在客户端登录或使用自动回退/source 模式。' : '工程树未返回任何 PCB 文档（readyState=' + readyState + '）。';\n"
        "  throw new Error(hint);\n"
        "}\n"
        f"const target = pcbs[{int(pcb_index)}] || pcbs[0];\n"
        "const tabId = await eda.dmt_EditorControl.openDocument(target.uuid);\n"
        "if (!tabId) throw new Error('openDocument returned undefined');\n"
        "await eda.dmt_EditorControl.activateDocument(tabId);\n"
        "const ready = await eda.dmt_EditorControl.waitForDocumentReady(tabId);\n"
        "if (!ready) throw new Error('waitForDocumentReady returned false');\n"
        "return { ok: true, pcbUuid: target.uuid, pcbName: target.name || '', tabId, readyOk, readyState };"
    )
    return invoke_js(session_id, js, timeout=30)


def save_pcb(session_id: str) -> dict[str, Any]:
    """Persist current in-memory PCB changes to disk (`.eprj3` two-way sync)."""
    js = (
        "const saved = await eda.pcb_Document.save();\n"
        "return { ok: Boolean(saved), saved: Boolean(saved) };"
    )
    return invoke_js(session_id, js, timeout=30)


def verify_patch_apis() -> dict[str, Any]:
    """Verify all extension API methods used by jlc-guard patches against installed CLI `doc api`."""
    targets = [
        ("PCB_PrimitiveLine", "get"),
        ("PCB_PrimitiveLine", "modify"),
        ("PCB_PrimitiveVia", "get"),
        ("PCB_PrimitiveVia", "modify"),
        ("PCB_Document", "save"),
        ("DMT_Pcb", "getAllPcbsInfo"),
        ("DMT_EditorControl", "openDocument"),
    ]
    results: list[dict[str, Any]] = []
    all_ok = True
    for cls, method in targets:
        res = get_api_doc(cls, method)
        val = (res.get("data") or {}).get("value") if isinstance(res.get("data"), dict) else None
        ok = bool(res.get("ok") and isinstance(val, dict))
        if not ok:
            all_ok = False
        results.append(
            {
                "class": cls,
                "method": method,
                "ok": ok,
                "title": val.get("title") if isinstance(val, dict) else "",
                "visibility": val.get("visibility") if isinstance(val, dict) else "",
                "params": [p.get("name") for p in val.get("params", [])] if isinstance(val, dict) else [],
            }
        )
    return {"ok": all_ok, "cli": find_easyeda_cli(), "verified": results}
