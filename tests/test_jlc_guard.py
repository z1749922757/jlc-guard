"""Unit and end-to-end integration tests for jlc-guard (zero external dependencies)."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from jlc_guard.agent import run_agent_review
from jlc_guard.diff_engine import diff_projects, render_diff_markdown
from jlc_guard.fix_planner import generate_fix_plan
from jlc_guard.mcp_server import handle_request
from jlc_guard.parser import ProjectParseError, load_project, parse_log_lines
from jlc_guard.report_html import render_audit_html
from jlc_guard.rules import run_audit


class TestJlcGuard(unittest.TestCase):
    def test_parse_outer_inner_log_format(self) -> None:
        sample = '{"type":"COMPONENT","id":"c1","ticket":1}||{"designator":"R1","value":"10k"}|\n'
        records = parse_log_lines(sample)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0][0]["type"], "COMPONENT")
        self.assertEqual(records[0][1]["designator"], "R1")

    def test_case1_defects_detected(self) -> None:
        project = load_project(ROOT / "examples" / "case1_esp32_iot_defects")
        audit = run_audit(project)
        rule_ids = {f.rule_id for f in audit.findings}
        self.assertFalse(audit.passed)
        self.assertLess(audit.score, 60)
        self.assertIn("JLC-BOM-001", rule_ids)
        self.assertIn("JLC-BOM-002", rule_ids)
        self.assertIn("JLC-BOM-003", rule_ids)
        self.assertIn("JLC-ERC-002", rule_ids)
        self.assertIn("JLC-ERC-003", rule_ids)
        self.assertIn("JLC-SIPI-001", rule_ids)
        self.assertIn("JLC-DFM-001", rule_ids)
        self.assertIn("JLC-DFM-002", rule_ids)
        self.assertIn("JLC-DFM-003", rule_ids)
        self.assertIn("JLC-DFM-004", rule_ids)
        self.assertIn("JLC-DFM-005", rule_ids)

    def test_case2_semantic_diff(self) -> None:
        old_p = load_project(ROOT / "examples" / "case2_power_buck_v1")
        new_p = load_project(ROOT / "examples" / "case2_power_buck_v2")
        diff = diff_projects(old_p, new_p)
        self.assertTrue(diff["has_changes"])
        self.assertEqual(diff["summary"]["components_added"], 1)
        self.assertEqual(diff["summary"]["components_removed"], 1)
        self.assertEqual(diff["summary"]["components_modified"], 2)
        self.assertEqual(diff["summary"]["nets_added"], 1)
        md = render_diff_markdown(diff)
        self.assertIn("C2", md)
        self.assertIn("D1", md)
        self.assertIn("C408412", md)

    def test_case3_clean_eprj3_and_epro(self) -> None:
        for target in ("case3_sensor_clean", "case3_sensor_clean.epro"):
            project = load_project(ROOT / "examples" / target)
            audit = run_audit(project, strict=True)
            self.assertTrue(audit.passed, f"Expected clean pass for {target}, got {audit.findings}")
            self.assertEqual(audit.score, 100)
            self.assertEqual(audit.metrics["lcsc_coverage_pct"], 100.0)

    def test_case4_corrupt_archive_raises(self) -> None:
        with self.assertRaises(ProjectParseError):
            load_project(ROOT / "examples" / "case4_corrupt_archive.epro")

    def test_agent_fix_plan_and_html(self) -> None:
        review = run_agent_review(str(ROOT / "examples" / "case1_esp32_iot_defects"), provider="mock")
        self.assertEqual(review["llm"]["mode"], "deterministic_offline")
        self.assertGreater(len(review["fix_plan"]["acceptance_table"]), 0)
        audit = run_audit(load_project(ROOT / "examples" / "case1_esp32_iot_defects"))
        html_doc = render_audit_html(audit, fix_plan=review["fix_plan"], analysis_md=review["analysis_markdown"])
        self.assertIn("jlc-guard 工程审查报告", html_doc)
        self.assertIn("ESP32_IoT_Defects", html_doc)

    def test_mcp_protocol_handlers(self) -> None:
        init_resp = handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertIsNotNone(init_resp)
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "jlc-guard-mcp")

        tools_resp = handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tool_names = [t["name"] for t in tools_resp["result"]["tools"]]
        self.assertIn("jlc_audit", tool_names)
        self.assertIn("jlc_diff", tool_names)
        self.assertIn("jlc_agent_review", tool_names)

        call_resp = handle_request(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "jlc_audit", "arguments": {"project_path": str(ROOT / "examples" / "case3_sensor_clean")}},
            }
        )
        payload = json.loads(call_resp["result"]["content"][0]["text"])
        self.assertEqual(payload["score"], 100)

    def test_cli_fallback_when_api_key_missing(self) -> None:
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
            env={"PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8"},
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["llm"]["mode"], "fallback_offline")
        self.assertIn("DEEPSEEK_API_KEY", data["llm"]["fallback_reason"])


if __name__ == "__main__":
    unittest.main()
