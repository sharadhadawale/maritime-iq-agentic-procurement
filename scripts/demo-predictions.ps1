# Shows the estimate of late deliveries, and why no trained model is used.
# Start the services first: docker compose up -d --build --wait
$root = Split-Path $PSScriptRoot -Parent
& (Join-Path $root '.venv\Scripts\python.exe') (Join-Path $PSScriptRoot 'demo_predictions.py')
exit $LASTEXITCODE
