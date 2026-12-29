# Runs the P3 journey: the assistant answers questions about Ocean Star, with sources.
# Start the services first: docker compose up -d --build --wait
# -SaveExamples writes the questions and answers to data\ and docs\.
param([switch]$SaveExamples)
$root = Split-Path $PSScriptRoot -Parent
$options = @(); if ($SaveExamples) { $options += '--save-examples' }
& (Join-Path $root '.venv\Scripts\python.exe') (Join-Path $PSScriptRoot 'demo_assistant.py') @options
exit $LASTEXITCODE
