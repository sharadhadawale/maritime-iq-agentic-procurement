# Starts the web app at http://localhost:4200. Start the API first.
$root = Split-Path $PSScriptRoot -Parent
Push-Location (Join-Path $root 'frontend')
try { npm.cmd start } finally { Pop-Location }
