"""One-command reproducible acceptance, doc-link & packaging verifier for jlc-guard (v0.8)."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"


def _detect_expected_version() -> str:
    pyproject_text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    init_text = (SRC / "jlc_guard" / "__init__.py").read_text(encoding="utf-8")
    m_py = re.search(r'^version\s*=\s*"([^"]+)"', pyproject_text, re.MULTILINE)
    m_init = re.search(r'^__version__\s*=\s*"([^"]+)"', init_text, re.MULTILINE)
    assert m_py and m_init, "Could not locate version in pyproject.toml or src/jlc_guard/__init__.py"
    assert m_py.group(1) == m_init.group(1), (
        f"Version mismatch: pyproject.toml={m_py.group(1)!r} vs __init__.py={m_init.group(1)!r}"
    )
    return m_py.group(1)


def _run(args: list[str], *, expected_codes: set[int], label: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(SRC), "NO_PROXY": "127.0.0.1,localhost"}
    proc = subprocess.run(args, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode not in expected_codes:
        raise AssertionError(
            f"[{label}] unexpected exit code {proc.returncode} (expected {sorted(expected_codes)})\n"
            f"CMD: {' '.join(args)}\nSTDOUT:\n{proc.stdout[-800:]}\nSTDERR:\n{proc.stderr[-800:]}"
        )
    return proc


def _verify_markdown_links(md_path: Path) -> int:
    text = md_path.read_text(encoding="utf-8")
    link_re = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
    checked = 0
    for target in link_re.findall(text):
        clean = target.strip().split("#", 1)[0]
        if not clean or clean.startswith(("http://", "https://", "mailto:")):
            continue
        resolved = (md_path.parent / clean).resolve()
        if not resolved.exists():
            raise AssertionError(f"[DOCS] Broken relative link in {md_path.name}: {target} -> {resolved}")
        checked += 1
    return checked


def main() -> int:
    py = sys.executable
    expected_version = _detect_expected_version()
    checks: list[tuple[str, str]] = []

    # Version & Doctor sanity check
    ver_res = _run([py, "-m", "jlc_guard", "--version"], expected_codes={0}, label="CLI --version")
    assert expected_version in ver_res.stdout, f"Unexpected version output: {ver_res.stdout!r}"
    doc_res = _run([py, "-m", "jlc_guard", "doctor"], expected_codes={0}, label="CLI doctor")
    assert json.loads(doc_res.stdout)["version"] == expected_version
    checks.append(("VERSION", f"版本号 {expected_version}（pyproject.toml 与 __init__.py 一致）与环境自检正常"))

    # Markdown relative link integrity check
    link_count = 0
    for doc_file in (
        ROOT / "README.md",
        ROOT / "ACCEPTANCE.md",
        ROOT / "ROADMAP.md",
        ROOT / "docs" / "demo-video-script.md",
        ROOT / "docs" / "submission-checklist.md",
    ):
        assert doc_file.exists(), f"Missing required doc: {doc_file}"
        link_count += _verify_markdown_links(doc_file)
    checks.append(("DOCS", f"核心文档齐全且 {link_count} 条相对链接全部有效"))

    with tempfile.TemporaryDirectory(prefix="jlc-guard-verify-") as tmp:
        out = Path(tmp)

        # AC-01: V3 .epro & V2 .epro strict pass
        _run([py, "-m", "jlc_guard", "audit", "examples/case3_sensor_clean.epro", "--strict", "--format", "md"], expected_codes={0}, label="AC-01 V3 .epro")
        _run([py, "-m", "jlc_guard", "audit", "examples/case5_v2_legacy.epro", "--strict", "--format", "md"], expected_codes={0}, label="AC-01 V2 .epro")
        checks.append(("AC-01", "V3/V2 工程解析与严格通过"))

        # AC-02: Real geometry & reconciliation on case1
        res2 = _run([py, "-m", "jlc_guard", "audit", "examples/case1_esp32_iot_defects", "--format", "json"], expected_codes={2}, label="AC-02 case1")
        data2 = json.loads(res2.stdout)
        assert data2["score"] == 0 and any(f["rule_id"] == "JLC-ERC-003" for f in data2["findings"])
        checks.append(("AC-02", "真实几何重叠与原理图↔PCB对账"))

        # AC-03: 20 rules catalog + high_precision profile
        res3 = _run([py, "-m", "jlc_guard", "rules", "--format", "json"], expected_codes={0}, label="AC-03 rules")
        assert len(json.loads(res3.stdout)) == 20
        res3b = _run([py, "-m", "jlc_guard", "audit", "tests/fixtures/real/esphome_weather.epro2", "--profile", "high_precision", "--format", "json"], expected_codes={0}, label="AC-03 high_precision")
        assert json.loads(res3b.stdout)["score"] == 99
        checks.append(("AC-03", "20 条规则目录与高精度工艺档位"))

        # AC-04: Semantic diff
        res4 = _run([py, "-m", "jlc_guard", "diff", "examples/case2_power_buck_v1", "examples/case2_power_buck_v2", "--format", "json"], expected_codes={0}, label="AC-04 diff")
        assert json.loads(res4.stdout)["has_changes"] is True
        checks.append(("AC-04", "V1→V2 语义级 Diff"))

        # AC-05: Fix plan dry-run
        res5 = _run([py, "-m", "jlc_guard", "fix-plan", "examples/case1_esp32_iot_defects", "--format", "json"], expected_codes={0}, label="AC-05 fix-plan")
        assert json.loads(res5.stdout)["automatable_actions"] > 0
        checks.append(("AC-05", "安全修复计划与可自动 JS 补丁"))

        # AC-06: Multi-step Agent HTML with trace + SVG PCB
        agent_html = out / "case1_agent.html"
        _run([py, "-m", "jlc_guard", "agent", "examples/case1_esp32_iot_defects", "--provider", "mock", "--format", "html", "--output", str(agent_html)], expected_codes={2}, label="AC-06 agent")
        agent_html_text = agent_html.read_text(encoding="utf-8")
        assert "Agent 多步推理轨迹" in agent_html_text and 'class="pcb-svg"' in agent_html_text
        checks.append(("AC-06", "多步 Tool-Calling Agent 与推理轨迹"))

        # AC-09: Corrupt archive error handling + real LED-Board pass
        _run([py, "-m", "jlc_guard", "audit", "examples/case4_corrupt_archive.epro"], expected_codes={1}, label="AC-09 corrupt")
        _run([py, "-m", "jlc_guard", "audit", "tests/fixtures/real/LED-Board", "--strict", "--format", "md"], expected_codes={0}, label="AC-09 LED-Board")
        checks.append(("AC-09", "损坏归档显式报错与真实工程回归"))

        # AC-11: Multi-model evaluation harness offline check + archived 6-vendor log check
        eval_out = out / "eval_mock_check.json"
        _run(
            [
                py,
                "scripts/eval_models.py",
                "--models",
                "离线确定性基线:mock:deterministic-offline-v1",
                "--output-json",
                str(eval_out),
            ],
            expected_codes={0},
            label="AC-11 eval_models",
        )
        eval_data = json.loads(eval_out.read_text(encoding="utf-8"))
        assert len(eval_data["results"]) == 2
        assert all(r["metrics"]["passed"] and not r["metrics"]["hallucinated_rules"] for r in eval_data["results"])
        archived = json.loads((ROOT / "docs/eval_logs/v0.3_multi_model_eval.json").read_text(encoding="utf-8"))
        live_vendors = {r["vendor"] for r in archived["results"] if r["provider"] != "mock" and r["metrics"].get("passed")}
        assert len(live_vendors) >= 6, f"Expected >=6 live vendors in archive, got {live_vendors}"
        checks.append(("AC-11", f"评测框架离线复现通过 + 存档含 {len(live_vendors)} 家实测厂商"))

        # AC-12: SARIF + Baseline + PR Comment
        sarif_file = out / "case1.sarif"
        base_file = out / "case1_base.json"
        pr_file = out / "case2_pr.md"
        _run([py, "-m", "jlc_guard", "audit", "examples/case1_esp32_iot_defects", "--format", "sarif", "--output", str(sarif_file)], expected_codes={2}, label="AC-12 sarif")
        assert json.loads(sarif_file.read_text(encoding="utf-8"))["version"] == "2.1.0"
        _run([py, "-m", "jlc_guard", "audit", "examples/case1_esp32_iot_defects", "--save-baseline", str(base_file), "--format", "json"], expected_codes={2}, label="AC-12 save-baseline")
        _run([py, "-m", "jlc_guard", "audit", "examples/case1_esp32_iot_defects", "--baseline", str(base_file), "--strict", "--format", "json"], expected_codes={0}, label="AC-12 baseline pass")
        _run([py, "-m", "jlc_guard", "pr-comment", "examples/case2_power_buck_v2", "--baseline", "examples/case2_power_buck_v1", "--format", "md", "--output", str(pr_file)], expected_codes={0}, label="AC-12 pr-comment")
        assert "75 → 100 / 100" in pr_file.read_text(encoding="utf-8")
        checks.append(("AC-12", "SARIF 2.1.0、增量基线与中文 PR 评论"))

        # AC-13: Visual SVG PCB Overlay Diff & Offline Viewer
        diff_html = out / "diff_overlay.html"
        viewer_html = out / "offline_viewer.html"
        _run([py, "-m", "jlc_guard", "diff", "examples/case2_power_buck_v1", "examples/case2_power_buck_v2", "--format", "html", "--output", str(diff_html)], expected_codes={0}, label="AC-13 diff html")
        _run([py, "-m", "jlc_guard", "viewer", "--output", str(viewer_html)], expected_codes={0}, label="AC-13 viewer html")
        assert '"mode":"overlay"' in diff_html.read_text(encoding="utf-8")
        assert "parseClientPcbText" in viewer_html.read_text(encoding="utf-8")
        checks.append(("AC-13", "SVG PCB 看板、V1→V2 叠加对比与离线预览"))

        # Full unittest suite (covers AC-07, AC-08, AC-10 & all regression cases)
        res_ut = _run([py, "-m", "unittest", "discover", "-s", "tests", "-v"], expected_codes={0}, label="Full unittest suite")
        assert "OK" in (res_ut.stderr + res_ut.stdout)
        checks.append(("UNITTEST", "全部单元与集成测试（覆盖 AC-01 ~ AC-13）"))

        # Wheel packaging verification (offline when setuptools+wheel are present)
        wheel_dir = out / "wheelhouse"
        wheel_dir.mkdir()
        wheel_cmd = [py, "-m", "pip", "wheel", "--no-deps"]
        if importlib.util.find_spec("setuptools") and importlib.util.find_spec("wheel"):
            wheel_cmd.append("--no-build-isolation")
        wheel_cmd.extend(["-w", str(wheel_dir), "."])
        _run(wheel_cmd, expected_codes={0}, label="Wheel build")
        wheels = list(wheel_dir.glob(f"jlc_guard-{expected_version}-*.whl"))
        assert len(wheels) == 1, f"Expected 1 wheel for {expected_version}, got {wheels}"
        with zipfile.ZipFile(wheels[0]) as zf:
            names = set(zf.namelist())
            metadata_text = zf.read(f"jlc_guard-{expected_version}.dist-info/METADATA").decode("utf-8")
        expected_mods = {f"jlc_guard/{p.name}" for p in (SRC / "jlc_guard").glob("*.py")}
        missing = expected_mods - names
        assert not missing, f"Missing modules in wheel: {missing}"
        assert not any(n.startswith(("artifacts/", ".jlc-guard-snapshots/", "tests/")) for n in names)
        assert f"Version: {expected_version}" in metadata_text
        assert "Description-Content-Type: text/markdown" in metadata_text
        checks.append(("PACKAGE", f"标准 Wheel 打包验证通过（{wheels[0].name}，{len(expected_mods)} 模块完整无冗余）"))

    print("=== jlc-guard 目标验收与打包自检结果 ===")
    for code, desc in checks:
        print(f"  [PASS] {code:8s} | {desc}")
    print(f"\n全部 {len(checks)} 项验收与打包检查 100% 通过！")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
