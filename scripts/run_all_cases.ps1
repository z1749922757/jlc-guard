$ErrorActionPreference = "Continue"
$env:PYTHONPATH = "src"

New-Item -ItemType Directory -Force -Path "artifacts" | Out-Null

Write-Host "=== Case 0: Environment & Doctor Check ===" -ForegroundColor Cyan
python -m jlc_guard doctor

Write-Host "`n=== Case 1: ESP32 IoT Defects (Audit + Agent + HTML Report) ===" -ForegroundColor Cyan
python -m jlc_guard agent examples/case1_esp32_iot_defects --provider mock --format html --output artifacts/case1_esp32_report.html
$case1Exit = $LASTEXITCODE
python -m jlc_guard fix-plan examples/case1_esp32_iot_defects --format md --output artifacts/case1_fix_plan.md
Write-Host "Case 1 exit code: $case1Exit (expected 2 due to critical findings)"

Write-Host "`n=== Case 2: DC-DC Buck V1 vs V2 (Semantic Diff) ===" -ForegroundColor Cyan
python -m jlc_guard diff examples/case2_power_buck_v1 examples/case2_power_buck_v2 --format md --output artifacts/case2_diff_v1_v2.md
Write-Host "Case 2 exit code: $LASTEXITCODE (expected 0)"

Write-Host "`n=== Case 3: SHT40 Sensor Clean (.eprj3 & .epro strict pass) ===" -ForegroundColor Cyan
python -m jlc_guard audit examples/case3_sensor_clean --strict --format html --output artifacts/case3_sensor_report.html
python -m jlc_guard audit examples/case3_sensor_clean.epro --strict --format md --output artifacts/case3_epro_report.md
Write-Host "Case 3 exit code: $LASTEXITCODE (expected 0)"

Write-Host "`n=== Case 4: Corrupt Archive (Graceful Error Handling) ===" -ForegroundColor Cyan
python -m jlc_guard audit examples/case4_corrupt_archive.epro
Write-Host "Case 4 exit code: $LASTEXITCODE (expected 1)"
