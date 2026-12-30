"""Unit and integration tests for v0.7 visual PCB SVG board, V1->V2 overlay diff, and drag-and-drop workbench."""

from __future__ import annotations

import base64
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from jlc_guard.cli import main
from jlc_guard.diff_engine import diff_projects
from jlc_guard.models import Component, Finding, NetConnection, ProjectData, Track
from jlc_guard.parser import load_project
from jlc_guard.pcb_svg import build_overlay_scene, build_pcb_scene, resolve_finding_locator, safe_json_for_script
from jlc_guard.report_html import render_audit_html, render_diff_html
from jlc_guard.rules import run_audit
from jlc_guard.web_viewer import UploadError, create_workbench_server, handle_api_audit, render_workbench_html

CASE1 = ROOT / "examples" / "case1_esp32_iot_defects"
CASE2_V1 = ROOT / "examples" / "case2_power_buck_v1"
CASE2_V2 = ROOT / "examples" / "case2_power_buck_v2"
CASE3_EPRO = ROOT / "examples" / "case3_sensor_clean.epro"
REAL = ROOT / "tests" / "fixtures" / "real"


def _encode_directory(directory: Path) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for item in sorted(directory.rglob("*")):
        if item.is_file() and ".git" not in item.parts:
            rel = item.relative_to(directory.parent).as_posix()
            out.append({"path": rel, "content_b64": base64.b64encode(item.read_bytes()).decode("ascii")})
    return out


class TestV07PcbSvgAndLocators(unittest.TestCase):
    def test_real_boards_build_valid_svg_scenes(self) -> None:
        for name, expect_arcs in (
            ("LED-Board", False),
            ("eprj3-example", False),
            ("esphome_weather.epro2", True),
            ("Daaga1.3V.epro", True),
        ):
            with self.subTest(board=name):
                proj = load_project(REAL / name)
                audit = run_audit(proj)
                scene = build_pcb_scene(proj, audit)
                self.assertTrue(scene["has_pcb"])
                self.assertGreater(scene["viewbox"]["w"], 0)
                self.assertGreater(scene["viewbox"]["h"], 0)
                self.assertGreater(scene["viewbox"]["board_w_mm"], 0)
                self.assertEqual(len(scene["locators"]), len(audit.findings))
                if expect_arcs:
                    self.assertTrue(any("A" in seg["d"] for seg in scene["outlines"]))

    def test_finding_locators_cover_tracks_vias_pads_silk_diff_pairs_and_crystals(self) -> None:
        proj = load_project(CASE1)
        audit = run_audit(proj)
        scene = build_pcb_scene(proj, audit)
        by_rule: dict[str, list[dict]] = {}
        for loc in scene["locators"]:
            by_rule.setdefault(loc["rule_id"], []).append(loc)

        # Tracks & vias on PCB must be directly locatable
        self.assertTrue(any(loc["locatable"] and loc["pids"] for loc in by_rule["JLC-DFM-001"]))
        self.assertTrue(any(loc["locatable"] and loc["pids"] for loc in by_rule["JLC-DFM-003"]))
        self.assertTrue(any(loc["locatable"] and loc["pids"] for loc in by_rule["JLC-DFM-004"]))
        self.assertTrue(any(loc["locatable"] and loc["silk_ids"] for loc in by_rule["JLC-DFM-005"]))
        self.assertTrue(any(loc["locatable"] and len(loc["pids"]) >= 2 for loc in by_rule["JLC-DFM-006"]))
        self.assertTrue(any(loc["locatable"] and loc["highlight_outline"] for loc in by_rule["JLC-DFM-008"]))

        # Crystal proximity locator carries measurement pair
        syn = ProjectData("cry", ".", "eprj3", has_pcb=True)
        syn.components = [
            Component("Y1", "16MHz", has_pcb_pos=True, pcb_x=0, pcb_y=0),
            Component("C1", "18pF", has_pcb_pos=True, pcb_x=500, pcb_y=0),
        ]
        syn.nets["OSC_IN"] = [NetConnection("OSC_IN", "Y1", "1"), NetConnection("OSC_IN", "C1", "1")]
        syn.nets["GND"] = [NetConnection("GND", "C1", "2")]
        syn.tracks = [
            Track("dp1", "USB_DP", 1, 6, 100, start_x=0, start_y=0, end_x=100, end_y=0, has_geometry=True),
            Track("dm1", "USB_DM", 1, 6, 200, start_x=0, start_y=20, end_x=200, end_y=20, has_geometry=True),
        ]
        cry_finding = Finding("JLC-SIPI-004", "warning", "SI/PI", "晶振过远", "距离超限", "Y1/C1", "靠近", {"crystal": "Y1", "designator": "C1"})
        pair_finding = Finding("JLC-SIPI-003", "warning", "SI/PI", "差分超差", "长度差超限", "USB_DP/USB_DM", "等长", {"positive": "USB_DP", "negative": "USB_DM"})
        loc_cry = resolve_finding_locator(cry_finding, syn)
        loc_pair = resolve_finding_locator(pair_finding, syn)
        self.assertTrue(loc_cry["locatable"])
        self.assertEqual(loc_cry["measure_pair"], ["Y1", "C1"])
        self.assertTrue(loc_pair["locatable"])
        self.assertEqual(loc_pair["nets"], ["USB_DP", "USB_DM"])

    def test_safe_json_escapes_script_breakout(self) -> None:
        encoded = safe_json_for_script({"msg": "<!--<script></script><img src=x onerror=alert(1)>"})
        self.assertNotIn("</script>", encoded)
        self.assertNotIn("<!--", encoded)
        self.assertIn("<\\/script>", encoded)
        self.assertIn("<\\!--", encoded)


