#requires -Version 7
# Rebuild 随输词译 with PyInstaller (onedir, windowed).
$ErrorActionPreference = "Stop"
$app = Split-Path -Parent $PSScriptRoot          # ...\随输词译
$root = Split-Path -Parent $app                  # project root (contains _build)
$vpy = Join-Path $root "_build\venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $vpy)) { throw "build venv not found: $vpy" }

& $vpy -m PyInstaller --noconfirm --clean --onedir --windowed `
  --name "随输词译" `
  --icon (Join-Path $app "assets\app.ico") `
  --paths $app `
  --add-data "$app\resources;resources" `
  --add-data "$app\assets;assets" `
  --collect-all uiautomation --collect-all comtypes `
  --distpath (Join-Path $app "dist") `
  --workpath (Join-Path $root "_build\pyi_work") `
  --specpath (Join-Path $root "_build\pyi_spec") `
  (Join-Path $app "launcher.py")

Copy-Item -LiteralPath (Join-Path $app "使用说明.md") -Destination (Join-Path $app "dist\随输词译\使用说明.md") -Force
Write-Host "built -> $(Join-Path $app 'dist\随输词译\随输词译.exe')"