# Zips the committed files only, so .env, .venv and node_modules can never get in.
param([string]$Phase = 'P5')
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
if (git -C $root status --porcelain) { throw 'Commit your changes first: the package holds committed files only.' }
$out = Join-Path $root 'dist'
New-Item -ItemType Directory -Force $out | Out-Null
$zip = Join-Path $out "maritime-erp-$Phase.zip"
git -C $root archive --format=zip --prefix="maritime-erp-$Phase/" -o $zip HEAD
if ($LASTEXITCODE) { throw 'Packaging failed.' }
Write-Host "Created $zip"
