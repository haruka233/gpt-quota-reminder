$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
python -c "from icon_gen import ensure_app_icon; from pathlib import Path; ensure_app_icon(Path('assets'))"
if ($LASTEXITCODE) { throw "Icon build failed" }
python -m PyInstaller --noconfirm --clean --noupx --onefile --windowed --name GPT-AGY-Quota --icon assets/app.ico --add-data "brand_assets/*.png;brand_assets" --add-data "brand_assets/LICENSE.txt;brand_assets" main.py
if ($LASTEXITCODE) { throw "PyInstaller failed" }
Get-FileHash .\dist\GPT-AGY-Quota.exe -Algorithm SHA256
