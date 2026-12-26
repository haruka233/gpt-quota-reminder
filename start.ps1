$ErrorActionPreference = "Stop"
$PythonW = Join-Path $PSScriptRoot ".venv\Scripts\pythonw.exe"
if (-not (Test-Path -LiteralPath $PythonW)) {
    $PythonW = (Get-Command pythonw.exe -ErrorAction Stop).Source
}
$MainPy = Join-Path $PSScriptRoot "main.py"
Start-Process -FilePath $PythonW -ArgumentList ('"'+$MainPy+'"') -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