class TestV07OverlayDiffAndReports(unittest.TestCase):
    def test_v1_v2_overlay_classifies_added_removed_modified_and_unchanged(self) -> None:
        v1 = load_project(CASE2_V1)
        v2 = load_project(CASE2_V2)
        diff = diff_projects(v1, v2)
        overlay = build_overlay_scene(v1, v2, diff=diff)

        self.assertEqual(overlay["mode"], "overlay")
        self.assertGreater(overlay["diff_stats"]["added"], 0)
        self.assertGreater(overlay["diff_stats"]["modified"], 0)
        self.assertGreater(overlay["diff_stats"]["unchanged"], 0)

        track_statuses = {(t["id"], t["status"]) for t in overlay["tracks"]}
        self.assertIn(("t1", "modified"), track_statuses)
        self.assertIn(("t1", "modified_old"), track_statuses)
        via_statuses = {(v["id"], v["status"]) for v in overlay["vias"]}
        self.assertIn(("v1", "modified"), via_statuses)
        self.assertIn(("v2", "added"), via_statuses)
        comp_statuses = {c["des"]: c["status"] for c in overlay["components"]}
        self.assertEqual(comp_statuses.get("C2"), "added")

        html_doc = render_diff_html(v1, v2, diff)
        self.assertIn("V1 → V2 叠加对比看板", html_doc)
        self.assertIn("jlc-pcb-scenes", html_doc)
        self.assertIn("新增标绿", render_workbench_html())

    def test_cli_audit_diff_and_viewer_html_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            audit_html = tmp_dir / "audit.html"
            diff_html = tmp_dir / "diff.html"
            viewer_html = tmp_dir / "viewer.html"

            self.assertEqual(main(["audit", str(CASE1), "--format", "html", "--output", str(audit_html)]), 2)
            a_text = audit_html.read_text(encoding="utf-8")
            self.assertIn('id="pcb-viewer-root"', a_text)
            self.assertIn("focusFindingRow(", a_text)
            self.assertIn("🎯 定位", a_text)

            self.assertEqual(main(["diff", str(CASE2_V1), str(CASE2_V2), "--format", "html", "--output", str(diff_html)]), 0)
            d_text = diff_html.read_text(encoding="utf-8")
            self.assertIn('id="pcb-viewer-root"', d_text)
            self.assertIn('"mode":"overlay"', d_text)

            self.assertEqual(main(["viewer", "--output", str(viewer_html)]), 0)
            v_text = viewer_html.read_text(encoding="utf-8")
            self.assertIn("SERVER_MODE = false", v_text)
            self.assertIn("parseClientPcbText", v_text)

    def test_audit_html_with_baseline_project_includes_both_tabs(self) -> None:
        v1 = load_project(CASE2_V1)
        v2 = load_project(CASE2_V2)
        audit = run_audit(v2)
        doc = render_audit_html(audit, project=v2, baseline_project=v1, diff=diff_projects(v1, v2))
        self.assertIn('data-scene-tab="audit"', doc)
        self.assertIn('data-scene-tab="overlay"', doc)


