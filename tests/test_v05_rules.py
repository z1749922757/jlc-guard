"""Acceptance tests for the twenty deterministic rules and project configuration."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from jlc_guard.cli import _format_audit_markdown
from jlc_guard.config import ConfigError, load_config
from jlc_guard.fix_planner import generate_fix_plan, render_apply_report_markdown, render_fix_plan_markdown
from jlc_guard.geometry import segment_distance
from jlc_guard.mcp_server import TOOLS, handle_request
from jlc_guard.models import BoardOutlineSegment, Component, NetConnection, Pad, ProjectData, Track, Via
from jlc_guard.parser import load_project
from jlc_guard.report_html import render_audit_html
from jlc_guard.rules import RULE_CATALOG, _parse_capacitance_nf, ipc2221_min_width_mil, run_audit

REAL = ROOT / "tests" / "fixtures" / "real"
CLEAN = ROOT / "examples" / "case3_sensor_clean"


def line(name: str, net: str, height: float = 0, layer: int = 1) -> Track:
    return Track(name, net, layer, 6, 100, start_y=height, end_y=height, end_x=100, has_geometry=True)


def connect(project: ProjectData, net: str, *designators: str) -> None:
    project.nets[net] = [NetConnection(net, designator, "1") for designator in designators]


class ProjectTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.config = self.directory / "jlc-guard.toml"
        self.project = ProjectData("board", str(self.directory), "eprj3")

    def check_rule(self, rule_id: str, triggered: bool) -> None:
        result = run_audit(self.project, strict=True)
        matches = [item for item in result.findings if item.rule_id == rule_id]
        self.assertEqual(bool(matches), triggered, (rule_id, result.findings))
        for item in matches:
            self.assertEqual(item.category, RULE_CATALOG[rule_id]["category"])
            self.assertEqual(item.severity, RULE_CATALOG[rule_id]["severity"])


class TestRuleCases(ProjectTest):
    def test_bom_001(self) -> None:
        part = Component("R1", "10k", "0603", "C1234")
        self.project.components = [part, Component("TP1"), Component("R2", dnp=True)]
        self.check_rule("JLC-BOM-001", False)
        part.lcsc_part = ""
        self.check_rule("JLC-BOM-001", True)

    def test_bom_002(self) -> None:
        part = Component("R1", "10k", "0603", "C1234")
        self.project.components = [part]
        self.check_rule("JLC-BOM-002", False)
        part.lcsc_part = "C123"
        self.check_rule("JLC-BOM-002", True)

    def test_bom_003(self) -> None:
        part = Component("R1", "10k", "0603", "C1234")
        self.project.components = [part]
        self.check_rule("JLC-BOM-003", False)
        part.footprint = ""
        self.check_rule("JLC-BOM-003", True)

    def test_erc_001(self) -> None:
        self.project.sch_designators_by_group = {"main": [("U1", "LM358.1"), ("U1", "LM358.2")]}
        self.check_rule("JLC-ERC-001", False)
        self.project.sch_designators_by_group["main"].append(("U1", "LM358.1"))
        self.check_rule("JLC-ERC-001", True)

    def test_erc_002(self) -> None:
        connect(self.project, "IO", "R1", "U1")
        connect(self.project, "NC1", "L1")
        self.check_rule("JLC-ERC-002", False)
        connect(self.project, "IO", "R1", "R1")
        self.check_rule("JLC-ERC-002", True)

    def test_erc_003(self) -> None:
        self.project.has_schematic = self.project.has_pcb = True
        self.project.sch_designators = self.project.pcb_designators = ["R1"]
        self.check_rule("JLC-ERC-003", False)
        self.project.unplaced_components.append("R2")
        self.check_rule("JLC-ERC-003", True)

    def test_dfm_001(self) -> None:
        trace = Track("wire", "DATA", width_mil=5)
        self.project.tracks = [trace]
        self.check_rule("JLC-DFM-001", False)
        trace.width_mil = 4.9
        self.check_rule("JLC-DFM-001", True)

    def test_dfm_002(self) -> None:
        trace = Track("wire", "VIN", width_mil=12, is_power=True)
        self.project.tracks = [trace]
        self.check_rule("JLC-DFM-002", False)
        trace.width_mil = 11.9
        self.check_rule("JLC-DFM-002", True)

    def test_dfm_003(self) -> None:
        via = Via("via", "SIG", drill_mil=11.81)
        self.project.vias = [via]
        self.check_rule("JLC-DFM-003", False)
        via.drill_mil = 11.8
        self.check_rule("JLC-DFM-003", True)

    def test_dfm_004(self) -> None:
        via = Via("via", "SIG", diameter_mil=19.69, drill_mil=11.81)
        self.project.vias = [via]
        self.check_rule("JLC-DFM-004", False)
        via.drill_mil = 12
        self.check_rule("JLC-DFM-004", True)
        via.diameter_mil = 25
        self.config.write_text("[rules]\nmin_via_diameter_mil = 30", encoding="utf-8")
        self.check_rule("JLC-DFM-004", True)

    def test_via_fix_plan_respects_profile_and_existing_diameter(self) -> None:
        for profile, drill, diameter, expected in (
            ("high_precision", 7.87, 14.0, 15.75),
            ("high_precision", 0.0, 14.0, 15.75),
            ("high_precision", 0.0, 0.0, 15.75),
            ("high_precision", 0.0, 18.0, 18.0),
            ("standard", 12.0, 16.0, 24.0),
        ):
            with self.subTest(profile=profile, drill=drill, diameter=diameter):
                self.project.vias = [Via("via", "SIG", drill_mil=drill, diameter_mil=diameter)]
                plan = generate_fix_plan(run_audit(self.project, profile=profile))
                self.assertTrue(plan["actions"])
                for action in plan["actions"]:
                    self.assertIn(f"diameter: {expected} }}", action["easyeda_js"])

    def test_dfm_005(self) -> None:
        self.project.silkscreen_on_pad_count = 0
        self.check_rule("JLC-DFM-005", False)
        self.project.silkscreen_on_pad_count = 1
        self.check_rule("JLC-DFM-005", True)

    def test_dfm_006(self) -> None:
        self.project.tracks = [line("first", "A"), line("second", "B", 11), line("via", "C", 0, 2),
                               line("branch", "A"), line("empty", ""), Track("missing", "D")]
        self.check_rule("JLC-DFM-006", False)
        self.project.tracks[1] = line("second", "B", 10.9)
        self.check_rule("JLC-DFM-006", True)
        self.assertAlmostEqual(run_audit(self.project).findings[0].evidence["clearance_mil"], 4.9)

    def test_dfm_007(self) -> None:
        self.project.tracks = [line("wire", "DATA")]
        pad = Pad("pad", "GND", center_x=50, center_y=18, width_mil=20, height_mil=20, pad_type="CIRCLE")
        self.project.pads = [pad]
        self.check_rule("JLC-DFM-007", False)
        pad.center_y = 17.9
        self.check_rule("JLC-DFM-007", True)
        pad.layer_id = 2
        self.check_rule("JLC-DFM-007", False)
        pad.hole_width_mil = 4
        self.check_rule("JLC-DFM-007", True)
        pad.layer_id, pad.hole_width_mil = 11, 0
        self.check_rule("JLC-DFM-007", True)
        pad.net_name = "DATA"
        self.check_rule("JLC-DFM-007", False)

    def test_dfm_008(self) -> None:
        self.project.has_pcb = True
        self.check_rule("JLC-DFM-008", False)
        self.project.tracks.append(line("signal", "A"))
        self.check_rule("JLC-DFM-008", True)
        self.project.design_rules.board_width_mm = self.project.design_rules.board_height_mm = 10
        self.check_rule("JLC-DFM-008", False)
        self.project.board_outline_segments = [BoardOutlineSegment(0, 0, 100, 0), BoardOutlineSegment(100, 0, 50, 60)]
        self.check_rule("JLC-DFM-008", True)
        self.project.board_outline_segments.insert(0, BoardOutlineSegment(0, 2, 50, 60))
        self.check_rule("JLC-DFM-008", False)
        self.project.board_outline_segments[0].start_y = 2.01
        self.check_rule("JLC-DFM-008", True)
        self.project.board_outline_segments = [BoardOutlineSegment(0, 0, 100, 0), BoardOutlineSegment(0, 0, 100, 0)]
        self.check_rule("JLC-DFM-008", True)
        self.project.board_outline_segments[0].sweep_deg = 180
        self.check_rule("JLC-DFM-008", False)

    def test_outline_does_not_snap_to_interior_vertex(self) -> None:
        self.project.has_pcb = True
        self.project.board_outline_segments = [
            BoardOutlineSegment(-50, 0, 0, 0), BoardOutlineSegment(0, 0, 100, 0),
            BoardOutlineSegment(100, 0, 50, 60), BoardOutlineSegment(50, 60, 0, 1),
        ]
        self.check_rule("JLC-DFM-008", True)
        self.project.board_outline_segments.pop(0)
        self.check_rule("JLC-DFM-008", False)

    def test_dfm_009(self) -> None:
        self.config.write_text('[net_classes.power]\npatterns=["*5V*", "VBUS"]\nmin_width_mil=15', encoding="utf-8")
        self.project.tracks = [Track("a1", "aux_5v_sw", width_mil=15), Track("a2", "DATA")]
        self.check_rule("JLC-DFM-009", False)
        self.project.tracks[0].width_mil = 14
        self.check_rule("JLC-DFM-009", True)

    def test_sipi_001(self) -> None:
        self.project.components = [Component("U1"), Component("C1", "100nF")]
        connect(self.project, "VCC", "C1", "U1")
        connect(self.project, "GND", "C1", "U1")
        self.check_rule("JLC-SIPI-001", False)
        self.project.components[1].value = "10pF"
        self.check_rule("JLC-SIPI-001", True)
        # Prefixed small caps must still be parsed as < 10nF and trigger JLC-SIPI-001
        for small_val in ("50V 10pF", "NP0 22pF", "C0402 10pF", "X7R 4.7nF", "220"):
            with self.subTest(value=small_val):
                self.project.components[1].value = small_val
                self.check_rule("JLC-SIPI-001", True)
        # Valid prefixed, RKM, and EIA-3 decoupling caps must satisfy JLC-SIPI-001
        for valid_val in ("X7R 100nF", "16V 0.1uF", "4u7", "104"):
            with self.subTest(value=valid_val):
                self.project.components[1].value = valid_val
                self.check_rule("JLC-SIPI-001", False)
        self.assertAlmostEqual(_parse_capacitance_nf("50V 10pF"), 0.01)
        self.assertAlmostEqual(_parse_capacitance_nf("NP0 22pF"), 0.022)
        self.assertAlmostEqual(_parse_capacitance_nf("4u7"), 4700.0)
        self.assertAlmostEqual(_parse_capacitance_nf("104"), 100.0)

    def test_sipi_002(self) -> None:
        self.config.write_text('[net_classes.signal]\npatterns=["SIG"]\ncurrent_a=1.0', encoding="utf-8")
        self.project.tracks = [Track("wire", "SIG", width_mil=12)]
        self.check_rule("JLC-SIPI-002", False)
        self.project.tracks[0].layer = 15
        self.check_rule("JLC-SIPI-002", True)

    def test_sipi_003(self) -> None:
        self.project.tracks = [Track("one", "USB_DP", length_mil=90), Track("two", "USB_DP", length_mil=60),
                               Track("three", "USB_DM", length_mil=100), Track("alone", "OTHER_P", length_mil=200)]
        self.check_rule("JLC-SIPI-003", False)
        self.project.tracks[2].length_mil = 99
        self.check_rule("JLC-SIPI-003", True)

    def test_diff_pairs_ignore_empty_bases_and_power_rails(self) -> None:
        for base in ("", "_", "3V3", "VBUS", "BAT", "D", "USB", "CAN"):
            self.project.tracks.extend([Track(base + "+", base + "+", length_mil=100),
                                        Track(base + "-", base + "-", length_mil=200)])
        result = run_audit(self.project)
        targets = {item.target for item in result.findings if item.rule_id == "JLC-SIPI-003"}
        self.assertEqual(targets, {"D+/D-", "USB+/USB-", "CAN+/CAN-"})

    def test_sipi_004(self) -> None:
        crystal = Component("Y1", "16MHz", has_pcb_pos=True)
        capacitor = Component("C1", "18pF", pcb_x=310, has_pcb_pos=True)
        controller = Component("U1", pcb_y=590, has_pcb_pos=True)
        self.project.components = [crystal, capacitor, controller]
        connect(self.project, "OSC_IN", "Y1", "U1", "C1")
        connect(self.project, "GND", "Y1", "C1")
        self.check_rule("JLC-SIPI-004", False)
        capacitor.pcb_x, controller.pcb_y = 320, 600
        self.check_rule("JLC-SIPI-004", True)
        distances = [item.evidence["distance_mm"] for item in run_audit(self.project).findings if item.rule_id == "JLC-SIPI-004"]
        self.assertEqual([round(value, 3) for value in distances], [8.128, 15.24])
        self.config.write_text('max_crystal_cap_distance_mm=9\nmax_crystal_ic_distance_mm=16', encoding="utf-8")
        self.check_rule("JLC-SIPI-004", False)

    def test_crystal_detection_excludes_ics_connectors_and_bare_frequencies(self) -> None:
        unknown = Component("A1", "20MHz", has_pcb_pos=True)
        self.project.components = [
            Component("U1", "ESP32-S3 240MHz", category="mcu", has_pcb_pos=True),
            Component("U2", "TPS5430 500kHz", category="regulator", has_pcb_pos=True),
            Component("X1", category="connector", has_pcb_pos=True),
            unknown, Component("R1", "XTAL bias", has_pcb_pos=True),
            Component("C1", "18pF", pcb_x=500, has_pcb_pos=True),
        ]
        connect(self.project, "SIG", "U1", "U2", "X1", "A1", "R1", "C1")
        connect(self.project, "GND", "C1", "U1")
        self.check_rule("JLC-SIPI-004", False)
        unknown.value = "20MHz crystal"
        self.check_rule("JLC-SIPI-004", True)

    def test_qua_001(self) -> None:
        self.project.components = [Component("R1", "10k", "R0603", "C1234")]
        self.check_rule("JLC-QUA-001", False)
        self.project.components[0].value = "  "
        self.check_rule("JLC-QUA-001", True)


class TestAuditPolicy(ProjectTest):
    def test_profiles_precedence_and_no_mutation(self) -> None:
        self.project.tracks = [Track("thin", "SIG", width_mil=4)]
        self.assertFalse(run_audit(self.project).passed)
        self.config.write_text('profile="high_precision"\n[design_rules]\nmin_clearance_mil=7.1', encoding="utf-8")
        self.assertTrue(run_audit(self.project).passed)
        self.assertFalse(run_audit(self.project, profile="standard").passed)
        self.assertEqual(self.project.design_rules.min_track_width_mil, 5.0)
        self.assertEqual(self.project.design_rules.min_clearance_mil, 5.0)
        config = load_config(self.directory)
        self.assertEqual(config.design_rules.min_clearance_mil, 7.1)
        self.assertEqual(config.design_rules.min_via_drill_mil, 7.87)
        self.assertEqual(config.design_rules.min_via_diameter_mil, 15.75)
        self.assertEqual(config.design_rules.min_power_track_width_mil, 10)
        override = self.directory / "override.toml"
        override.write_text('[rules]\nmin_track_width_mil=4', encoding="utf-8")
        result = run_audit(self.project, profile="standard", config_path=override)
        self.assertTrue(result.passed)
        self.assertEqual(result.metrics["config_path"], str(override.resolve()))
        self.assertEqual(result.metrics["profile"], "standard")

    def test_bad_config(self) -> None:
        with self.assertRaises(ConfigError):
            run_audit(self.project, config_path=self.config)
        for text in ('profile="invalid"', "temp_rise_c=0", "copper_oz=nan", "[net_classes.data]\npatterns=3",
                     '[[waivers]]\ntarget="R1"', '[[diff_pairs]]\npositive="P"', "min_width_mill=6", "[broken"):
            with self.subTest(text=text), self.assertRaises(ConfigError):
                self.config.write_text(text, encoding="utf-8")
                run_audit(self.project)

    def test_sample_config_and_globs(self) -> None:
        config = load_config(config_path=ROOT / "examples" / "jlc-guard.example.toml")
        policy = config.net_classes["usb_power"]
        self.assertTrue(policy.matches("Aux5v_OUT"))
        self.assertTrue(policy.matches("vBuS"))
        self.assertFalse(policy.matches("12V"))
        self.assertEqual(config.net_currents["vbus"], 1.5)
        self.assertEqual(config.diff_pairs[0].max_skew_mil, 25)

    def test_waiver_rejects_unknown_rule_id(self) -> None:
        self.config.write_text('[[waivers]]\nrule_id="JLC-B0M-001"', encoding="utf-8")
        with self.assertRaisesRegex(ConfigError, "JLC-B0M-001"):
            load_config(self.directory)

    def test_waiver_target_glob_is_case_insensitive(self) -> None:
        self.config.write_text('[[waivers]]\nrule_id="*"\ntarget="j_debug*"', encoding="utf-8")
        self.project.components = [Component("J_DEBUG1", "Debug", "HEADER"), Component("J1", "IO", "HEADER")]
        result = run_audit(self.project)
        self.assertEqual([item.target for item in result.findings], ["J1"])
        self.assertEqual([item["target"] for item in result.metrics["waived_findings"]], ["J_DEBUG1"])

    def test_component_ignore_mixed_delimiters(self) -> None:
        ignore = "  jlc-bom-001; JLC-QUA-001\tJLC-BOM-003,; "
        self.project.components = [Component("R1", attributes={"jlc_guard_ignore": ignore})]
        result = run_audit(self.project, strict=True)
        self.assertFalse(result.findings)
        self.assertEqual({item["rule_id"] for item in result.metrics["waived_findings"]},
                         {"JLC-BOM-001", "JLC-QUA-001", "JLC-BOM-003"})

    def test_markdown_without_settings_keeps_bullets_together(self) -> None:
        audit = run_audit(self.project)
        audit.metrics.pop("profile")
        plan = generate_fix_plan(audit)
        for markdown in (_format_audit_markdown(audit.to_dict()), render_fix_plan_markdown(plan),
                         render_apply_report_markdown(plan, {})):
            with self.subTest(title=markdown.splitlines()[0]):
                self.assertRegex(markdown, r"^# [^\n]+\n\n- ")
                self.assertNotRegex(markdown, r"\n- [^\n]+\n\n- ")

    def test_ipc2221_reference_and_overrides(self) -> None:
        self.assertAlmostEqual(ipc2221_min_width_mil(1), 11.82583552)
        self.assertAlmostEqual(ipc2221_min_width_mil(1, internal=True), 30.76419967)
        self.assertAlmostEqual(ipc2221_min_width_mil(1, copper_oz=2), 5.91291776)
        self.assertAlmostEqual(ipc2221_min_width_mil(1, copper_oz=2, internal=True), 15.38209984)
        self.config.write_text('''[ipc2221]
copper_oz = 2
temp_rise_c = 20
[net_classes.bus]
patterns = ["BUS*"]
current_a = 0.1
copper_oz = 1
temp_rise_c = 10
[net_currents]
Bus1 = 1
other = 1
''', encoding="utf-8")
        self.project.tracks = [Track("wire", "BUS1", layer=2), Track("other", "OTHER", width_mil=1)]
        result = run_audit(self.project)
        estimates = {item.target: item.evidence for item in result.findings if item.rule_id == "JLC-SIPI-002"}
        self.assertAlmostEqual(estimates["wire"]["required_width_mil"], 11.82583552)
        self.assertAlmostEqual(estimates["other"]["required_width_mil"], ipc2221_min_width_mil(1, 20, 2))

    def test_pair_names_and_explicit_precedence(self) -> None:
        for positive, negative in [("A_P", "A_N"), ("USB+", "USB-"), ("USB_DP", "USB_DM"), ("PCIE_TXP", "PCIE_TXN"),
                                   ("LVDS_RXP", "LVDS_RXN"), ("ETH_CLKP", "ETH_CLKN")]:
            with self.subTest(positive=positive):
                self.project.tracks = [Track("positive", positive, length_mil=100), Track("negative", negative, length_mil=151)]
                self.check_rule("JLC-SIPI-003", True)
        self.config.write_text('''max_diff_pair_skew_mil = 10
[[diff_pairs]]
positive = "eth_clkp"
negative = "ETH_CLKN"
max_skew_mil = 55
[[diff_pairs]]
positive = "one"
negative = "two"
''', encoding="utf-8")
        self.project.tracks.extend([Track("one", "one", length_mil=100), Track("two", "two", length_mil=111)])
        result = run_audit(self.project)
        self.assertEqual([item.target for item in result.findings], ["one/two"])
        self.project.tracks[-1].pcb_group = "another board"
        self.check_rule("JLC-SIPI-003", False)

    def test_waivers_score_fix_plan_and_reports(self) -> None:
        self.project.components = [Component("R1", "10k", "0603", attributes={"jlc_guard_ignore": "JLC-BOM-001"})]
        self.project.tracks = [Track("test-1", "SIG", width_mil=3)]
        self.assertFalse(run_audit(self.project, strict=True).passed)
        self.config.write_text('''[[waivers]]
rule_id = "JLC-DFM-001"
target = "test-*"
reason = "approved <prototype>"
''', encoding="utf-8")
        result = run_audit(self.project, strict=True)
        self.assertEqual(result.score, 100)
        self.assertTrue(result.passed)
        self.assertFalse(result.findings)
        self.assertEqual(result.metrics["waived_count"], 2)
        self.assertEqual({item["source"] for item in result.metrics["waived_findings"]}, {"component", "config"})
        self.assertFalse(generate_fix_plan(result)["actions"])
        markdown = _format_audit_markdown(result.to_dict())
        html = render_audit_html(result)
        for output in (markdown, html):
            for text in ("standard", "jlc-guard.toml", "20", "已豁免", "JLC-DFM-001", "jlc_guard_ignore"):
                self.assertIn(text, output)
        self.assertIn("approved &lt;prototype&gt;", html)
        self.assertNotIn("<prototype>", html)
        self.project.tracks.append(Track("different", "SIG", width_mil=1))
        self.assertEqual([item.target for item in run_audit(self.project).findings], ["different"])

    def test_component_waivers_and_network_evidence(self) -> None:
        self.project.components = [Component("U1", attributes={"JLC-GUARD-IGNORE": "*"}),
                                   Component("C1", "2pF", attributes={"jlc-guard:ignore": "JLC-BOM-001, JLC-BOM-003"})]
        connect(self.project, "VIN", "U1")
        result = run_audit(self.project, strict=True)
        self.assertTrue(result.passed)
        self.assertEqual(result.metrics["waived_count"], 7)

    def test_clearance_geometry_and_spatial_filter(self) -> None:
        self.assertEqual(segment_distance((0, 0), (10, 10), (0, 10), (10, 0)), 0.0)
        self.assertEqual(segment_distance((0, 0), (5, 0), (2, 0), (6, 0)), 0.0)
        self.assertEqual(segment_distance((0, 0), (0, 0), (3, 4), (5, 6)), 5.0)
        self.project.tracks = [line(str(index), f"S{index}", index * 20) for index in range(2000)]
        with patch("jlc_guard.geometry.segment_distance", wraps=segment_distance) as distance:
            self.check_rule("JLC-DFM-006", False)
            self.assertEqual(distance.call_count, 0)
        self.project.tracks = [line("wire", "A")]
        pad = Pad("pad", "B", center_x=50, center_y=24, width_mil=40, height_mil=10, pad_type="RECT")
        self.project.pads = [pad]
        self.check_rule("JLC-DFM-007", False)
        pad.angle_deg = 90
        self.check_rule("JLC-DFM-007", True)
        pad.center_x, pad.center_y, pad.angle_deg = 125, 10, 0
        self.check_rule("JLC-DFM-007", True)
        pad.radius_mil = 5
        self.check_rule("JLC-DFM-007", False)


class TestBoardParsing(ProjectTest):
    def test_real_boards_both_profiles(self) -> None:
        expected = {
            "LED-Board": (4, set()),
            "eprj3-example": (4, {"JLC-DFM-005"}),
            "esphome_weather.epro2": (8, {"JLC-DFM-002", "JLC-DFM-005"}),
            "Daaga1.3V.epro": (188, {"JLC-ERC-002", "JLC-BOM-001", "JLC-SIPI-001"}),
        }
        for name, (count, existing) in expected.items():
            project = load_project(REAL / name)
            self.assertEqual(len(project.board_outline_segments), count)
            self.assertTrue(all(track.has_geometry for track in project.tracks))
            for profile in ("standard", "high_precision"):
                with self.subTest(name=name, profile=profile):
                    result = run_audit(project, profile=profile)
                    self.assertEqual(result.metrics["profile"], profile)
                    self.assertEqual(result.metrics["waived_count"], 0)
                    self.assertFalse({item.rule_id for item in result.findings} - existing)
                    self.assertEqual(result.passed, name != "Daaga1.3V.epro")
                    if name == "LED-Board":
                        self.assertEqual(result.score, 100)

    def test_pcb_units_placement_and_pad_nets(self) -> None:
        project = load_project(REAL / "LED-Board" / "pcb" / "PCB1.epcb2")
        board = project.board_outline_segments
        self.assertAlmostEqual(board[0].end_x * 0.0254, 110.0, places=4)
        self.assertAlmostEqual(board[0].start_y * 0.0254, 24.0, places=4)
        battery = next(comp for comp in project.components if comp.designator == "BT1")
        self.assertTrue(battery.has_pcb_pos)
        self.assertEqual(battery.source_doc, "merged")
        self.assertAlmostEqual(battery.pcb_x * 0.0254, 28.0, places=4)
        self.assertAlmostEqual(battery.pcb_y * 0.0254, 12.0, places=4)
        pad = next(pad for pad in project.pads if pad.designator == "BT1" and pad.num == "1")
        self.assertEqual(pad.net_name, "BAT_MID")
        self.assertAlmostEqual(pad.center_x, 1673.2283, places=2)
        self.assertEqual(pad.layer_id, 2)
        reference = load_project(REAL / "eprj3-example")
        self.assertAlmostEqual(reference.board_outline_segments[0].end_x * 0.0254, 37.465)
        self.assertTrue(all(pad.net_name for pad in reference.pads))

    def test_v3_merge_waiver_and_track_geometry(self) -> None:
        index = self.directory / "test.eprj3"
        index.write_text("{}", encoding="utf-8")
        self.config.write_text('profile="high_precision"', encoding="utf-8")
        (self.directory / "sheet.esch2").write_text(json.dumps([
            {"type": "COMPONENT", "id": "sch", "designator": "Y1", "x": 1, "y": 2, "value": "16MHz", "footprint": "XTAL"},
        ]), encoding="utf-8")
        pcb = self.directory / "pcb" / "board.epcb2"
        pcb.parent.mkdir()
        pcb.write_text(json.dumps([
            {"type": "COMPONENT", "id": "pcb", "designator": "Y1", "x": 0, "y": 400, "attrs": {"JLC-GUARD-IGNORE": "JLC-BOM-001"}},
            {"type": "TRACK", "id": "trace", "layerId": 1, "netName": "DATA", "width": 4, "startX": 0, "startY": 0, "endX": 3, "endY": 4},
            {"type": "TRACK", "id": "partial", "netName": "OTHER", "width": 4, "lengthMil": 4},
            {"type": "RECT", "id": "outline", "layerId": 11, "x": 0, "y": 500, "width": 500, "height": 500},
        ]), encoding="utf-8")
        for source in (index, pcb):
            project = load_project(source)
            crystal = project.components[0]
            self.assertEqual((crystal.x, crystal.y, crystal.pcb_x, crystal.pcb_y), (1, 2, 0, 400))
            self.assertTrue(crystal.has_pcb_pos)
            self.assertTrue(project.tracks[0].has_geometry)
            self.assertFalse(project.tracks[1].has_geometry)
            self.assertEqual(project.tracks[0].length_mil, 5.0)
            self.assertEqual(len(project.board_outline_segments), 4)
            self.assertEqual(set(project.tracks[0].to_dict()), {"primitive_id", "net_name", "layer", "width_mil", "length_mil", "is_power"})
            result = run_audit(project, strict=True)
            self.assertEqual(result.score, 100)
            self.assertEqual(result.metrics["waived_count"], 1)
            self.assertEqual(result.metrics["profile"], "high_precision")

    def test_line_arc_rect_and_poly_both_dialects(self) -> None:
        pcb_v2 = self.directory / "first.epcb"
        pcb_v3 = self.directory / "second.epcb2"
        pcb_v2.write_text("\n".join(json.dumps(row) for row in [
            ["DOCTYPE", "PCB"], ["TRACK", "wire", 0, "A", 1, 0, 0, 40, 0, 6],
            ["LINE", "side", 0, "", 11, 0, 0, 100, 0, 4],
            ["ARC", "curve", 0, "", 11, 100, 0, 0, 0, 180, 4],
            ["RECT", "rectangle", "", 11, 0, 100, 100, 100],
        ]), encoding="utf-8")
        pcb_v3.write_text(json.dumps([
            {"type": "LINE", "id": "wire", "layerId": 1, "netName": "B", "width": 6, "startX": 0, "startY": 0, "endX": 40, "endY": 0},
            {"type": "LINE", "id": "side", "layerId": 11, "startX": 0, "startY": 0, "endX": 100, "endY": 0},
            {"type": "ARC", "id": "curve", "layerId": 11, "startX": 100, "startY": 0, "endX": 0, "endY": 0, "angle": 180},
            {"type": "POLY", "id": "poly", "layerId": 11, "path": [10, 10, "L", 20, 15, 30, 25]},
        ]), encoding="utf-8")
        project = load_project(self.directory)
        self.assertEqual(len(project.tracks), 2)
        self.assertEqual(len(project.board_outline_segments), 10)
        self.assertEqual(sum(segment.sweep_deg == 180 for segment in project.board_outline_segments), 2)
        self.assertTrue(run_audit(project, strict=True).passed)

    def test_v2_real_pad_shape_and_multiboard_silkscreen_isolation(self) -> None:
        pcb_a = self.directory / "board_a.epcb"
        pcb_b = self.directory / "board_b.epcb"
        pcb_a.write_text("\n".join(json.dumps(row) for row in [
            ["DOCTYPE", "PCB"],
            ["TRACK", "t_a", 0, "SIG", 1, 0, 0, 100, 0, 6],
            # Real V2 PAD format: rotated 90 deg RECT (40x10 -> vertical 10x40), y=24 -> y in [4, 44], gap to track top y=3 is 1 mil < 5 mil
            ["PAD", "pad_a", 0, "GND", 1, "1", 50, 24, 90, None, ["RECT", 40, 10, 0]],
            # Silkscreen at y=35 hits rotated vertical pad [4, 44] (would miss unrotated [19, 29])
            ["STRING", "s_a", 0, 3, 48, 35, "R1", "default", 20],
            ["RECT", "out_a", "", 11, -20, 120, 140, 140],
        ]), encoding="utf-8")
        pcb_b.write_text("\n".join(json.dumps(row) for row in [
            ["DOCTYPE", "PCB"],
            # Silkscreen at same coordinate as pad_a center, but on a different PCB group -> must NOT overlap pad_a
            ["STRING", "s_b", 0, 3, 45, 20, "U1", "default", 40],
            ["RECT", "out_b", "", 11, -20, 120, 140, 140],
        ]), encoding="utf-8")
        project = load_project(self.directory)
        self.assertEqual(len(project.pads), 1)
        self.assertEqual(project.pads[0].pad_type, "RECT")
        self.assertEqual(project.pads[0].angle_deg, 90.0)
        self.assertEqual(project.silkscreen_on_pad_count, 1)
        self.assertEqual(project.silkscreen_overlaps[0].silkscreen_id, "s_a")
        result = run_audit(project)
        self.assertIn("JLC-DFM-007", {f.rule_id for f in result.findings})


class TestInterfaces(ProjectTest):
    def cli(self, *args: str, code: int = 0) -> str:
        result = subprocess.run([sys.executable, "-m", "jlc_guard", *args], cwd=ROOT,
                                env={**os.environ, "PYTHONPATH": str(SRC)}, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, code, result.stderr)
        return result.stdout

    def test_cli_rules(self) -> None:
        catalog = json.loads(self.cli("rules", "--format", "json"))
        self.assertEqual(len(catalog), 20)
        self.assertEqual({item["rule_id"] for item in catalog}, set(RULE_CATALOG))
        markdown = self.cli("rules", "--format", "md")
        for rule_id in RULE_CATALOG:
            self.assertIn(rule_id, markdown)
            self.assertTrue(hasattr(TestRuleCases, "test_" + rule_id[4:].lower().replace("-", "_")))

    def test_cli_overrides(self) -> None:
        self.config.write_text('profile="standard"\nmin_track_width_mil=9', encoding="utf-8")
        args = [str(CLEAN), "--config", str(self.config), "--profile", "high_precision", "--format", "json"]
        for command in ("audit", "fix-plan", "agent"):
            with self.subTest(command=command):
                payload = json.loads(self.cli(command, *args, code=0 if command == "fix-plan" else 2))
                if command == "fix-plan":
                    settings = payload["audit_settings"]
                    self.assertEqual(payload["total_actions"], 2)
                else:
                    audit = payload.get("audit", payload)
                    settings = audit["metrics"]
                    self.assertEqual(audit["summary"]["critical"], 2)
                self.assertEqual(settings["profile"], "high_precision")
                self.assertEqual(settings["config_path"], str(self.config.resolve()))
        self.cli("audit", str(CLEAN), "--config", str(self.directory / "missing.toml"), code=1)

    def test_mcp_profiles(self) -> None:
        self.config.write_text('min_track_width_mil=9', encoding="utf-8")
        args = {"project_path": str(CLEAN), "config_path": str(self.config), "profile": "high_precision"}
        for name in ("jlc_audit", "jlc_fix_plan", "jlc_apply_fix_plan", "jlc_agent_review"):
            schema = next(tool["inputSchema"] for tool in TOOLS if tool["name"] == name)
            self.assertTrue(args.keys() <= schema["properties"].keys())
            response = handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                       "params": {"name": name, "arguments": args}})
            self.assertFalse(response["result"].get("isError"), response)
            text = response["result"]["content"][0]["text"]
            if name == "jlc_apply_fix_plan":
                self.assertEqual(json.loads(text)["total"], 2)
            else:
                self.assertIn("high_precision", text)
                self.assertIn("JLC-DFM-001", text)
