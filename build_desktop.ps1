# Build a self-contained, zero-Python Windows pilot package (dist\ProtectQAToolkit\ProtectQAToolkit.exe)
# Usage: powershell -ExecutionPolicy Bypass -File .\build_desktop.ps1
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

Write-Host "=== 1. Running pytest regression suite ===" -ForegroundColor Cyan
python -m pytest -v tests/test_pre_pilot_fixes.py
if ($LASTEXITCODE -ne 0) { throw "Tests failed; aborting build." }

Write-Host "=== 2. Cleaning previous build artifacts ===" -ForegroundColor Cyan
if (Test-Path "$Root\build") { Remove-Item -Recurse -Force "$Root\build" }
if (Test-Path "$Root\dist")  { Remove-Item -Recurse -Force "$Root\dist" }

Write-Host "=== 3. Building ProtectQAToolkit.exe via PyInstaller ===" -ForegroundColor Cyan
python -m PyInstaller desktop.py `
  --name ProtectQAToolkit `
  --onedir `
  --noconsole `
  --noconfirm `
  --add-data "frontend;frontend" `
  --add-data "backend/data;backend/data" `
  --collect-submodules uvicorn `
  --hidden-import keyring.backends.Windows
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }

Write-Host "=== 4. Safety check: verify zero secrets or client files in dist ===" -ForegroundColor Cyan
$Forbidden = Get-ChildItem -Path "$Root\dist\ProtectQAToolkit" -Recurse -File | Where-Object {
    $_.Name -match '^\.env($|\.)' -or $_.Name -like 'usage_log*.csv' -or $_.Extension -in '.sdlxliff','.xliff','.xlsx','.docx'
}
if ($Forbidden) {
    throw "Forbidden files found in dist output: $($Forbidden.FullName -join ', ')"
}

$Ver = (python -c "from backend.pass2_service import APP_VERSION; print(APP_VERSION)").Trim()
$ZipPath = Join-Path $Root "dist\ProtectQAToolkit_v${Ver}_win64.zip"
if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }
Compress-Archive -Path "$Root\dist\ProtectQAToolkit" -DestinationPath $ZipPath -Force

Write-Host "=== Build complete ===" -ForegroundColor Green
Write-Host "Folder : $Root\dist\ProtectQAToolkit"
Write-Host "Zip    : $ZipPath"
