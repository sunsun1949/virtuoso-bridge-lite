# Build virtuoso-bridge-gui.exe
# Usage: .\packaging\build.ps1
#
# Prerequisites:
#   pip install pyinstaller
#   pip install -e ".[gui]"
#   pip install anthropic openai pywebview

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot\..

Write-Host "=== Building virtuoso-bridge-gui.exe ===" -ForegroundColor Cyan

# Clean previous builds
if (Test-Path "dist") { Remove-Item -Recurse -Force "dist" }
if (Test-Path "build") { Remove-Item -Recurse -Force "build" }

Write-Host "Running PyInstaller..." -ForegroundColor Yellow
pyinstaller --clean --noconfirm packaging/virtuoso-bridge-gui.spec

if ($LASTEXITCODE -ne 0) {
    Write-Host "Build FAILED!" -ForegroundColor Red
    exit 1
}

$exePath = "dist\virtuoso-bridge-gui.exe"
if (Test-Path $exePath) {
    $size = [math]::Round((Get-Item $exePath).Length / 1MB, 1)
    Write-Host "=== Build SUCCESS ===" -ForegroundColor Green
    Write-Host "Output: $((Get-Item $exePath).FullName)" -ForegroundColor White
    Write-Host "Size:   ${size} MB" -ForegroundColor White
    Write-Host ""
    Write-Host "Run: .\dist\virtuoso-bridge-gui.exe --desktop" -ForegroundColor Cyan
} else {
    Write-Host "Build FAILED — .exe not found!" -ForegroundColor Red
    exit 1
}
