# Runs one registration-to-acknowledgement journey for two fictional clients.
# Start the services first: docker compose up -d --build --wait
$root = Split-Path $PSScriptRoot -Parent
& (Join-Path $root '.venv\Scripts\python.exe') (Join-Path $PSScriptRoot 'demo.py')
exit $LASTEXITCODE
