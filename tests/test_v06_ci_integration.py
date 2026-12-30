from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from jlc_guard import __version__
from jlc_guard.baseline import apply_baseline, save_baseline
from jlc_guard.cli import _format_audit_markdown, main
from jlc_guard.mcp_server import _handle_tool_call
from jlc_guard.models import AuditResult, Finding, ProjectData
from jlc_guard.parser import load_project
from jlc_guard.pr_comment import render_pr_comment
from jlc_guard.precommit import install_hook, resolve_projects, run_pre_commit
from jlc_guard.rules import run_audit
from jlc_guard.sarif import sarif_dict


ROOT = Path(__file__).resolve().parents[1]
CASE1 = ROOT / "examples" / "case1_esp32_iot_defects"
CASE2_V1 = ROOT / "examples" / "case2_power_buck_v1"
CASE2_V2 = ROOT / "examples" / "case2_power_buck_v2"


class TestV06Sarif(unittest.TestCase):
    def test_sarif_schema_catalog_locations_and_fingerprints(self) -> None:
        project = load_project(CASE1)
        audit = run_audit(project)
        payload = sarif_dict(audit, project=project, repo_root=ROOT)
        self.assertEqual(payload["$schema"], "https://json.schemastore.org/sarif-2.1.0.json")
        self.assertEqual(payload["version"], "2.1.0")
        driver = payload["runs"][0]["tool"]["driver"]
        self.assertEqual(driver["name"], "jlc-guard")
        self.assertEqual(driver["version"], __version__)
        self.assertEqual(len(driver["rules"]), 20)
        self.assertTrue(all({"hardware", "eda", "jlceda"}.issubset(rule["properties"]["tags"]) for rule in driver["rules"]))
        results = payload["runs"][0]["results"]
        self.assertEqual(len(results), len(audit.findings))
        for item in results:
            location = item["locations"][0]["physicalLocation"]
            uri = location["artifactLocation"]["uri"]
            self.assertNotIn("\\", uri)
            self.assertFalse(uri.startswith("/"))
            self.assertFalse(uri == ".." or uri.startswith("../"))
            self.assertGreaterEqual(location["region"]["startLine"], 1)
            self.assertRegex(item["partialFingerprints"]["jlcGuardFindingHash/v1"], r"^[0-9a-f]{64}$")
        again = sarif_dict(audit, project=project, repo_root=ROOT)
        self.assertEqual(
            [x["partialFingerprints"] for x in results],
            [x["partialFingerprints"] for x in again["runs"][0]["results"]],
        )

    def test_sarif_finds_exact_esch2_and_epcb2_lines_and_avoids_dir_uri(self) -> None:
        project = load_project(CASE1)
        audit = run_audit(project)
        payload = sarif_dict(audit, project=project, repo_root=ROOT)
        by_rule = {item["ruleId"]: item for item in payload["runs"][0]["results"]}
        bom_loc = by_rule["JLC-BOM-001"]["locations"][0]["physicalLocation"]
        dfm_loc = by_rule["JLC-DFM-001"]["locations"][0]["physicalLocation"]
        self.assertIn(".esch2", bom_loc["artifactLocation"]["uri"])
        self.assertIn(".epcb2", dfm_loc["artifactLocation"]["uri"])
        # Must pinpoint actual JSON records (> line 2), not DOCHEAD header lines
        self.assertGreater(bom_loc["region"]["startLine"], 2)
        self.assertGreater(dfm_loc["region"]["startLine"], 2)

        with tempfile.TemporaryDirectory() as directory:
            proj_dir = Path(directory) / "empty_proj"
            proj_dir.mkdir()
            (proj_dir / "Board.eprj3").write_text("{}", encoding="utf-8")
            synthetic_proj = ProjectData("Board", str(proj_dir), "eprj3")
            synthetic_audit = AuditResult(
                project_name="Board",
                source_path=str(proj_dir),
                source_format="eprj3",
                score=85,
                passed=False,
                summary={"critical": 1, "warning": 0, "info": 0},
                findings=[
                    Finding("JLC-ERC-003", "critical", "ERC", "未放置", "U9 未放置", "U9", "更新 PCB"),
                ],
                metrics={},
            )
            out = sarif_dict(synthetic_audit, project=synthetic_proj, repo_root=Path(directory))
            uri = out["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
            self.assertTrue(uri.endswith("Board.eprj3"))


class TestV06BaselineAndComments(unittest.TestCase):
    def test_json_and_project_baselines_track_suppressed_new_and_resolved(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            baseline_path = Path(directory) / ".jlc-guard-baseline.json"
            original = run_audit(load_project(CASE1))
            save_baseline(original, baseline_path)
            incremental = run_audit(load_project(CASE1), baseline_path=baseline_path)
            self.assertTrue(incremental.passed)
            self.assertEqual(len(incremental.findings), 0)
            self.assertEqual(incremental.metrics["baseline_suppressed_count"], len(original.findings))
            self.assertEqual(incremental.metrics["baseline_resolved_count"], 0)
            md = _format_audit_markdown(incremental.to_dict())
            self.assertNotRegex(md, r"\n- Baseline：[^\n]+\n\n- ")

        old = run_audit(load_project(CASE2_V1))
        new = run_audit(load_project(CASE2_V2))
        filtered = apply_baseline(new, [finding.to_dict() for finding in old.findings], baseline_path=CASE2_V1)
        self.assertIn("baseline_suppressed_findings", filtered.metrics)
        self.assertIn("baseline_resolved_findings", filtered.metrics)
        self.assertEqual(filtered.metrics["baseline_resolved_count"], len(filtered.metrics["baseline_resolved_findings"]))

    def test_cli_missing_baseline_exits_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "nonexistent-baseline.json"
            self.assertEqual(main(["audit", str(CASE1), "--baseline", str(missing)]), 1)
            corrupt = Path(directory) / "corrupt.json"
            corrupt.write_text("{not-json", encoding="utf-8")
            self.assertEqual(main(["audit", str(CASE1), "--baseline", str(corrupt)]), 1)

    def test_pr_comment_markdown_json_and_fail_switch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            markdown = Path(directory) / "comment.md"
            code = main(["pr-comment", str(CASE1), "--format", "md", "--output", str(markdown)])
            self.assertEqual(code, 0)
            text = markdown.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("<!-- jlc-guard-pr-comment -->"))
            self.assertIn("语义级硬件 Diff", text)
            self.assertIn("新增问题清单", text)
            self.assertIn("已修复问题", text)
            self.assertIn("存量抑制与已豁免问题", text)
            payload_path = Path(directory) / "comment.json"
            self.assertEqual(main(["pr-comment", str(CASE1), "--format", "json", "--output", str(payload_path)]), 0)
            payload = json.loads(payload_path.read_text(encoding="utf-8"))
            self.assertIn("kpis", payload)
            self.assertEqual(main(["pr-comment", str(CASE1), "--strict", "--fail-on-findings"]), 2)

    def test_pr_comment_preserves_true_board_score_and_escapes_markdown(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            md_path = Path(directory) / "same.md"
            json_path = Path(directory) / "same.json"
            self.assertEqual(main(["pr-comment", str(CASE1), "--baseline", str(CASE1), "--output", str(md_path)]), 0)
            self.assertEqual(main(["pr-comment", str(CASE1), "--baseline", str(CASE1), "--format", "json", "--output", str(json_path)]), 0)
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertTrue(payload["passed"])
            self.assertEqual(payload["kpis"]["new_issues"], 0)
            self.assertEqual(payload["before_score"], 0)
            self.assertEqual(payload["after_score"], 0)
            self.assertIn("0 → 0 / 100", md_path.read_text(encoding="utf-8"))

        tricky = AuditResult(
            project_name="EscTest",
            source_path="EscTest",
            source_format="eprj3",
            score=85,
            passed=False,
            summary={"critical": 1, "warning": 0, "info": 0},
            findings=[
                Finding("JLC-ERC-002", "critical", "ERC", "标题|含竖线", "第一行\n第二行|竖线", "NET:A|B", "建议\n检查|连线"),
            ],
            metrics={},
        )
        rendered = render_pr_comment(tricky, output_format="md")
        self.assertIn("NET:A\\|B", rendered)
        self.assertIn("第一行<br>第二行\\|竖线", rendered)
        self.assertIn("建议<br>检查\\|连线", rendered)


class TestV06PreCommitAndMcp(unittest.TestCase):
    def test_precommit_resolution_dedup_auto_baseline_and_install_hook(self) -> None:
        nested = CASE1 / "pcb" / "PCB1.epcb2"
        self.assertEqual(resolve_projects([nested, nested], ROOT), [CASE1.resolve()])
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory) / "repo"
            shutil.copytree(CASE1, repo / CASE1.name)
            baseline = repo / CASE1.name / ".jlc-guard-baseline.json"
            save_baseline(run_audit(load_project(repo / CASE1.name)), baseline)
            code, reports = run_pre_commit([repo / CASE1.name / "pcb" / "PCB1.epcb2"], repo_root=repo)
            self.assertEqual(code, 0)
            self.assertEqual(len(reports), 1)
            self.assertEqual(reports[0]["new_findings"], 0)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            hook = install_hook(repo, strict=True)
            self.assertTrue(hook.is_file())
            self.assertIn("python -m jlc_guard pre-commit --staged --strict", hook.read_text(encoding="utf-8"))

    def test_staged_mode_in_real_git_repo(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory) / "repo"
            shutil.copytree(CASE1, repo / CASE1.name)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            code, reports = run_pre_commit(staged=True, repo_root=repo)
            self.assertEqual(code, 2)
            self.assertEqual(len(reports), 1)
            self.assertFalse(reports[0]["passed"])

    def test_mcp_sarif_and_baseline_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            baseline = Path(directory) / "baseline.json"
            save_baseline(run_audit(load_project(CASE1)), baseline)
            response = _handle_tool_call(
                "jlc_audit",
                {"project_path": str(CASE1), "format": "sarif", "baseline_path": str(baseline)},
            )
            text = response["content"][0]["text"]
            payload = json.loads(text)
            self.assertEqual(payload["version"], "2.1.0")
            self.assertEqual(payload["runs"][0]["results"], [])

    def test_action_and_hook_manifests_are_structural(self) -> None:
        action = (ROOT / "action.yml").read_text(encoding="utf-8")
        for key in (
            "project-path",
            "baseline-path",
            "base-ref",
            "upload-sarif",
            "comment-pr",
            "fail-on-findings",
            "score:",
            "sarif-path:",
            "${{ github.action_path }}",
            "actions/setup-python@v7",
            "err.status === 403",
            "tomli",
        ):
            self.assertIn(key, action)
        pr_wf = (ROOT / ".github" / "workflows" / "jlc-guard-pr-review.yml").read_text(encoding="utf-8")
        self.assertIn("actions/checkout@v7", pr_wf)
        self.assertIn("BASE_REF: ${{ github.base_ref }}", pr_wf)
        self.assertNotIn("origin/${{ github.base_ref }}", pr_wf)
        hook = (ROOT / ".pre-commit-hooks.yaml").read_text(encoding="utf-8")
        self.assertIn("id: jlc-guard-audit", hook)
        self.assertIn("entry: jlc-guard pre-commit", hook)
        self.assertIn("language: python", hook)
        self.assertIn("\\.epcb2", hook)


if __name__ == "__main__":
    unittest.main()
