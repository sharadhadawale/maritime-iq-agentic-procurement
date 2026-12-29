# Measures the delivery-delay model for both clients and writes data\evaluation\delivery-model.json.
# It only reads the ERP and changes no prediction. Takes less than a minute.
#   .\scripts\train.ps1 --activate northstar --by "Your Name"   uses a model, if it passed
#   .\scripts\train.ps1 --retire northstar --by "Your Name"     goes back to the baseline
$root = Split-Path $PSScriptRoot -Parent
Push-Location (Join-Path $root 'backend')
try {
    & (Join-Path $root '.venv\Scripts\python.exe') -m training.delay @args
    $code = $LASTEXITCODE
} finally { Pop-Location }
exit $code
