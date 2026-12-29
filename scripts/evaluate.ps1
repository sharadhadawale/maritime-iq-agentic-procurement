# Measures the assistant with data\evaluation\cases.json and saves data\evaluation\results.json.
# Takes about two minutes. Needs the Docker services, and uses databases of its own.
# -Search also measures the search settings, and -Rerank tries reranking with them.
# -Claude asks the real Claude API, which COSTS MONEY: about 85 calls. It stops at
#  ERP_MODEL_DAILY_LIMIT_USD, needs ANTHROPIC_API_KEY in .env, and saves results-claude.json.
param([switch]$Claude, [switch]$Search, [switch]$Rerank)
$root = Split-Path $PSScriptRoot -Parent
$python = Join-Path $root '.venv\Scripts\python.exe'
$name = if ($Claude) { 'results-claude.json' } else { 'results.json' }
$out = Join-Path $root "data\evaluation\$name"
$env:ERP_EVAL_OUT = $out
$env:ERP_EVAL_PROVIDER = if ($Claude) { 'claude' } else { 'mock' }
$env:ERP_TEST_PREFIX = 'testq_'
$started = Get-Date
Push-Location (Join-Path $root 'backend')
try {
    & $python -m pytest --show-capture=no tests/test_quality.py
    $code = $LASTEXITCODE
} finally {
    Pop-Location
    Remove-Item Env:ERP_EVAL_OUT, Env:ERP_EVAL_PROVIDER, Env:ERP_TEST_PREFIX
}
# A run that stopped early must not show the numbers of an older one.
if ((Test-Path $out) -and (Get-Item $out).LastWriteTime -ge $started) {
    & $python (Join-Path $PSScriptRoot 'show_evaluation.py') $out
} else { Write-Host 'Nothing was measured.' }
if ($Search -or $Rerank) {
    $options = @(); if ($Rerank) { $options += '--rerank' }
    foreach ($set in @(), @('--held-out')) {
        & $python (Join-Path $PSScriptRoot 'evaluate_retrieval.py') @options @set
        if ($LASTEXITCODE) { $code = 1 }
    }
}
exit $code