class TestV07WebWorkbenchServer(unittest.TestCase):
    def test_workbench_http_api_audit_diff_and_path_traversal_guard(self) -> None:
        # Direct unit check for path traversal rejection
        with self.assertRaises(UploadError):
            handle_api_audit({"files": [{"path": "../escape.epcb2", "content_b64": base64.b64encode(b"{}").decode()}]})

        server = create_workbench_server(host="127.0.0.1", port=0)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            # 1. GET / and /api/health
            with opener.open(f"http://127.0.0.1:{port}/", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                page = resp.read().decode("utf-8")
                self.assertIn("jlc-guard 可视化 PCB 审查工作台", page)
                self.assertIn('id="health-badge"', page)
                self.assertIn("this.legendEl", page)
                self.assertIn("</span>删除", page)
                self.assertIn("inFlight", page)
                self.assertIn("white-space: nowrap", page)
            with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=5) as resp:
                health = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(health["ok"])
                self.assertEqual(health["rules"], 20)

            # 2. POST /api/audit with .epro archive
            epro_payload = {
                "files": [{"path": CASE3_EPRO.name, "content_b64": base64.b64encode(CASE3_EPRO.read_bytes()).decode("ascii")}],
                "profile": "standard",
                "strict": True,
            }
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/audit",
                data=json.dumps(epro_payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with opener.open(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(data["ok"])
                self.assertEqual(data["audit"]["score"], 100)
                self.assertTrue(data["scene"]["has_pcb"])

            # 3. POST /api/diff with multi-file .eprj3 V1 and V2 folders
            diff_payload = {
                "old_files": _encode_directory(CASE2_V1),
                "new_files": _encode_directory(CASE2_V2),
                "profile": "standard",
            }
            req_diff = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/diff",
                data=json.dumps(diff_payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with opener.open(req_diff, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(data["ok"])
                self.assertEqual(data["old_score"], 75)
                self.assertEqual(data["new_score"], 100)
                self.assertGreater(data["overlay_scene"]["diff_stats"]["added"], 0)
                self.assertGreater(data["overlay_scene"]["diff_stats"]["modified"], 0)

            # 4. POST /api/audit rejects path traversal with 400
            bad_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/audit",
                data=json.dumps({"files": [{"path": "../../bad.epcb2", "content_b64": "e30="}]}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                opener.open(bad_req, timeout=5)
            self.assertEqual(ctx.exception.code, 400)

            # 5. Cross-origin POST & DNS-rebinding Host header rejected with 403; same-origin allowed
            csrf_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/audit",
                data=json.dumps(epro_payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                opener.open(csrf_req, timeout=5)
            self.assertEqual(ctx.exception.code, 403)

            rebind_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/health",
                headers={"Host": f"evil.example:{port}"},
                method="GET",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                opener.open(rebind_req, timeout=5)
            self.assertEqual(ctx.exception.code, 403)

            same_origin_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/audit",
                data=json.dumps(epro_payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"},
                method="POST",
            )
            with opener.open(same_origin_req, timeout=10) as resp:
                self.assertEqual(resp.status, 200)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
