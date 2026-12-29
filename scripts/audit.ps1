# Checks every installed library against the public lists of known security problems.
# -Lock first writes new lock files from backend\pyproject.toml.
# Only the names and versions of public packages are sent, to PyPI and npm.
param([switch]$Lock)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$tools = Join-Path $root '.venv-tools'  # Apart, so the project's own packages stay as locked.
if (-not (Test-Path $tools)) {
    py -3.13 -m venv $tools
    & "$tools\Scripts\python.exe" -m pip install --disable-pip-version-check -q uv==0.14.0 pip-audit==2.10.1
    if ($LASTEXITCODE) { throw 'Could not install the audit tools.' }
}
$failed = $false
Push-Location (Join-Path $root 'backend')
try {
    if ($Lock) {
        $options = @('pip', 'compile', 'pyproject.toml', '-q', '--universal', '--python-version', '3.13', '--generate-hashes', '--custom-compile-command', 'scripts\audit.ps1 -Lock')
        & "$tools\Scripts\uv.exe" @options -o requirements.lock
        if ($LASTEXITCODE) { throw 'Could not lock the packages.' }
        & "$tools\Scripts\uv.exe" @options --extra dev -o requirements-dev.lock
        if ($LASTEXITCODE) { throw 'Could not lock the packages.' }
    }
    # Reviewed on 2026-12-29: a crash in Pillow's ImageMath, with no fixed release yet. Pillow
    # only comes with fastembed, and nothing here or in the libraries calls ImageMath.
    $accepted = 'CVE-2026-137940'
    Write-Host "Python packages (accepted after review: $accepted)"
    & "$tools\Scripts\pip-audit.exe" --require-hashes --disable-pip -r requirements-dev.lock --ignore-vuln $accepted
    if ($LASTEXITCODE) { $failed = $true }
} finally { Pop-Location }
Push-Location (Join-Path $root 'frontend')
try {
    Write-Host 'Web packages'
    npm.cmd audit
    if ($LASTEXITCODE) { $failed = $true }
} finally { Pop-Location }
if ($failed) { Write-Host 'PROBLEMS FOUND'; exit 1 }
Write-Host 'NO KNOWN PROBLEMS'
