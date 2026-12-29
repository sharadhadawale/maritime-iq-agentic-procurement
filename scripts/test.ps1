# Runs every check, side by side. The three backend parts use separate test databases,
# so they need the Docker services but never touch the demo data.
$root = Split-Path $PSScriptRoot -Parent
# The OCR tests need Tesseract's English data. The backend image already has it.
$language = Join-Path $root '.tessdata\eng.traineddata'
if (-not (Test-Path $language)) {
    $docker = 'C:\Program Files\Docker\Docker\resources\bin'
    if (-not (Get-Command docker -ErrorAction SilentlyContinue) -and (Test-Path $docker)) { $env:Path += ";$docker" }
    New-Item -ItemType Directory -Force (Split-Path $language) | Out-Null
    docker compose --project-directory $root cp worker:/usr/share/tesseract-ocr/5/tessdata/eng.traineddata $language
    if ($LASTEXITCODE) { Write-Host 'No OCR data: start the Docker services first, or the OCR tests are skipped.' }
}
$backend = Start-Job -ArgumentList $root -ScriptBlock {
    param($root)
    Set-Location (Join-Path $root 'backend')
    $python = Join-Path $root '.venv\Scripts\python.exe'
    $failed = $false
    & $python -m ruff check .;          if ($LASTEXITCODE) { $failed = $true }
    & $python -m ruff format --check .; if ($LASTEXITCODE) { $failed = $true }
    $env:ERP_TEST_PREFIX = 'testa_'
    & $python -m pytest --ignore tests/test_workflows.py --ignore tests/test_workflows_documents.py; if ($LASTEXITCODE) { $failed = $true }
    if ($failed) { throw 'Backend checks failed.' }
}
$workflows = Start-Job -ArgumentList $root -ScriptBlock {
    param($root)
    Set-Location (Join-Path $root 'backend')
    $env:ERP_TEST_PREFIX = 'testb_'
    & (Join-Path $root '.venv\Scripts\python.exe') -m pytest tests/test_workflows.py --show-capture=no
    if ($LASTEXITCODE) { throw 'Workflow tests failed.' }
}
$documents = Start-Job -ArgumentList $root -ScriptBlock {
    param($root)
    Set-Location (Join-Path $root 'backend')
    $env:ERP_TEST_PREFIX = 'testc_'
    & (Join-Path $root '.venv\Scripts\python.exe') -m pytest tests/test_workflows_documents.py --show-capture=no
    if ($LASTEXITCODE) { throw 'Document workflow tests failed.' }
}
$frontend = Start-Job -ArgumentList $root -ScriptBlock {
    param($root)
    Set-Location (Join-Path $root 'frontend')
    $failed = $false
    npm.cmd test -- --watch=false; if ($LASTEXITCODE) { $failed = $true }
    npm.cmd run build;             if ($LASTEXITCODE) { $failed = $true }
    if ($failed) { throw 'Frontend checks failed.' }
}
$jobs = @($backend, $workflows, $documents, $frontend)
Wait-Job $jobs | Out-Null
foreach ($job in $jobs) { Receive-Job $job -ErrorAction Continue }
$failedJobs = @($jobs | Where-Object { $_.State -ne 'Completed' })
Remove-Job $jobs
if ($failedJobs.Count) { Write-Host 'CHECKS FAILED'; exit 1 }
Write-Host 'ALL CHECKS PASSED'
