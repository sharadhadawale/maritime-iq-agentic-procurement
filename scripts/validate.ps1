# Checks the running Docker services, including an outage and recovery.
# It stops and restarts the local containers. No data is removed.
$root = Split-Path $PSScriptRoot -Parent
$docker = 'C:\Program Files\Docker\Docker\resources\bin'
if (-not (Get-Command docker -ErrorAction SilentlyContinue) -and (Test-Path $docker)) { $env:Path += ";$docker" }
& (Join-Path $root '.venv\Scripts\python.exe') (Join-Path $PSScriptRoot 'validate.py')
exit $LASTEXITCODE
