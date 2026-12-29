$ErrorActionPreference = "Continue"
$env:PYTHONPATH = "src"
$env:NO_PROXY = "127.0.0.1,localhost"

New-Item -ItemType Directory -Force -Path "artifacts" | Out-Null
$failures = @()

function Check-ExitCode([string]$Name, [int]$Actual, [int]$Expected) {
    Write-Host "$Name exit code: $Actual (expected $Expected)"
    if ($Actual -ne $Expected) {
        $script:failures += "$Name (got $Actual, expected $Expected)"
    }
}

Write-Host "=== Case 0: Environment & Doctor Check ===" -ForegroundColor Cyan
python -m jlc_guard --version
python -m jlc_guard doctor | Out-Null
Check-ExitCode "Case 0 doctor" $LASTEXITCODE 0

Write-Host "`n=== Case 1: ESP32 IoT Defects (V3 Log + Multi-Step Agent + HTML/SVG Report) ===" -ForegroundColor Cyan
python -m jlc_guard agent examples/case1_esp32_iot_defects --provider mock --format html --output artifacts/case1_esp32_report.html
$case1Exit = $LASTEXITCODE
python -m jlc_guard fix-plan examples/case1_esp32_iot_defects --format md --output artifacts/case1_fix_plan.md
$case1FixExit = $LASTEXITCODE
Check-ExitCode "Case 1 agent" $case1Exit 2
Check-ExitCode "Case 1 fix-plan" $case1FixExit 0

Write-Host "`n=== Case 2: DC-DC Buck V1 vs V2 (Semantic Diff + Agent Baseline) ===" -ForegroundColor Cyan
python -m jlc_guard diff examples/case2_power_buck_v1 examples/case2_power_buck_v2 --format md --output artifacts/case2_diff_v1_v2.md
$case2Exit = $LASTEXITCODE
python -m jlc_guard agent examples/case2_power_buck_v2 --baseline examples/case2_power_buck_v1 --provider mock --format md --output artifacts/case2_agent_v2.md
$case2AgentExit = $LASTEXITCODE
Check-ExitCode "Case 2 diff" $case2Exit 0
Check-ExitCode "Case 2 agent" $case2AgentExit 0

Write-Host "`n=== Case 3: SHT40 Sensor Clean (V3 .eprj3 & .epro strict pass) ===" -ForegroundColor Cyan
python -m jlc_guard audit examples/case3_sensor_clean --strict --format html --output artifacts/case3_sensor_report.html
$case3aExit = $LASTEXITCODE
python -m jlc_guard audit examples/case3_sensor_clean.epro --strict --format md --output artifacts/case3_epro_report.md
$case3bExit = $LASTEXITCODE
Check-ExitCode "Case 3 .eprj3" $case3aExit 0
Check-ExitCode "Case 3 .epro" $case3bExit 0

Write-Host "`n=== Case 4: Corrupt Archive (Graceful Error Handling) ===" -ForegroundColor Cyan
python -m jlc_guard audit examples/case4_corrupt_archive.epro
$case4Exit = $LASTEXITCODE
Check-ExitCode "Case 4 corrupt" $case4Exit 1

Write-Host "`n=== Case 5: Legacy V2 .epro Archive (Array-Line Dialect strict pass) ===" -ForegroundColor Cyan
python -m jlc_guard audit examples/case5_v2_legacy.epro --strict --format md --output artifacts/case5_v2_report.md
$case5Exit = $LASTEXITCODE
Check-ExitCode "Case 5 V2 .epro" $case5Exit 0

Write-Host "`n=== Case 6: 20 Rules Catalog & Real Open-Source Board (Standard vs High-Precision) ===" -ForegroundColor Cyan
python -m jlc_guard rules --format md --output artifacts/case6_rules_catalog.md
$case6RulesExit = $LASTEXITCODE
python -m jlc_guard audit tests/fixtures/real/esphome_weather.epro2 --format html --output artifacts/case6_weather_standard.html
$case6StdExit = $LASTEXITCODE
python -m jlc_guard audit tests/fixtures/real/esphome_weather.epro2 --profile high_precision --format md --output artifacts/case6_weather_high_precision.md
$case6HpExit = $LASTEXITCODE
Check-ExitCode "Case 6 rules" $case6RulesExit 0
Check-ExitCode "Case 6 weather standard" $case6StdExit 0
Check-ExitCode "Case 6 weather high_precision" $case6HpExit 0

Write-Host "`n=== Case 7: Git / PR / CI Artifacts (SARIF 2.1.0 + Baseline + Chinese PR Comment) ===" -ForegroundColor Cyan
python -m jlc_guard audit examples/case1_esp32_iot_defects --format sarif --output artifacts/case7_case1.sarif
$case7SarifExit = $LASTEXITCODE
python -m jlc_guard audit examples/case1_esp32_iot_defects --save-baseline artifacts/case7_case1_baseline.json --format json | Out-Null
$case7SaveExit = $LASTEXITCODE
python -m jlc_guard audit examples/case1_esp32_iot_defects --baseline artifacts/case7_case1_baseline.json --strict --format md --output artifacts/case7_baseline_pass.md
$case7BaseExit = $LASTEXITCODE
python -m jlc_guard pr-comment examples/case2_power_buck_v2 --baseline examples/case2_power_buck_v1 --format md --output artifacts/case7_pr_comment.md
$case7PrExit = $LASTEXITCODE
Check-ExitCode "Case 7 sarif" $case7SarifExit 2
Check-ExitCode "Case 7 save-baseline" $case7SaveExit 2
Check-ExitCode "Case 7 baseline-pass" $case7BaseExit 0
Check-ExitCode "Case 7 pr-comment" $case7PrExit 0

Write-Host "`n=== Case 8: Visual SVG Overlay Diff (V1 -> V2) & Standalone Offline Viewer ===" -ForegroundColor Cyan
python -m jlc_guard diff examples/case2_power_buck_v1 examples/case2_power_buck_v2 --format html --output artifacts/case8_diff_v1_v2.html
$case8DiffExit = $LASTEXITCODE
python -m jlc_guard viewer --output artifacts/case8_offline_viewer.html
$case8ViewerExit = $LASTEXITCODE
Check-ExitCode "Case 8 diff html" $case8DiffExit 0
Check-ExitCode "Case 8 offline viewer" $case8ViewerExit 0

if ($failures.Count -gt 0) {
    Write-Host "`n[FAIL] Unexpected exit codes: $($failures -join '; ')" -ForegroundColor Red
    exit 1
}

Write-Host "`n[PASS] All 9 showcase cases (Cases 0-8) completed with expected exit codes! Reports saved in artifacts/." -ForegroundColor Green
exit 0
