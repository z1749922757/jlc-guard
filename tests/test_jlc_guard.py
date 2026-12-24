"""Comprehensive unit and end-to-end integration tests for jlc-guard (zero external dependencies)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from jlc_guard.agent import run_agent_review
from jlc_guard.diff_engine import diff_projects, render_diff_markdown
from jlc_guard.fix_planner import generate_fix_plan
from jlc_guard.llm_providers import LLMProviderError, complete_chat
from jlc_guard.mcp_server import handle_request
from jlc_guard.models import AuditResult, Finding
from jlc_guard.parser import ProjectParseError, load_project, parse_log_lines, parse_log_records
from jlc_guard.report_html import render_audit_html
from jlc_guard.rules import run_audit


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


if __name__ == "__main__":
    unittest.main()
