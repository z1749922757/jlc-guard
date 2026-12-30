"""Safe, reviewable fix plan generator & live CLI apply/re-audit closed loop.

All PCB patch signatures are verified against JLCEDA Pro 4.1.140 `doc api`:
- `eda.pcb_PrimitiveLine.get(id)` / `modify(id, { lineWidth })` / `getState_LineWidth()`
- `eda.pcb_PrimitiveVia.get(id)` / `modify(id, { holeDiameter, diameter })` / `getState_HoleDiameter()` / `getState_Diameter()`
- `eda.pcb_Document.save()`
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from .eda_bridge import (
    close_session,
    ensure_pcb_ready,
    find_easyeda_cli,
    invoke_js,
    open_project,
    save_pcb,
    validate_format,
)
from .models import AuditResult, Finding, FixAction
from .parser import load_project
from .rules import run_audit
from .snapshots import SnapshotError, create_snapshot, rollback_snapshot


def _js_str(value: Any) -> str:
    """Safely encode any value as a JavaScript string literal."""
    return json.dumps(str(value), ensure_ascii=False)


def _build_action(index: int, finding: Finding) -> FixAction:
    action_id = f"FIX-{index:03d}"
    rule_id = finding.rule_id
    target = finding.target
    t_js = _js_str(target)

    if rule_id in {"JLC-DFM-001", "JLC-DFM-002"}:
        limit = float(finding.evidence.get("limit_mil") or finding.evidence.get("recommended_mil") or 12.0)
        js = (
            f"// Verified against JLCEDA Pro 4.1.140 PCB_PrimitiveLine.modify (unit: mil)\n"
            f"const id = {t_js};\n"
            f"const line = await eda.pcb_PrimitiveLine.get(id);\n"
            f"if (!line) throw new Error('line_not_found: ' + id);\n"
            f"const beforeWidth = line.getState_LineWidth();\n"
            f"await eda.pcb_PrimitiveLine.modify(id, {{ lineWidth: {limit} }});\n"
            f"const refreshed = await eda.pcb_PrimitiveLine.get(id);\n"
            f"const afterWidth = refreshed ? refreshed.getState_LineWidth() : null;\n"
            f"if (!refreshed || Math.abs(afterWidth - {limit}) > 0.05) throw new Error('readback_mismatch: ' + afterWidth);\n"
            f"return {{ ok: true, target: id, beforeWidthMil: beforeWidth, afterWidthMil: afterWidth }};"
        )
        return FixAction(
            action_id=action_id,
            rule_id=rule_id,
            risk="medium",
            target=target,
            description=f"将走线 `{target}` 线宽调整至 {limit} mil。",
            impact_scope="仅修改该 PCB 走线图元线宽，需重新跑 DRC 检查间距。",
            verification_basis=f"回读 `getState_LineWidth() == {limit}` 且重跑 `jlc-guard audit` 后 {rule_id} 告警消失。",
            easyeda_js=js,
            rollback_note="执行 `jlc-guard rollback <project>` 还原快照，或在嘉立创EDA 中 Ctrl+Z 撤销。",
            automatable=True,
        )

    if rule_id == "JLC-DFM-003":
        limit = float(finding.evidence.get("limit_mil") or 12.0)
        current = float(finding.evidence.get("diameter_mil") or 0.0)
        recommended = finding.evidence.get("recommended_diameter_mil")
        if recommended is None:
            diameter = max(round(limit + 8.0, 2), current or 24.0)
        else:
            diameter = max(current, float(recommended))
        js = (
            f"// Verified against JLCEDA Pro 4.1.140 PCB_PrimitiveVia.modify (unit: mil)\n"
            f"const id = {t_js};\n"
            f"const via = await eda.pcb_PrimitiveVia.get(id);\n"
            f"if (!via) throw new Error('via_not_found: ' + id);\n"
            f"const beforeHole = via.getState_HoleDiameter();\n"
            f"const beforeDiam = via.getState_Diameter();\n"
            f"await eda.pcb_PrimitiveVia.modify(id, {{ holeDiameter: {limit}, diameter: {diameter} }});\n"
            f"const refreshed = await eda.pcb_PrimitiveVia.get(id);\n"
            f"const afterHole = refreshed ? refreshed.getState_HoleDiameter() : null;\n"
            f"const afterDiam = refreshed ? refreshed.getState_Diameter() : null;\n"
            f"if (!refreshed || Math.abs(afterHole - {limit}) > 0.05) throw new Error('readback_mismatch: ' + afterHole);\n"
            f"return {{ ok: true, target: id, beforeHoleMil: beforeHole, afterHoleMil: afterHole, beforeDiameterMil: beforeDiam, afterDiameterMil: afterDiam }};"
        )
        return FixAction(
            action_id=action_id,
            rule_id=rule_id,
            risk="medium",
            target=target,
            description=f"将过孔 `{target}` 孔径调整为 {limit} mil、外径 {diameter} mil。",
            impact_scope="修改单个过孔钻孔与外径尺寸，需复核周边间距。",
            verification_basis="回读 `getState_HoleDiameter()` 与 `getState_Diameter()` 并重跑 `jlc-guard audit` 验证通过。",
            easyeda_js=js,
            rollback_note="执行 `jlc-guard rollback <project>` 还原快照，或在嘉立创EDA 中 Ctrl+Z。",
            automatable=True,
        )

    if rule_id == "JLC-DFM-004":
        drill = float(finding.evidence.get("drill_mil") or 12.0)
        limit_ring = float(finding.evidence.get("limit_mil") or 3.94)
        new_diameter = float(
            finding.evidence.get("recommended_diameter_mil") or round(drill + 2.0 * limit_ring, 2)
        )
        js = (
            f"// Verified against JLCEDA Pro 4.1.140 PCB_PrimitiveVia.modify (preserve drill, widen diameter)\n"
            f"const id = {t_js};\n"
            f"const via = await eda.pcb_PrimitiveVia.get(id);\n"
            f"if (!via) throw new Error('via_not_found: ' + id);\n"
            f"const beforeDiam = via.getState_Diameter();\n"
            f"await eda.pcb_PrimitiveVia.modify(id, {{ diameter: {new_diameter} }});\n"
            f"const refreshed = await eda.pcb_PrimitiveVia.get(id);\n"
            f"const afterDiam = refreshed ? refreshed.getState_Diameter() : null;\n"
            f"if (!refreshed || Math.abs(afterDiam - {new_diameter}) > 0.05) throw new Error('readback_mismatch: ' + afterDiam);\n"
            f"return {{ ok: true, target: id, beforeDiameterMil: beforeDiam, afterDiameterMil: afterDiam, minAnnularRingMil: {limit_ring} }};"
        )
        return FixAction(
            action_id=action_id,
            rule_id=rule_id,
            risk="medium",
            target=target,
            description=f"增大过孔 `{target}` 外径至 {new_diameter} mil，保证单边焊环 >= {limit_ring} mil。",
            impact_scope="修改过孔外径，需确认不与相邻网络短路。",
            verification_basis="回读 `getState_Diameter()` 并重跑 DRC 与 `jlc-guard audit` 确认焊环满足工艺下限。",
            easyeda_js=js,
            rollback_note="执行 `jlc-guard rollback <project>` 还原快照。",
            automatable=True,
        )

    if rule_id in {"JLC-BOM-001", "JLC-BOM-002", "JLC-QUA-001"}:
        val_js = _js_str(finding.evidence.get("value", ""))
        rule_js = _js_str(rule_id)
        return FixAction(
            action_id=action_id,
            rule_id=rule_id,
            risk="low",
            target=target,
            description=finding.suggestion,
            impact_scope="仅更新器件 BOM 属性字段，不改变电气连接与 PCB 几何图形。",
            verification_basis="重新运行 `jlc-guard audit`，确认 LCSC 编号匹配 `^C\\d{4,}$` 且标称值完整。",
            easyeda_js=(
                f"// Verify API signature via: lceda-pro doc api --search sch_PrimitiveComponent\n"
                f"return {{ manualPartReview: true, rule: {rule_js}, designator: {t_js}, value: {val_js} }};"
            ),
            rollback_note="恢复原 Supplier Part 或 Value 属性。",
            automatable=False,
        )

    rule_js = _js_str(rule_id)
    return FixAction(
        action_id=action_id,
        rule_id=rule_id,
        risk="high" if finding.severity == "critical" else "low",
        target=target,
        description=finding.suggestion,
        impact_scope=f"涉及 {finding.category} 项 `{target}`，建议在嘉立创EDA 界面人工确认后执行。",
        verification_basis=f"重新运行 `jlc-guard audit`，确认 {rule_id} 针对 `{target}` 的告警已消除。",
        easyeda_js=(
            f"// Guided manual step for {rule_id} on {target}\n"
            f"return {{ manualAction: true, rule: {rule_js}, target: {t_js} }};"
        ),
        rollback_note="修改前已建议创建快照，可用 `jlc-guard rollback <project>` 恢复。",
        automatable=False,
    )


def generate_fix_plan(audit: AuditResult) -> dict[str, Any]:
    """Generate a structured fix plan with acceptance table and dry-run patches."""
    actions = [_build_action(i + 1, f) for i, f in enumerate(audit.findings)]
    return {
        "project_name": audit.project_name,
        "source_path": audit.source_path,
        "score_before": audit.score,
        "audit_settings": {key: audit.metrics[key] for key in ("profile", "config_path", "rule_count", "waived_count", "waived_findings")
                           if key in audit.metrics},
        "total_actions": len(actions),
        "automatable_actions": sum(1 for a in actions if a.automatable),
        "risk_breakdown": {
            "low": sum(1 for a in actions if a.risk == "low"),
            "medium": sum(1 for a in actions if a.risk == "medium"),
            "high": sum(1 for a in actions if a.risk == "high"),
        },
        "dry_run_default": True,
        "acceptance_table": [
            {
                "action_id": a.action_id,
                "rule_id": a.rule_id,
                "target": a.target,
                "expected_goal": a.description,
                "impact_scope": a.impact_scope,
                "verification_basis": a.verification_basis,
                "risk": a.risk,
                "automatable": a.automatable,
            }
            for a in actions
        ],
        "actions": [a.to_dict() for a in actions],
    }


def _pcb_disk_fingerprint(project_dir: Path) -> dict[str, tuple[int, int]]:
    fp: dict[str, tuple[int, int]] = {}
    for f in sorted(project_dir.rglob("*.epcb2")):
        if ".jlc-guard-snapshots" in f.parts:
            continue
        st = f.stat()
        fp[f.relative_to(project_dir).as_posix()] = (st.st_mtime_ns, st.st_size)
    return fp


def _wait_for_disk_flush(project_dir: Path, before_fp: dict[str, tuple[int, int]], timeout_s: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        after_fp = _pcb_disk_fingerprint(project_dir)
        if after_fp != before_fp:
            return True
        time.sleep(0.25)
    return False


def _finding_sig(f: Finding) -> tuple[str, str]:
    return (f.rule_id, f.target)


def _extract_source_patch_spec(action: dict[str, Any]) -> tuple[str, dict[str, float]] | None:
    """Extract target record type and V3 `.epcb2` field updates for an automatable DFM action."""
    rule_id = action.get("rule_id")
    js = str(action.get("easyeda_js") or "")
    import re

    if rule_id in {"JLC-DFM-001", "JLC-DFM-002"}:
        m = re.search(r"lineWidth:\s*([0-9]+(?:\.[0-9]+)?)", js)
        if m:
            return ("LINE", {"width": float(m.group(1))})
    elif rule_id == "JLC-DFM-003":
        mh = re.search(r"holeDiameter:\s*([0-9]+(?:\.[0-9]+)?)", js)
        md = re.search(r"diameter:\s*([0-9]+(?:\.[0-9]+)?)", js)
        if mh and md:
            return ("VIA", {"holeDiameter": float(mh.group(1)), "viaDiameter": float(md.group(1))})
    elif rule_id == "JLC-DFM-004":
        md = re.search(r"diameter:\s*([0-9]+(?:\.[0-9]+)?)", js)
        if md:
            return ("VIA", {"viaDiameter": float(md.group(1))})
    return None


_SOURCE_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "width": ("width", "widthMil", "width_mil"),
    "holeDiameter": ("holeDiameter", "drillMil", "drill_mil", "drill"),
    "viaDiameter": ("viaDiameter", "diameterMil", "diameter_mil", "diameter"),
}


def _apply_source_patches_to_eprj3(
    proj_dir: Path,
    plan: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[Path]]:
    """Apply automatable DFM fixes by appending official V3 `ticket + 1` records into `.epcb2`."""
    pcb_files = sorted(
        p for p in proj_dir.rglob("*.epcb2") if ".jlc-guard-snapshots" not in p.parts and ".git" not in p.parts
    )
    if not pcb_files:
        return [], []

    # Build lookup of desired updates: (rec_type, rec_id) -> list[(action, updates_dict)]
    pending: dict[tuple[str, str], list[tuple[dict[str, Any], dict[str, float]]]] = {}
    results: list[dict[str, Any]] = []
    action_result_map: dict[str, dict[str, Any]] = {}

    for action in plan.get("actions", []):
        if not action.get("automatable"):
            r = {
                "action_id": action["action_id"],
                "rule_id": action["rule_id"],
                "target": action["target"],
                "status": "skipped_manual",
            }
            results.append(r)
            continue
        spec = _extract_source_patch_spec(action)
        if spec is None:
            r = {
                "action_id": action["action_id"],
                "rule_id": action["rule_id"],
                "target": action["target"],
                "status": "failed",
                "error": "unable_to_derive_source_patch",
            }
            results.append(r)
            continue
        rec_type, updates = spec
        r = {
            "action_id": action["action_id"],
            "rule_id": action["rule_id"],
            "target": action["target"],
            "status": "failed",
            "error": "target_primitive_not_found_in_epcb2",
        }
        results.append(r)
        action_result_map[action["action_id"]] = r
        pending.setdefault((rec_type, str(action["target"])), []).append((action, updates))

    modified_files: list[Path] = []

    for pcb_file in pcb_files:
        raw_lines = pcb_file.read_text(encoding="utf-8", errors="replace").splitlines()
        # Locate PCB sub-document latest state & max ticket per (type, id)
        has_dochead = False
        for line in raw_lines:
            if "||" not in line:
                continue
            o_str, _ = line.split("||", 1)
            try:
                oj = json.loads(o_str)
            except json.JSONDecodeError:
                continue
            if str(oj.get("type") or "").upper() in {"DOCHEAD", "DOCTYPE"}:
                has_dochead = True
                break

        in_pcb = not has_dochead
        max_ticket = 1
        latest: dict[tuple[str, str], tuple[int, dict[str, Any]]] = {}
        pcb_end_index = len(raw_lines)

        for idx, line in enumerate(raw_lines):
            if "||" not in line:
                continue
            o_str, i_str = line.split("||", 1)
            i_clean = i_str[:-1] if i_str.endswith("|") else i_str
            try:
                oj = json.loads(o_str)
            except json.JSONDecodeError:
                continue
            t = str(oj.get("type") or "").upper()
            if t in {"DOCHEAD", "DOCTYPE"}:
                try:
                    ij = json.loads(i_clean)
                except json.JSONDecodeError:
                    ij = {}
                if in_pcb:
                    pcb_end_index = idx
                    in_pcb = False
                if str(ij.get("docType") or "").upper() == "PCB":
                    in_pcb = True
                continue
            if not in_pcb:
                continue
            tk = int(oj.get("ticket") or 0)
            if tk > max_ticket:
                max_ticket = tk
            rid = str(oj.get("id") or "")
            if not rid:
                continue
            if not i_clean.strip() or i_clean.strip() in {'""', "null"}:
                latest.pop((t, rid), None)
                continue
            try:
                ij = json.loads(i_clean)
            except json.JSONDecodeError:
                continue
            if isinstance(ij, dict):
                prev = latest.get((t, rid))
                if prev is None or tk >= prev[0]:
                    latest[(t, rid)] = (tk, ij)

        appended_lines: list[str] = []
        next_ticket = max_ticket + 1
        for key, items in pending.items():
            if key not in latest:
                continue
            rec_type, rid = key
            _, cur_obj = latest[key]
            updated_obj = dict(cur_obj)
            before_vals: dict[str, Any] = {}
            after_vals: dict[str, Any] = {}
            for _act, updates in items:
                for field_name, new_val in updates.items():
                    aliases = _SOURCE_FIELD_ALIASES.get(field_name, (field_name,))
                    prev_val = next((updated_obj[k] for k in aliases if k in updated_obj), updated_obj.get(field_name))
                    before_vals[field_name] = prev_val
                    updated_obj[field_name] = new_val
                    for alias in aliases:
                        if alias != field_name and alias in updated_obj:
                            updated_obj[alias] = new_val
                    after_vals[field_name] = new_val
            outer = {"type": rec_type, "ticket": next_ticket, "id": rid}
            next_ticket += 1
            appended_lines.append(
                f"{json.dumps(outer, ensure_ascii=False, separators=(',', ':'))}||"
                f"{json.dumps(updated_obj, ensure_ascii=False, separators=(',', ':'))}"
            )
            latest[key] = (next_ticket - 1, updated_obj)
            for act, _ in items:
                res_entry = action_result_map[act["action_id"]]
                res_entry["status"] = "applied"
                res_entry.pop("error", None)
                res_entry["readback"] = {
                    "ok": True,
                    "engine": "v3_source_append",
                    "ticket": next_ticket - 1,
                    "before": before_vals,
                    "after": after_vals,
                    "file": pcb_file.relative_to(proj_dir).as_posix(),
                }

        if appended_lines:
            # Official EasyEDA Pro V3 separates records with `|\n` (LF) without a trailing `|` on EOF.
            clean_before = [ln[:-1] if ln.endswith("|") else ln for ln in raw_lines[:pcb_end_index] if ln.strip()]
            clean_after = [ln[:-1] if ln.endswith("|") else ln for ln in raw_lines[pcb_end_index:] if ln.strip()]
            new_records = clean_before + appended_lines + clean_after
            pcb_file.write_text("|\n".join(new_records), encoding="utf-8", newline="\n")
            modified_files.append(pcb_file)

    return results, modified_files


def apply_fix_plan(
    plan: dict[str, Any],
    session_id: str = "",
    dry_run: bool = True,
    project_path: str | Path | None = None,
    auto_open: bool = False,
    headless: bool = True,
    snapshot: bool = True,
    recheck: bool = True,
    strict: bool = False,
    engine: str = "auto",  # "auto" | "cli" | "source"
    config_path: str | Path | None = None,
    profile: str | None = None,
) -> dict[str, Any]:
    """Apply automatable JS/V3-log patches with snapshot, official validator gate, and re-audit.

    Engines:
      - `cli`: Live JLCEDA Pro session invoke (`PCB_PrimitiveLine.modify` / `PCB_PrimitiveVia.modify` + `PCB_Document.save`).
      - `source`: Official V3 append-only `ticket + 1` patching on `.epcb2`, gated by `lceda-pro format validate` (auto-rollbacks snapshot on any validator error).
      - `auto`: Uses `cli` if a session is supplied or live CLI session opens & loads PCB cleanly; falls back cleanly to `source` + `format validate` when client is not logged in / headless CI.
    """
    src_path = Path(project_path or plan.get("source_path", ""))
    proj_dir = src_path.parent if (src_path.is_file() and src_path.suffix.lower() == ".eprj3") else src_path

    if dry_run:
        results = []
        for action in plan.get("actions", []):
            results.append(
                {
                    "action_id": action["action_id"],
                    "rule_id": action["rule_id"],
                    "target": action["target"],
                    "status": "dry_run" if action.get("automatable") else "skipped_manual",
                }
            )
        return {
            "dry_run": True,
            "engine": engine,
            "session_id": session_id,
            "total": len(results),
            "applied": 0,
            "failed": 0,
            "skipped_manual": sum(1 for r in results if r["status"] == "skipped_manual"),
            "results": results,
        }

    snapshot_meta: dict[str, Any] | None = None
    if snapshot and proj_dir.is_dir():
        try:
            snapshot_meta = create_snapshot(
                proj_dir,
                note=f"pre-apply automatic snapshot (engine={engine})",
                score_before=plan.get("score_before"),
            )
        except SnapshotError as exc:
            return {"ok": False, "dry_run": False, "engine": engine, "error": f"创建执行前快照失败: {exc}"}

    def re_audit() -> AuditResult:
        return run_audit(load_project(proj_dir), strict=strict, config_path=config_path, profile=profile)

    before_audit = re_audit() if (recheck and proj_dir.exists()) else None
    before_fp = _pcb_disk_fingerprint(proj_dir) if proj_dir.is_dir() else {}

    used_engine = engine
    fallback_note: str | None = None
    opened_here = False
    active_session = session_id.strip()
    pcb_ready_res: dict[str, Any] | None = None
    save_res: dict[str, Any] | None = None
    disk_flushed = False
    close_res: dict[str, Any] | None = None
    format_validations: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []

    want_cli = engine == "cli" or (engine == "auto" and (bool(active_session) or (auto_open and find_easyeda_cli())))

    if want_cli:
        cli_ready = False
        cli_error = ""
        try:
            if not active_session:
                if not auto_open:
                    cli_error = "未指定 --session，且未启用 --auto-open。"
                else:
                    open_res = open_project(proj_dir, headless=headless)
                    if not open_res.get("ok"):
                        cli_error = f"打开嘉立创EDA 会话失败: {open_res.get('error') or open_res.get('data')}"
                    else:
                        val = (open_res.get("data") or {}).get("value") if isinstance(open_res.get("data"), dict) else {}
                        active_session = str((val or {}).get("sessionId") or "")
                        if active_session:
                            opened_here = True
                        else:
                            cli_error = "打开工程成功但未返回 sessionId。"

            if active_session and not cli_error:
                pcb_ready_res = ensure_pcb_ready(active_session)
                if pcb_ready_res.get("ok"):
                    cli_ready = True
                else:
                    err_obj = (pcb_ready_res.get("data") or {}).get("error") if isinstance(pcb_ready_res.get("data"), dict) else None
                    cli_error = str((err_obj or {}).get("message") or pcb_ready_res.get("error") or "激活 PCB 文档失败")

            if cli_ready:
                used_engine = "cli"
                for action in plan.get("actions", []):
                    if not action.get("automatable"):
                        results.append(
                            {
                                "action_id": action["action_id"],
                                "rule_id": action["rule_id"],
                                "target": action["target"],
                                "status": "skipped_manual",
                            }
                        )
                        continue
                    res = invoke_js(active_session, action["easyeda_js"])
                    val = (res.get("data") or {}).get("value") if isinstance(res.get("data"), dict) else None
                    biz_ok = bool(res.get("ok") and isinstance(val, dict) and val.get("ok") is True)
                    results.append(
                        {
                            "action_id": action["action_id"],
                            "rule_id": action["rule_id"],
                            "target": action["target"],
                            "status": "applied" if biz_ok else "failed",
                            "readback": val,
                            "cli_result": res,
                        }
                    )

                if any(r["status"] == "applied" for r in results):
                    save_res = save_pcb(active_session)
                    if proj_dir.is_dir():
                        disk_flushed = _wait_for_disk_flush(proj_dir, before_fp, timeout_s=6.0)
        finally:
            if opened_here and active_session:
                close_res = close_session(active_session, destroy=True)

        if not cli_ready:
            if engine == "cli":
                return {
                    "ok": False,
                    "dry_run": False,
                    "engine": "cli",
                    "session_id": active_session,
                    "opened_session": opened_here,
                    "snapshot": snapshot_meta,
                    "pcb_ready": pcb_ready_res,
                    "close_result": close_res,
                    "error": cli_error,
                    "results": [],
                }
            # In auto mode, gracefully fall back to V3 source append + official format validate
            fallback_note = f"CLI 在线会话未就绪（{cli_error}），已自动切换至 V3 协议追加补丁 + 官方 format validate 校验门控。"
            used_engine = "source"
    else:
        used_engine = "source"

    if used_engine == "source":
        if not proj_dir.is_dir():
            return {
                "ok": False,
                "dry_run": False,
                "engine": "source",
                "snapshot": snapshot_meta,
                "error": "source 补丁引擎仅支持解包后的 `.eprj3` 工程目录。",
                "results": [],
            }
        results, modified_files = _apply_source_patches_to_eprj3(proj_dir, plan)
        disk_flushed = bool(modified_files)

        # Hard gate: validate every modified `.epcb2` via official `lceda-pro format validate` if installed
        if modified_files and find_easyeda_cli():
            gate_failed = False
            for mf in modified_files:
                vres = validate_format(mf)
                summary = ((vres.get("data") or {}).get("value") or {}).get("summary") if isinstance(vres.get("data"), dict) else None
                format_validations.append(
                    {
                        "file": mf.relative_to(proj_dir).as_posix(),
                        "ok": bool(vres.get("ok")),
                        "summary": summary,
                    }
                )
                if not vres.get("ok"):
                    gate_failed = True
            if gate_failed:
                rb_res = rollback_snapshot(proj_dir, snapshot_meta["snapshot_id"]) if snapshot_meta else None
                rolled_back_count = 0
                if rb_res:
                    for item in results:
                        if item.get("status") == "applied":
                            item["status"] = "rolled_back"
                            rolled_back_count += 1
                failed_count = sum(1 for r in results if r["status"] == "failed")
                skipped_manual = sum(1 for r in results if r["status"] == "skipped_manual")
                applied_remaining = sum(1 for r in results if r["status"] == "applied")
                return {
                    "ok": False,
                    "dry_run": False,
                    "engine": "source",
                    "fallback_note": fallback_note,
                    "snapshot": snapshot_meta,
                    "auto_rolled_back": bool(rb_res),
                    "disk_flushed": False if rb_res else disk_flushed,
                    "format_validations": format_validations,
                    "total": len(results),
                    "applied": applied_remaining,
                    "rolled_back": rolled_back_count,
                    "failed": failed_count,
                    "skipped_manual": skipped_manual,
                    "error": "官方 `lceda-pro format validate` 校验未通过，已自动回滚执行前快照！",
                    "results": results,
                }

    comparison: dict[str, Any] | None = None
    if recheck and before_audit is not None and proj_dir.exists():
        after_audit = re_audit()
        before_sigs = {_finding_sig(f) for f in before_audit.findings}
        after_sigs = {_finding_sig(f) for f in after_audit.findings}
        resolved = sorted(before_sigs - after_sigs)
        remaining = sorted(after_sigs)
        introduced = sorted(after_sigs - before_sigs)
        comparison = {
            "score_before": before_audit.score,
            "score_after": after_audit.score,
            "score_delta": after_audit.score - before_audit.score,
            "passed_before": before_audit.passed,
            "passed_after": after_audit.passed,
            "findings_before": len(before_audit.findings),
            "findings_after": len(after_audit.findings),
            "resolved_count": len(resolved),
            "resolved": [{"rule_id": r, "target": t} for r, t in resolved],
            "introduced_count": len(introduced),
            "introduced": [{"rule_id": r, "target": t} for r, t in introduced],
            "remaining_count": len(remaining),
        }

    applied_count = sum(1 for r in results if r["status"] == "applied")
    failed_count = sum(1 for r in results if r["status"] == "failed")
    return {
        "ok": failed_count == 0,
        "dry_run": False,
        "engine": used_engine,
        "fallback_note": fallback_note,
        "session_id": active_session,
        "opened_session": opened_here,
        "snapshot": snapshot_meta,
        "pcb_ready": pcb_ready_res,
        "save_result": save_res,
        "disk_flushed": disk_flushed,
        "format_validations": format_validations,
        "close_result": close_res,
        "total": len(results),
        "applied": applied_count,
        "failed": failed_count,
        "skipped_manual": sum(1 for r in results if r["status"] == "skipped_manual"),
        "results": results,
        "comparison": comparison,
    }


def render_audit_settings_markdown(metrics: dict[str, Any]) -> str:
    if "profile" not in metrics:
        return ""
    lines = [f"- 工艺档位：`{metrics['profile']}` / 配置文件：`{metrics.get('config_path') or '内置默认'}` / "
             f"规则数：{metrics['rule_count']} / 已豁免：{metrics['waived_count']}"]
    for finding in metrics.get("waived_findings", []):
        reason = " ".join(finding["reason"].splitlines()) or "未注明原因"
        lines.append(f"- 已豁免 `{finding['rule_id']}` · `{finding['target']}`（{finding['source']}）：{reason}")
    return "\n".join(lines)


def render_fix_plan_markdown(plan: dict[str, Any]) -> str:
    """Render the fix plan and acceptance checklist as Chinese Markdown."""
    lines = [
        f"# 安全修复计划与目标验收表：{plan['project_name']}",
        "",
        f"- 工程路径：`{plan['source_path']}`",
        f"- 修复前健康分：**{plan['score_before']} / 100**",
        *render_audit_settings_markdown(plan.get("audit_settings", {})).splitlines(),
        f"- 修复动作总数：**{plan['total_actions']}**（可自动执行 {plan.get('automatable_actions', 0)} / 风险分布：低 {plan['risk_breakdown']['low']} · 中 {plan['risk_breakdown']['medium']} · 高 {plan['risk_breakdown']['high']}）",
        "- 默认模式：`dry-run`（仅生成审查补丁，不直接改写源文件；传 `--apply --auto-open` 或 `--apply --session <id>` 才执行，并自动创建可回滚快照）",
        "",
        "## 目标验收表",
        "| 编号 | 规则 | 目标 | 预期目标 | 操作影响范围 | 检验依据 | 风险 | 自动 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in plan["acceptance_table"]:
        auto_tag = "是" if row.get("automatable") else "人工"
        lines.append(
            f"| {row['action_id']} | `{row['rule_id']}` | `{row['target']}` | {row['expected_goal']} | "
            f"{row['impact_scope']} | {row['verification_basis']} | {row['risk']} | {auto_tag} |"
        )
    if not plan["acceptance_table"]:
        lines.append("| - | - | - | 当前工程未发现需要修复的问题 | 无 | `jlc-guard audit` 保持通过 | - | - |")

    if plan["actions"]:
        lines.extend(["", "## 建议补丁预览（供 `lceda-pro invoke` 执行）"])
        for action in plan["actions"][:12]:
            lines.extend(
                [
                    f"### {action['action_id']} · `{action['rule_id']}` → `{action['target']}`",
                    f"- 回滚方式：{action['rollback_note']}",
                    "```javascript",
                    action["easyeda_js"],
                    "```",
                    "",
                ]
            )
    return "\n".join(lines) + "\n"


def render_apply_report_markdown(plan: dict[str, Any], execution: dict[str, Any]) -> str:
    """Render live CLI apply results with Before vs After audit comparison."""
    rolled_back = execution.get("rolled_back", 0)
    patch_stats = (
        f"- 补丁统计：成功 **{execution.get('applied', 0)}** / 已回滚 **{rolled_back}** / "
        f"失败 **{execution.get('failed', 0)}** / 跳过人工 **{execution.get('skipped_manual', 0)}**"
        if rolled_back
        else f"- 补丁统计：成功 **{execution.get('applied', 0)}** / 失败 **{execution.get('failed', 0)}** / 跳过人工 **{execution.get('skipped_manual', 0)}**"
    )
    lines = [
        f"# 在线修复闭环执行报告：{plan['project_name']}",
        "",
        *render_audit_settings_markdown(plan.get("audit_settings", {})).splitlines(),
        f"- 执行状态：**{'成功' if execution.get('ok') else '存在失败项'}**",
        f"- 执行引擎：`{execution.get('engine', 'auto')}`",
        f"- 会话 ID：`{execution.get('session_id') or '-'}`（自动打开：{'是' if execution.get('opened_session') else '否'}）",
        f"- 磁盘落盘校验：**{'已落盘' if execution.get('disk_flushed') else '未检测到变化'}**",
        patch_stats,
    ]
    if execution.get("fallback_note"):
        lines.append(f"- 引擎回退说明：{execution['fallback_note']}")
    if execution.get("format_validations"):
        fv = execution["format_validations"]
        fv_ok = all(item.get("ok") for item in fv)
        summary_details = []
        for item in fv:
            sm = item.get("summary")
            if isinstance(sm, dict) and not item.get("ok"):
                summary_details.append(
                    f"{item.get('file', '?')}: error={sm.get('error', '?')}, warning={sm.get('warning', '?')}"
                )
        extra = f"（{'；'.join(summary_details)}）" if summary_details else ""
        lines.append(f"- 官方 `format validate` 门控：**{'全部通过' if fv_ok else '校验失败'}**（{len(fv)} 个文件）{extra}")
    if execution.get("error"):
        lines.append(f"- 错误详情：{execution['error']}")
    snap = execution.get("snapshot")
    if isinstance(snap, dict):
        lines.append(f"- 执行前快照：`{snap.get('snapshot_id')}`（{snap.get('file_count')} 个文件，可用 `jlc-guard rollback` 一键恢复）")

    comp = execution.get("comparison")
    if isinstance(comp, dict):
        lines.extend(
            [
                "",
                "## 修复前后对比（Before → After）",
                "| 指标 | 修复前 | 修复后 | 变化 |",
                "| --- | --- | --- | --- |",
                f"| 健康分 | {comp['score_before']} | {comp['score_after']} | {comp['score_delta']:+d} |",
                f"| 告警总数 | {comp['findings_before']} | {comp['findings_after']} | {comp['findings_after'] - comp['findings_before']:+d} |",
                f"| 是否通过 | {'通过' if comp['passed_before'] else '未通过'} | {'通过' if comp['passed_after'] else '未通过'} | 消除 {comp['resolved_count']} 项 / 新增 {comp['introduced_count']} 项 |",
            ]
        )
        if comp.get("resolved"):
            lines.append("")
            lines.append("### 已消除问题")
            for item in comp["resolved"]:
                lines.append(f"- `{item['rule_id']}` → `{item['target']}`")

    lines.extend(
        [
            "",
            "## 单项补丁回读结果",
            "| 编号 | 规则 | 目标 | 状态 | 回读值 |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for r in execution.get("results", []):
        rb = json.dumps(r.get("readback"), ensure_ascii=False) if r.get("readback") is not None else "-"
        lines.append(f"| `{r['action_id']}` | `{r['rule_id']}` | `{r['target']}` | `{r['status']}` | `{rb}` |")
    return "\n".join(lines) + "\n"
