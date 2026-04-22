[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSCommandPath
Set-Location $root

Write-Host "==> Running unit tests" -ForegroundColor Cyan
python -m unittest discover -s tests -p "test_*.py"

$buildDir = Join-Path $root "build"
$distDir = Join-Path $root "dist"
$releaseDir = Join-Path $root "release"
$testJson = Join-Path $releaseDir "self_test.json"
$exePath = Join-Path $distDir "ReverseTunnelManager.exe"

Remove-Item -LiteralPath $buildDir -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $distDir -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Path $releaseDir -Force | Out-Null
Remove-Item -LiteralPath $testJson -Force -ErrorAction SilentlyContinue

Write-Host "==> Building EXE with PyInstaller" -ForegroundColor Cyan
& pyinstaller.exe `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name ReverseTunnelManager `
    --add-data "scripts;scripts" `
    app\main.py

if (-not (Test-Path -LiteralPath $exePath)) {
    throw "EXE was not created: $exePath"
}

Write-Host "==> Running EXE self-test" -ForegroundColor Cyan
$selfTestProcess = Start-Process `
    -FilePath $exePath `
    -ArgumentList @("--self-test", "--self-test-output", $testJson) `
    -PassThru `
    -Wait

if ($selfTestProcess.ExitCode -ne 0) {
    throw "EXE self-test failed with exit code $($selfTestProcess.ExitCode)"
}

if (-not (Test-Path -LiteralPath $testJson)) {
    throw "Self-test JSON was not created: $testJson"
}

Copy-Item -LiteralPath $exePath -Destination (Join-Path $releaseDir "ReverseTunnelManager.exe") -Force
Copy-Item -LiteralPath (Join-Path $root "scripts\setup_windows_reverse_tunnel.ps1") -Destination (Join-Path $releaseDir "setup_windows_reverse_tunnel.ps1") -Force
Copy-Item -LiteralPath (Join-Path $root "scripts\setup_windows_reverse_tunnel_admin.bat") -Destination (Join-Path $releaseDir "setup_windows_reverse_tunnel_admin.bat") -Force

$bundleZip = Join-Path $releaseDir "ReverseTunnelManager_bundle.zip"
if (Test-Path -LiteralPath $bundleZip) {
    Remove-Item -LiteralPath $bundleZip -Force
}
Compress-Archive `
    -Path @(
        (Join-Path $releaseDir "ReverseTunnelManager.exe"),
        (Join-Path $releaseDir "setup_windows_reverse_tunnel.ps1"),
        (Join-Path $releaseDir "setup_windows_reverse_tunnel_admin.bat"),
        $testJson
    ) `
    -DestinationPath $bundleZip

Write-Host "==> Self-test result" -ForegroundColor Cyan
Get-Content -LiteralPath $testJson

Write-Host "==> Done" -ForegroundColor Green
Write-Host "Release folder: $releaseDir" -ForegroundColor Green
