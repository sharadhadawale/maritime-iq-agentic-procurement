# The P4 benchmark: documents, retrieval, answers, agent, cost, then load and query times.
# Takes about six minutes. Needs the Docker services, and uses databases of its own.
# Load comes last and alone, because anything else on the computer changes its times.
# Saves data\evaluation\benchmark-results.json and performance.json, and writes docs\BENCHMARK.md.
param([switch]$SkipLoad)
$root = Split-Path $PSScriptRoot -Parent
$python = Join-Path $root '.venv\Scripts\python.exe'
$data = Join-Path $root 'data\evaluation'
$env:ERP_TEST_PREFIX = 'testp_'
$code = 0
Push-Location (Join-Path $root 'backend')
try {
    $env:ERP_BENCHMARK_OUT = Join-Path $data 'benchmark-results.json'
    & $python -m pytest --show-capture=no tests/test_benchmark.py
    if ($LASTEXITCODE) { $code = 1 }
    if (-not $SkipLoad) {
        $env:ERP_PERFORMANCE_OUT = Join-Path $data 'performance.json'
        & $python -m pytest --show-capture=no tests/test_performance.py
        if ($LASTEXITCODE) { $code = 1 }
    }
} finally {
    Pop-Location
    Remove-Item Env:ERP_TEST_PREFIX, Env:ERP_BENCHMARK_OUT, Env:ERP_PERFORMANCE_OUT -ErrorAction Ignore
}
if (-not $code) { & $python (Join-Path $PSScriptRoot 'benchmark_report.py'); $code = $LASTEXITCODE }
exit $code
