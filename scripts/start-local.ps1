param([ValidateRange(1024, 65535)][int]$Port = 8011)

$ErrorActionPreference = "Stop"
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$python = Join-Path $PWD ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    throw "Create .venv and install requirements.txt before starting the app."
}

$env:INVOICE_DB = "sqlite"
& $python -m alembic upgrade head
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
& $python -m uvicorn app.main:app --host 127.0.0.1 --port $Port
exit $LASTEXITCODE

