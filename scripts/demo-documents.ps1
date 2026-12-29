# Runs the P2 journey: upload, read, review, duplicate check, eligibility and scoring.
# Start the services first: docker compose up -d --build --wait
# -SaveExamples writes the extracted JSON to data\extracted.
param([switch]$SaveExamples)
$root = Split-Path $PSScriptRoot -Parent
$options = @(); if ($SaveExamples) { $options += '--save-examples' }
& (Join-Path $root '.venv\Scripts\python.exe') (Join-Path $PSScriptRoot 'demo_documents.py') @options
exit $LASTEXITCODE
