# Starts the API at http://localhost:8000 (interactive docs at /docs).
$root = Split-Path $PSScriptRoot -Parent
Push-Location (Join-Path $root 'backend')
try {
    & (Join-Path $root '.venv\Scripts\python.exe') -m uvicorn --factory app.main:create_app --reload --reload-dir app --no-access-log
} finally { Pop-Location }
