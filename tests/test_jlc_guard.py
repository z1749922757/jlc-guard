"""Comprehensive unit and end-to-end integration tests for jlc-guard (zero external dependencies)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from jlc_guard.agent import _extract_json_object_with_meta, run_agent_review
from jlc_guard.diff_engine import diff_projects, render_diff_markdown
from jlc_guard.fix_planner import apply_fix_plan, generate_fix_plan, render_apply_report_markdown
from jlc_guard.llm_providers import LLMProviderError, _normalize_openai_url, complete_chat, complete_messages
from jlc_guard.mcp_server import handle_request
from jlc_guard.models import AuditResult, Finding
from jlc_guard.parser import ProjectParseError, load_project, parse_log_lines, parse_log_records
from jlc_guard.report_html import render_audit_html
from jlc_guard.rules import run_audit
from jlc_guard.snapshots import SnapshotError, create_snapshot, list_snapshots, rollback_snapshot


class _MockLLMHandler(BaseHTTPRequestHandler):
    response_body: dict[str, Any] = {}
    response_status: int = 200

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        _ = self.rfile.read(length)
        payload = json.dumps(self.response_body).encode("utf-8")
        self.send_response(self.response_status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


def _start_mock_server(body: dict[str, Any], status: int = 200) -> tuple[ThreadingHTTPServer, str]:
    handler = type(
        "CustomMockHandler",
        (_MockLLMHandler,),
        {"response_body": body, "response_status": status},
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"


class TestJlcGuard(unittest.TestCase):
    def test_ticket_replay_and_deletion_tombstone(self) -> None:
        sample = "\n".join(
            [
                '{"type":"DOCHEAD","ticket":1}||{"docType":"PCB","uuid":"u1"}|',
                '{"type":"LINE","id":"l1","ticket":2}||{"netName":"3V3","layerId":1,"startX":0,"startY":0,"endX":100,"endY":0,"width":3.0}|',
                '{"type":"LINE","id":"l1","ticket":5}||{"netName":"3V3","layerId":1,"startX":0,"startY":0,"endX":100,"endY":0,"width":15.0}|',
                '{"type":"LINE","id":"l1","ticket":3}||{"netName":"3V3","layerId":1,"startX":0,"startY":0,"endX":100,"endY":0,"width":1.0}|',
                '{"type":"COMPONENT","id":"c_old","ticket":4}||{"x":0,"y":0}|',
                '{"type":"COMPONENT","id":"c_old","ticket":6}||""|',
            ]
        )
        doc_type, records, deletions = parse_log_records(sample)
        self.assertEqual(doc_type, "PCB")
        self.assertEqual(deletions, 1)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0][1]["width"], 15.0)

    def test_zero_width_and_zero_drill_not_swallowed(self) -> None:
        sample = "\n".join(
            [
                '{"type":"DOCHEAD","ticket":1}||{"docType":"PCB","uuid":"u2"}|',
                '{"type":"LINE","id":"l_zero","ticket":2}||{"netName":"SIG","layerId":1,"startX":0,"startY":0,"endX":10,"endY":0,"width":0}|',
                '{"type":"VIA","id":"v_zero","ticket":3}||{"netName":"GND","centerX":0,"centerY":0,"holeDiameter":0,"viaDiameter":20}|',
            ]
        )
        tmp = ROOT / "artifacts" / "_tmp_zero_test"
        pcb_dir = tmp / "pcb"
        pcb_dir.mkdir(parents=True, exist_ok=True)
        try:
            (pcb_dir / "PCB1.epcb2").write_text(sample, encoding="utf-8")
            project = load_project(tmp)
            audit = run_audit(project)
            rules = {f.rule_id for f in audit.findings}
            self.assertEqual(project.tracks[0].width_mil, 0.0)
            self.assertEqual(project.vias[0].drill_mil, 0.0)
            self.assertIn("JLC-DFM-001", rules)
            self.assertIn("JLC-DFM-003", rules)
        finally:
            import shutil

            if tmp.exists():
                shutil.rmtree(tmp)

    def test_case1_defects_and_real_checks(self) -> None:
        project = load_project(ROOT / "examples" / "case1_esp32_iot_defects")
        audit = run_audit(project)
        rule_ids = {f.rule_id for f in audit.findings}
        self.assertFalse(audit.passed)
        self.assertLess(audit.score, 50)
        # Ticket tombstone removed U99
        self.assertNotIn("U99", {c.designator for c in project.components})
        self.assertGreaterEqual(project.ticket_deletions, 1)
        # Non-BOM TP1 / H1 must NOT trigger JLC-BOM-001 or JLC-QUA-001
        bom001_targets = {f.target for f in audit.findings if f.rule_id == "JLC-BOM-001"}
        self.assertNotIn("TP1", bom001_targets)
        self.assertNotIn("H1", bom001_targets)
        # Real geometric silkscreen overlap & real Sch<->PCB unplaced LED1
        self.assertGreaterEqual(len(project.silkscreen_overlaps), 1)
        self.assertIn("LED1", project.unplaced_components)
        # Duplicate designator R1 MUST be caught now!
        self.assertIn("JLC-ERC-001", rule_ids)
        self.assertIn("JLC-BOM-001", rule_ids)
        self.assertIn("JLC-BOM-002", rule_ids)
        self.assertIn("JLC-BOM-003", rule_ids)
        self.assertIn("JLC-ERC-002", rule_ids)
        self.assertIn("JLC-ERC-003", rule_ids)
        # 10pF cap on 3V3->GND MUST NOT satisfy decoupling threshold (>=10nF)
        self.assertIn("JLC-SIPI-001", rule_ids)
        self.assertIn("JLC-DFM-001", rule_ids)
        self.assertIn("JLC-DFM-002", rule_ids)
        self.assertIn("JLC-DFM-003", rule_ids)
        self.assertIn("JLC-DFM-004", rule_ids)
        self.assertIn("JLC-DFM-005", rule_ids)
        # Non-copper silkscreen line MUST NOT be counted as copper track
        self.assertNotIn("silk_outline", {t.primitive_id for t in project.tracks})

    def test_case2_semantic_diff_tracks_and_vias(self) -> None:
        old_p = load_project(ROOT / "examples" / "case2_power_buck_v1")
        new_p = load_project(ROOT / "examples" / "case2_power_buck_v2")
        diff = diff_projects(old_p, new_p)
        self.assertTrue(diff["has_changes"])
        self.assertEqual(diff["summary"]["components_added"], 1)
        self.assertEqual(diff["summary"]["components_removed"], 1)
        self.assertEqual(diff["summary"]["components_modified"], 2)
        self.assertEqual(diff["summary"]["nets_added"], 1)
        self.assertEqual(diff["summary"]["tracks_modified"], 2)
        self.assertEqual(diff["summary"]["vias_modified"], 1)
        md = render_diff_markdown(diff)
        self.assertIn("C2", md)
        self.assertIn("D1", md)
        self.assertIn("C408412", md)
        self.assertIn("t1", md)

    def test_case3_clean_v3_eprj3_and_epro(self) -> None:
        for target in ("case3_sensor_clean", "case3_sensor_clean.epro"):
            project = load_project(ROOT / "examples" / target)
            audit = run_audit(project, strict=True)
            self.assertTrue(audit.passed, f"Expected clean pass for {target}, got {audit.findings}")
            self.assertEqual(audit.score, 100)
            self.assertEqual(audit.metrics["lcsc_coverage_pct"], 100.0)

    def test_case4_corrupt_archive_raises(self) -> None:
        with self.assertRaises(ProjectParseError):
            load_project(ROOT / "examples" / "case4_corrupt_archive.epro")

    def test_case5_v2_legacy_epro(self) -> None:
        project = load_project(ROOT / "examples" / "case5_v2_legacy.epro")
        self.assertEqual(project.format_dialect, "v2_array")
        audit = run_audit(project, strict=True)
        self.assertTrue(audit.passed, f"Expected clean V2 pass, got {audit.findings}")
        self.assertEqual(audit.score, 100)

    def test_fix_planner_js_escaping(self) -> None:
        fake_audit = AuditResult(
            project_name="escape_test",
            source_path=".",
            source_format="eprj3",
            score=80,
            passed=False,
            summary={"critical": 1, "warning": 1, "info": 0},
            metrics={},
            findings=[
                Finding(
                    rule_id="JLC-DFM-001",
                    severity="critical",
                    category="DFM",
                    title="thin",
                    message="msg",
                    target="line'with\"quotes\\slash",
                    suggestion="widen",
                    evidence={"limit_mil": 6.0},
                ),
                Finding(
                    rule_id="JLC-DFM-004",
                    severity="critical",
                    category="DFM",
                    title="ring",
                    message="msg",
                    target="via_1",
                    suggestion="widen outer",
                    evidence={"drill_mil": 12.0, "limit_mil": 3.94, "recommended_diameter_mil": 24.0},
                ),
            ],
        )
        plan = generate_fix_plan(fake_audit)
        self.assertEqual(plan["automatable_actions"], 2)
        js0 = plan["actions"][0]["easyeda_js"]
        self.assertIn(json.dumps("line'with\"quotes\\slash"), js0)
        self.assertIn("eda.pcb_PrimitiveVia.modify", plan["actions"][1]["easyeda_js"])

    def test_llm_protocols_via_local_mock_http(self) -> None:
        # OpenAI compatible
        srv, url = _start_mock_server({"choices": [{"message": {"content": "openai-ok"}}]})
        try:
            res = complete_chat("openai", "sys", "usr", base_url=url, api_key="test-key")
            self.assertEqual(res["content"], "openai-ok")
        finally:
            srv.shutdown()
            srv.server_close()

        # Anthropic
        srv, url = _start_mock_server({"content": [{"type": "text", "text": "claude-ok"}]})
        try:
            res = complete_chat("claude", "sys", "usr", base_url=url, api_key="test-key")
            self.assertEqual(res["content"], "claude-ok")
        finally:
            srv.shutdown()
            srv.server_close()

        # Gemini
        srv, url = _start_mock_server({"candidates": [{"content": {"parts": [{"text": "gemini-ok"}]}}]})
        try:
            res = complete_chat("gemini", "sys", "usr", base_url=url, api_key="test-key")
            self.assertEqual(res["content"], "gemini-ok")
        finally:
            srv.shutdown()
            srv.server_close()

        # Malformed body must raise LLMProviderError (never KeyError/IndexError)
        srv, url = _start_mock_server({"unexpected": []})
        try:
            with self.assertRaises(LLMProviderError):
                complete_chat("openai", "sys", "usr", base_url=url, api_key="test-key")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_agent_multistep_trace_and_html(self) -> None:
        review = run_agent_review(
            str(ROOT / "examples" / "case2_power_buck_v2"),
            baseline_path=str(ROOT / "examples" / "case2_power_buck_v1"),
            provider="mock",
        )
        self.assertEqual(review["llm"]["mode"], "deterministic_offline")
        tools_used = [t["tool"] for t in review["agent_trace"]]
        self.assertIn("audit_project", tools_used)
        self.assertIn("diff_with_baseline", tools_used)
        self.assertIn("build_fix_plan", tools_used)
        html_doc = render_audit_html(
            review["audit_result"],
            fix_plan=review["fix_plan"],
            analysis_md=review["analysis_markdown"],
            agent_trace=review["agent_trace"],
        )
        self.assertIn("Agent 多步推理轨迹", html_doc)
        self.assertIn("目标验收表", html_doc)

    def test_mcp_stdio_end_to_end(self) -> None:
        init_resp = handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "jlc-guard-mcp")

        env = os.environ.copy()
        env["PYTHONPATH"] = str(SRC)
        env["PYTHONIOENCODING"] = "utf-8"
        requests = "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {
                            "name": "jlc_audit",
                            "arguments": {"project_path": str(ROOT / "examples" / "case5_v2_legacy.epro")},
                        },
                    }
                ),
            ]
        ) + "\n"
        proc = subprocess.run(
            [sys.executable, "-m", "jlc_guard", "mcp"],
            input=requests,
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(len(lines), 3)
        tool_names = [t["name"] for t in lines[1]["result"]["tools"]]
        self.assertIn("jlc_eda_sessions", tool_names)
        self.assertIn("jlc_eda_api_search", tool_names)
        audit_payload = json.loads(lines[2]["result"]["content"][0]["text"])
        self.assertEqual(audit_payload["score"], 100)

    def test_cli_fallback_when_api_key_missing(self) -> None:
        env = os.environ.copy()
        env.pop("DEEPSEEK_API_KEY", None)
        env["PYTHONPATH"] = str(SRC)
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "jlc_guard",
                "agent",
                str(ROOT / "examples" / "case3_sensor_clean"),
                "--provider",
                "deepseek",
                "--format",
                "json",
            ],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["llm"]["mode"], "fallback_offline")
        self.assertIn("DEEPSEEK_API_KEY", data["llm"]["fallback_reason"])

    def test_parse_log_lines_backward_compat(self) -> None:
        sample = '{"type":"COMPONENT","id":"c1","ticket":1}||{"x":10,"y":20}|\n'
        records = parse_log_lines(sample)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0][0]["type"], "COMPONENT")

    def test_real_fixture_eprj3_example(self) -> None:
        fixture = ROOT / "tests" / "fixtures" / "real" / "eprj3-example"
        project = load_project(fixture)
        audit = run_audit(project)
        self.assertEqual(project.source_format, "eprj3")
        self.assertEqual(project.format_dialect, "v3_log")
        self.assertEqual(len(project.components), 12)
        self.assertEqual(audit.metrics["lcsc_coverage_pct"], 100.0)
        self.assertTrue(audit.passed)
        self.assertGreaterEqual(audit.score, 95)
        # Simulation sheets must be skipped with warning, not mixed into components
        self.assertTrue(any("仿真" in w for w in project.warnings))
        # PAD_NET must resolve PCB instance IDs to real designators like C1 / L1
        all_net_des = {c.designator for conns in project.nets.values() for c in conns}
        self.assertIn("C1", all_net_des)
        self.assertIn("L1", all_net_des)

    def test_real_fixture_led_board(self) -> None:
        fixture = ROOT / "tests" / "fixtures" / "real" / "LED-Board"
        project = load_project(fixture)
        audit = run_audit(project, strict=True)
        self.assertEqual(len(project.components), 15)
        self.assertEqual(len(project.tracks), 41)
        self.assertEqual(len(project.vias), 4)
        self.assertEqual(audit.score, 100)
        self.assertTrue(audit.passed)

    def test_real_fixture_esphome_epro2(self) -> None:
        fixture = ROOT / "tests" / "fixtures" / "real" / "esphome_weather.epro2"
        project = load_project(fixture)
        audit = run_audit(project)
        self.assertEqual(project.source_format, "epro2")
        self.assertEqual(len(project.components), 51)
        self.assertEqual(len(project.tracks), 217)
        self.assertEqual(len(project.vias), 40)
        self.assertEqual(audit.metrics["lcsc_coverage_pct"], 100.0)
        self.assertEqual(audit.summary["critical"], 0)
        self.assertTrue(audit.passed)
        self.assertGreaterEqual(audit.score, 70)

    def test_real_fixture_daaga_v2_epro(self) -> None:
        fixture = ROOT / "tests" / "fixtures" / "real" / "Daaga1.3V.epro"
        project = load_project(fixture)
        audit = run_audit(project)
        self.assertEqual(project.source_format, "epro")
        self.assertEqual(project.format_dialect, "v2_array")
        self.assertEqual(len(project.components), 45)
        self.assertEqual(len(project.tracks), 657)
        self.assertEqual(len(project.vias), 411)
        # Zero false-positive track/via DFM errors on valid real V2 geometry
        dfm_rules = {f.rule_id for f in audit.findings if f.category == "DFM"}
        self.assertEqual(dfm_rules, set())
        self.assertGreaterEqual(audit.metrics["lcsc_coverage_pct"], 80.0)

    def _make_mutated_led_board(self, dest: Path, include_vias: bool = True) -> Path:
        shutil.copytree(ROOT / "tests" / "fixtures" / "real" / "LED-Board", dest)
        pcb = dest / "pcb" / "PCB1.epcb2"
        records = [r[:-1] if r.endswith("|") else r for r in pcb.read_text(encoding="utf-8").splitlines() if r.strip()]
        mutated: list[str] = []
        for rec in records:
            if "||" not in rec:
                mutated.append(rec)
                continue
            o_str, i_str = rec.split("||", 1)
            oj = json.loads(o_str)
            rid = oj.get("id")
            rtype = oj.get("type")
            if rtype == "LINE" and rid == "2d9d228e25ce3ff3":
                ij = json.loads(i_str)
                ij["width"] = 3.5
                rec = f"{o_str}||{json.dumps(ij, ensure_ascii=False, separators=(',', ':'))}"
            elif include_vias and rtype == "VIA" and rid == "0aecff5bfa2a4c56":
                ij = json.loads(i_str)
                ij["holeDiameter"] = 8.0
                ij["viaDiameter"] = 16.0
                rec = f"{o_str}||{json.dumps(ij, ensure_ascii=False, separators=(',', ':'))}"
            elif include_vias and rtype == "VIA" and rid == "6681f34341eebfc0":
                ij = json.loads(i_str)
                ij["holeDiameter"] = 12.0
                ij["viaDiameter"] = 16.0
                rec = f"{o_str}||{json.dumps(ij, ensure_ascii=False, separators=(',', ':'))}"
            mutated.append(rec)
        pcb.write_text("|\n".join(mutated), encoding="utf-8", newline="\n")
        return pcb

    def test_snapshot_create_list_rollback_and_parser_ignores_snapshots(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "LED-Board"
            shutil.copytree(ROOT / "tests" / "fixtures" / "real" / "LED-Board", proj_dir)
            pcb = proj_dir / "pcb" / "PCB1.epcb2"
            orig_bytes = pcb.read_bytes()

            meta = create_snapshot(proj_dir, note="unit-test", score_before=100)
            self.assertEqual(meta["file_count"], 4)
            snaps = list_snapshots(proj_dir)
            self.assertEqual(len(snaps), 1)
            self.assertEqual(snaps[0]["snapshot_id"], meta["snapshot_id"])

            # Parser must ignore `.jlc-guard-snapshots` and never duplicate components/tracks
            project = load_project(proj_dir)
            self.assertEqual(len(project.components), 15)
            self.assertEqual(len(project.tracks), 41)
            self.assertEqual(len(project.vias), 4)

            # Mutate file + create extra stray file, then verify rollback restores byte-exact state
            pcb.write_text("corrupted", encoding="utf-8")
            stray = proj_dir / "stray_file.tmp"
            stray.write_text("temp", encoding="utf-8")

            rb = rollback_snapshot(proj_dir, snapshot_id=meta["snapshot_id"])
            self.assertTrue(rb["ok"])
            self.assertTrue(rb["verified_sha256"])
            self.assertEqual(rb["restored_files"], 4)
            self.assertEqual(rb["removed_extra_files"], 1)
            self.assertFalse(stray.exists())
            self.assertEqual(pcb.read_bytes(), orig_bytes)

    def test_apply_fix_plan_source_engine_before_after_and_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "LED-Board"
            pcb = self._make_mutated_led_board(proj_dir, include_vias=True)
            before_bytes = pcb.read_bytes()

            before_audit = run_audit(load_project(proj_dir))
            self.assertEqual(before_audit.score, 55)
            self.assertFalse(before_audit.passed)
            self.assertEqual({f.rule_id for f in before_audit.findings}, {"JLC-DFM-001", "JLC-DFM-003", "JLC-DFM-004"})

            plan = generate_fix_plan(before_audit)
            self.assertEqual(plan["automatable_actions"], 3)

            # Dry-run must leave project untouched
            dry_res = apply_fix_plan(plan, dry_run=True, project_path=proj_dir, engine="source")
            self.assertTrue(dry_res["dry_run"])
            self.assertEqual(dry_res["applied"], 0)
            self.assertEqual(pcb.read_bytes(), before_bytes)

            # Real source apply with automatic snapshot, optional official format validate, and re-audit
            exec_res = apply_fix_plan(plan, dry_run=False, project_path=proj_dir, engine="source")
            self.assertTrue(exec_res["ok"], exec_res)
            self.assertEqual(exec_res["engine"], "source")
            self.assertEqual(exec_res["applied"], 3)
            self.assertEqual(exec_res["failed"], 0)
            self.assertIsNotNone(exec_res["snapshot"])
            comp = exec_res["comparison"]
            self.assertIsNotNone(comp)
            self.assertEqual(comp["score_before"], 55)
            self.assertEqual(comp["score_after"], 100)
            self.assertEqual(comp["score_delta"], 45)
            self.assertEqual(comp["resolved_count"], 3)
            self.assertEqual(comp["introduced_count"], 0)
            self.assertTrue(comp["passed_after"])

            # If official lceda-pro CLI is installed on host, format validate gate must pass with 0 error & 0 warning
            if exec_res["format_validations"]:
                for item in exec_res["format_validations"]:
                    self.assertTrue(item["ok"], item)
                    if isinstance(item.get("summary"), dict):
                        self.assertEqual(item["summary"].get("error"), 0, item)
                        self.assertEqual(item["summary"].get("warning"), 0, item)

            md = render_apply_report_markdown(plan, exec_res)
            self.assertIn("+45", md)
            self.assertIn("v3_source_append", md)

            # One-click rollback must restore exact pre-apply state
            rb = rollback_snapshot(proj_dir)
            self.assertTrue(rb["verified_sha256"])
            self.assertEqual(pcb.read_bytes(), before_bytes)
            reverted_audit = run_audit(load_project(proj_dir))
            self.assertEqual(reverted_audit.score, 55)

    def test_apply_fix_plan_auto_rollback_on_validator_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "LED-Board"
            pcb = self._make_mutated_led_board(proj_dir, include_vias=False)
            before_bytes = pcb.read_bytes()

            audit = run_audit(load_project(proj_dir))
            plan = generate_fix_plan(audit)

            with (
                mock.patch("jlc_guard.fix_planner.find_easyeda_cli", return_value="mock-lceda-pro"),
                mock.patch(
                    "jlc_guard.fix_planner.validate_format",
                    return_value={"ok": False, "data": {"value": {"summary": {"error": 1}}}},
                ),
            ):
                exec_res = apply_fix_plan(plan, dry_run=False, project_path=proj_dir, engine="source")

            self.assertFalse(exec_res["ok"])
            self.assertTrue(exec_res["auto_rolled_back"])
            self.assertFalse(exec_res["disk_flushed"])
            self.assertEqual(exec_res["applied"], 0)
            self.assertEqual(exec_res["rolled_back"], 1)
            self.assertEqual(exec_res["failed"], 0)
            self.assertTrue(all(r["status"] == "rolled_back" for r in exec_res["results"] if r["status"] != "skipped_manual"))
            self.assertIn("format validate", exec_res["error"])
            self.assertEqual(pcb.read_bytes(), before_bytes)
            md = render_apply_report_markdown(plan, exec_res)
            self.assertIn("已回滚 **1**", md)
            self.assertNotIn("`官方 `", md)
            self.assertIn("| `rolled_back` |", md)

    def test_source_patch_without_dochead_and_with_alias_fields(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "minimal"
            pcb_dir = proj_dir / "pcb"
            pcb_dir.mkdir(parents=True)
            (proj_dir / "minimal.eprj3").write_text('{"name":"minimal"}', encoding="utf-8")
            pcb = pcb_dir / "PCB1.epcb2"
            pcb.write_text(
                "|\n".join(
                    [
                        '{"type":"LINE","ticket":1,"id":"t1"}||{"layerId":1,"netName":"SIG","widthMil":3.0,"startX":0,"startY":0,"endX":100,"endY":0}',
                        '{"type":"VIA","ticket":2,"id":"v1"}||{"netName":"SIG","centerX":50,"centerY":50,"drillMil":8.0,"diameterMil":16.0}',
                        '{"type":"RECT","ticket":3,"id":"o1"}||{"layerId":11,"x":0,"y":200,"width":200,"height":200}',
                    ]
                ),
                encoding="utf-8",
            )
            before = run_audit(load_project(proj_dir))
            plan = generate_fix_plan(before)
            with mock.patch("jlc_guard.fix_planner.find_easyeda_cli", return_value=None):
                exec_res = apply_fix_plan(plan, dry_run=False, project_path=proj_dir, engine="source")
            self.assertTrue(exec_res["ok"], exec_res)
            self.assertGreaterEqual(exec_res["applied"], 2)
            self.assertTrue(exec_res["comparison"]["passed_after"])
            self.assertEqual(exec_res["comparison"]["score_after"], 100)

    def test_agent_offline_baseline_lists_modified_track_and_via_ids(self) -> None:
        review = run_agent_review(
            str(ROOT / "examples" / "case2_power_buck_v2"),
            provider="mock",
            baseline_path=str(ROOT / "examples" / "case2_power_buck_v1"),
        )
        analysis = review["analysis_markdown"]
        self.assertIn("走线变更 `t1, t2`", analysis)
        self.assertIn("过孔变更 `v1`", analysis)
        self.assertNotIn("走线变更 `, `", analysis)
        self.assertNotIn("过孔变更 ``", analysis)

    def test_corrupt_crc_zip_zip_bomb_and_non_finite_numbers(self) -> None:
        import zipfile
        from jlc_guard import parser as parser_mod

        # Non-finite / overflow numeric strings must never crash _to_float or _to_int
        self.assertEqual(parser_mod._to_float("inf", default=1.5), 1.5)
        self.assertEqual(parser_mod._to_float("nan", default=2.5), 2.5)
        self.assertEqual(parser_mod._to_int("1e400", default=7), 7)
        self.assertEqual(parser_mod._to_int("inf", default=9), 9)

        with tempfile.TemporaryDirectory() as td:
            # 1. Valid ZIP directory with corrupted internal member header/CRC -> ProjectParseError
            bad_crc = Path(td) / "bad_crc.epro"
            with zipfile.ZipFile(bad_crc, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("project.json", '{"name":"corrupt"}' + " " * 64)
            raw = bytearray(bad_crc.read_bytes())
            raw[35] ^= 0xFF
            bad_crc.write_bytes(raw)
            self.assertTrue(zipfile.is_zipfile(bad_crc))
            with self.assertRaises(ProjectParseError):
                load_project(bad_crc)

            # 2. Oversized uncompressed entry (Zip Bomb guard) -> ProjectParseError
            bomb = Path(td) / "bomb.epro2"
            with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("project2.json", '{"name":"bomb"}')
                zf.writestr("board.epru", "A" * 4096)
            with mock.patch.object(parser_mod, "MAX_ARCHIVE_UNCOMPRESSED_BYTES", 1024):
                with self.assertRaises(ProjectParseError):
                    load_project(bomb)

    def test_snapshot_rollback_rejects_path_traversal_and_bad_id(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "proj"
            proj_dir.mkdir()
            (proj_dir / "proj.eprj3").write_text("{}", encoding="utf-8")
            snap_dir = proj_dir / ".jlc-guard-snapshots" / "evil_snap"
            files_dir = snap_dir / "files"
            files_dir.mkdir(parents=True)
            (files_dir / "ok.txt").write_text("hello", encoding="utf-8")
            outside = Path(td) / "outside_secret.txt"
            outside.write_text("do-not-touch", encoding="utf-8")

            # Traversal in `files` key
            meta = {
                "snapshot_id": "evil_snap",
                "files": {"../outside_secret.txt": "0" * 64},
            }
            (snap_dir / "snapshot_meta.json").write_text(json.dumps(meta), encoding="utf-8")
            with self.assertRaises(SnapshotError):
                rollback_snapshot(proj_dir, snapshot_id="evil_snap")
            self.assertEqual(outside.read_text(encoding="utf-8"), "do-not-touch")

            # Traversal in `snapshot_id`
            meta["snapshot_id"] = "../evil_snap"
            meta["files"] = {"ok.txt": "0" * 64}
            (snap_dir / "snapshot_meta.json").write_text(json.dumps(meta), encoding="utf-8")
            with self.assertRaises(SnapshotError):
                rollback_snapshot(proj_dir)

    def test_apply_fix_plan_cli_engine_mocked_closed_loop(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "LED-Board"
            pcb = self._make_mutated_led_board(proj_dir, include_vias=False)
            audit = run_audit(load_project(proj_dir))
            self.assertEqual(audit.score, 85)
            plan = generate_fix_plan(audit)

            def _fake_save(_sid: str) -> dict[str, Any]:
                # Simulate JLCEDA Pro flushing updated line width record to `.epcb2` on disk
                raw = pcb.read_text(encoding="utf-8")
                records = [r[:-1] if r.endswith("|") else r for r in raw.splitlines() if r.strip()]
                orig_line = next(r for r in records if '"2d9d228e25ce3ff3"' in r and '"LINE"' in r)
                _, i_str = orig_line.split("||", 1)
                ij = json.loads(i_str)
                ij["width"] = 5.0
                appended = f'{{"type":"LINE","ticket":9999,"id":"2d9d228e25ce3ff3"}}||{json.dumps(ij, separators=(",", ":"))}'
                records.append(appended)
                pcb.write_text("|\n".join(records), encoding="utf-8", newline="\n")
                return {"ok": True, "data": {"ok": True, "value": {"ok": True, "saved": True}}}

            with (
                mock.patch(
                    "jlc_guard.fix_planner.open_project",
                    return_value={"ok": True, "data": {"ok": True, "value": {"sessionId": "mock-sess-1"}}},
                ),
                mock.patch(
                    "jlc_guard.fix_planner.ensure_pcb_ready",
                    return_value={"ok": True, "data": {"ok": True, "value": {"ok": True, "tabId": "tab-1"}}},
                ),
                mock.patch(
                    "jlc_guard.fix_planner.invoke_js",
                    return_value={
                        "ok": True,
                        "data": {"ok": True, "value": {"ok": True, "beforeWidthMil": 3.5, "afterWidthMil": 5.0}},
                    },
                ),
                mock.patch("jlc_guard.fix_planner.save_pcb", side_effect=_fake_save),
                mock.patch(
                    "jlc_guard.fix_planner.close_session",
                    return_value={"ok": True},
                ) as mock_close,
            ):
                exec_res = apply_fix_plan(
                    plan,
                    dry_run=False,
                    project_path=proj_dir,
                    auto_open=True,
                    engine="cli",
                )

            self.assertTrue(exec_res["ok"], exec_res)
            self.assertEqual(exec_res["engine"], "cli")
            self.assertTrue(exec_res["opened_session"])
            self.assertTrue(exec_res["disk_flushed"])
            self.assertEqual(exec_res["applied"], 1)
            self.assertEqual(exec_res["comparison"]["score_before"], 85)
            self.assertEqual(exec_res["comparison"]["score_after"], 100)
            mock_close.assert_called_once_with("mock-sess-1", destroy=True)

    def test_mcp_v04_tools_exposed_and_callable(self) -> None:
        list_resp = handle_request({"jsonrpc": "2.0", "id": 10, "method": "tools/list"})
        tool_names = [t["name"] for t in list_resp["result"]["tools"]]
        for expected in (
            "jlc_eda_verify_apis",
            "jlc_eda_validate_format",
            "jlc_apply_fix_plan",
            "jlc_rollback",
        ):
            self.assertIn(expected, tool_names)

        # Default dry-run apply via MCP must never mutate project files
        dry_call = handle_request(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {
                    "name": "jlc_apply_fix_plan",
                    "arguments": {"project_path": str(ROOT / "examples" / "case1_esp32_iot_defects")},
                },
            }
        )
        payload = json.loads(dry_call["result"]["content"][0]["text"])
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["applied"], 0)

        # Rollback list_only via MCP on a temp snapshot
        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "LED-Board"
            shutil.copytree(ROOT / "tests" / "fixtures" / "real" / "LED-Board", proj_dir)
            meta = create_snapshot(proj_dir, note="mcp-test")
            rb_list = handle_request(
                {
                    "jsonrpc": "2.0",
                    "id": 12,
                    "method": "tools/call",
                    "params": {
                        "name": "jlc_rollback",
                        "arguments": {"project_path": str(proj_dir), "list_only": True},
                    },
                }
            )
            snaps = json.loads(rb_list["result"]["content"][0]["text"])
            self.assertEqual(len(snaps), 1)
            self.assertEqual(snaps[0]["snapshot_id"], meta["snapshot_id"])

    def test_llm_url_normalization_and_temperature_422_retry(self) -> None:
        self.assertEqual(
            _normalize_openai_url("https://maas-api.antdigital.com/v1"),
            "https://maas-api.antdigital.com/v1/chat/completions",
        )
        self.assertEqual(
            _normalize_openai_url("https://api.deepseek.com/v1/chat/completions"),
            "https://api.deepseek.com/v1/chat/completions",
        )

        seen_requests: list[tuple[str, dict[str, Any]]] = []

        class _TempStrictHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                req_body = json.loads(self.rfile.read(length).decode("utf-8"))
                seen_requests.append((self.path, req_body))
                if req_body.get("temperature") != 1:
                    err = {"error": {"message": "invalid temperature: only 1 is allowed for this model"}}
                    payload = json.dumps(err).encode("utf-8")
                    self.send_response(422)
                else:
                    ok = {
                        "choices": [{"message": {"content": "kimi-ok", "reasoning_content": "thought"}}],
                        "usage": {
                            "prompt_tokens": 10,
                            "completion_tokens": 25,
                            "total_tokens": 35,
                            "completion_tokens_details": {"reasoning_tokens": 20},
                        },
                    }
                    payload = json.dumps(ok).encode("utf-8")
                    self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _TempStrictHandler)
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            res = complete_messages(
                "kimi",
                [{"role": "user", "content": "ping"}],
                model="kimi-k3.1-pro",
                base_url=f"http://127.0.0.1:{port}/v1",
                api_key="dummy-key",
            )
            self.assertEqual(res["content"], "kimi-ok")
            self.assertTrue(res["temperature_adjusted"])
            self.assertEqual(res["usage"]["reasoning_tokens"], 20)
            self.assertEqual(len(seen_requests), 2)
            self.assertEqual(seen_requests[0][0], "/v1/chat/completions")
            self.assertEqual(seen_requests[1][1]["temperature"], 1)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_agent_hardened_json_parser_multivendor_quirks(self) -> None:
        # 1. Reasoning tag + prose + fenced JSON with raw newline
        raw1 = '<think>check line width</think>\n好的，这是结论：\n```json\n{"action": "final", "analysis_markdown": "第一行\n第二行"}\n```'
        obj1, rep1 = _extract_json_object_with_meta(raw1)
        self.assertIsNotNone(obj1)
        self.assertTrue(rep1)
        self.assertEqual(obj1["action"], "final")
        self.assertIn("第二行", obj1["analysis_markdown"])

        # 2. Missing single trailing `}` (observed on ling-3.2-air T2)
        raw2 = '{"action": "tool", "thought": "check net", "tool": "inspect_net", "args": {"net_name": "5V"}'
        obj2, rep2 = _extract_json_object_with_meta(raw2)
        self.assertIsNotNone(obj2)
        self.assertTrue(rep2)
        self.assertEqual(obj2["action"], "tool")
        self.assertEqual(obj2["tool"], "inspect_net")
        self.assertEqual(obj2["args"], {"net_name": "5V"})

        # 3. Field aliases (`call_tool` + `arguments` as JSON string)
        raw3 = '调用工具：{"action": "call_tool", "tool": "inspect_component", "arguments": "{\\"designator\\": \\"U1\\"}"}'
        obj3, rep3 = _extract_json_object_with_meta(raw3)
        self.assertIsNotNone(obj3)
        self.assertTrue(rep3)
        self.assertEqual(obj3["action"], "tool")
        self.assertEqual(obj3["args"], {"designator": "U1"})

    def test_agent_max_steps_runs_final_synthesis_turn(self) -> None:
        turns = [
            '{"action": "tool", "thought": "step1", "tool": "audit_project", "args": {}}',
            '{"action": "tool", "thought": "step2", "tool": "build_fix_plan", "args": {}}',
            '{"action": "final", "thought": "synth", "analysis_markdown": "synthesized-live-report"}',
        ]
        idx = {"n": 0}

        class _SeqHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(length)
                text = turns[min(idx["n"], len(turns) - 1)]
                idx["n"] += 1
                payload = json.dumps(
                    {
                        "choices": [{"message": {"content": text}}],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _SeqHandler)
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            review = run_agent_review(
                str(ROOT / "examples" / "case3_sensor_clean"),
                provider="openai_compat",
                model="test-model",
                max_steps=2,
                fallback_offline=False,
                base_url=f"http://127.0.0.1:{port}/v1",
                api_key="dummy-key",
            )
            self.assertEqual(review["llm"]["mode"], "live_llm")
            self.assertEqual(review["llm"]["calls"], 3)
            self.assertEqual(review["analysis_markdown"], "synthesized-live-report")
            self.assertEqual(review["llm"]["usage"]["total_tokens"], 45)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
