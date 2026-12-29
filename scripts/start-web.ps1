# Starts the development web server at http://localhost:4201, with live reload.
# The container already serves the finished app at http://localhost:4200.
$root = Split-Path $PSScriptRoot -Parent
Push-Location (Join-Path $root 'frontend')
try { npm.cmd start -- --port 4201 } finally { Pop-Location }
