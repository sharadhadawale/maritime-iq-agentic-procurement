# Prepares the project. Safe to run again: existing .env values are kept.
# -EnvOnly fills in .env and installs nothing.
param([switch]$EnvOnly)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent

function New-Secret {
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($bytes)
    $rng.Dispose()
    # The prefix satisfies SQL Server's password complexity rule.
    'Aa1' + (($bytes | ForEach-Object { $_.ToString('x2') }) -join '')
}

$envFile = Join-Path $root '.env'
$current = ''
if (Test-Path $envFile) { $current = [IO.File]::ReadAllText($envFile) }
$wanted = [ordered]@{
    ERP_ENVIRONMENT    = 'local'
    ERP_JWT_SECRET     = New-Secret
    ERP_MODEL_PROVIDER = 'mock'
    ERP_OTEL_CONSOLE   = 'false'
    ERP_SQLSERVER_TRUST_CERTIFICATE = 'true'
    ERP_JCDS_PASSWORD               = New-Secret
    ERP_REGISTRY_NORTHSTAR_PASSWORD = New-Secret
    ERP_REGISTRY_BLUEWAKE_PASSWORD  = New-Secret
    ERP_SQL_NORTHSTAR_PASSWORD      = New-Secret
    ERP_SQL_BLUEWAKE_PASSWORD       = New-Secret
    ERP_KNOWLEDGE_NORTHSTAR_PASSWORD = New-Secret
    ERP_KNOWLEDGE_BLUEWAKE_PASSWORD  = New-Secret
    MONGO_ROOT_PASSWORD             = New-Secret
    MONGO_KEYFILE_SECRET            = New-Secret
    SQLSERVER_PASSWORD = New-Secret
    RABBITMQ_PASSWORD  = New-Secret
    POSTGRES_PASSWORD  = New-Secret
}
$added = @()
foreach ($key in $wanted.Keys) {
    if ($current -notmatch "(?m)^\s*$key\s*=") {
        if ($current -and -not $current.EndsWith("`n")) { $current += "`r`n" }
        $current += "$key=$($wanted[$key])`r`n"
        $added += $key
    }
}
if ($added) {
    [IO.File]::WriteAllText($envFile, $current)
    Write-Host "Added to .env: $($added -join ', ')"
} else {
    Write-Host '.env already has every setting.'
}

if ($EnvOnly) { return }

$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    py -3.13 -m venv (Join-Path $root '.venv')
    if ($LASTEXITCODE) { throw 'Could not create .venv. Is Python 3.13 installed?' }
}
Push-Location (Join-Path $root 'backend')
try {
    & $python -m pip install --disable-pip-version-check -q --require-hashes -r requirements-dev.lock
    if ($LASTEXITCODE) { throw 'Backend install failed.' }
    & $python -m pip install --disable-pip-version-check -q --no-deps -e .
    if ($LASTEXITCODE) { throw 'Backend install failed.' }
    # About 65 MB, once. Afterwards everything runs without the internet.
    & $python -m app.embeddings
    if ($LASTEXITCODE) { throw 'Could not download the embedding model.' }
} finally { Pop-Location }
Push-Location (Join-Path $root 'frontend')
try {
    npm.cmd ci --no-fund --no-audit
    if ($LASTEXITCODE) { throw 'Frontend install failed.' }
} finally { Pop-Location }
Write-Host 'Setup complete.'
