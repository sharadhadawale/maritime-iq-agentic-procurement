# Runs every check. The backend parts use separate test databases, so they need the Docker
# services but never touch the demo data. They run side by side, except the benchmark, which
# comes last: together they need more memory than a computer with 16 GB has left.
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
$checks = Start-Job -ArgumentList $root -ScriptBlock {
    param($root)
    Set-Location (Join-Path $root 'backend')
    $python = Join-Path $root '.venv\Scripts\python.exe'
    $failed = $false
    & $python -m ruff check .;          if ($LASTEXITCODE) { $failed = $true }
    & $python -m ruff format --check .; if ($LASTEXITCODE) { $failed = $true }
    if ($failed) { throw 'Code style checks failed.' }
}
# One job for each test file with long workflows, and one for all other files.
$long = @('workflows', 'workflows_documents', 'workflows_knowledge', 'workflows_assistant', 'quality')
$files = $long | ForEach-Object { "tests/test_$_.py" }
$parts = @{ 'testa_' = @($files | ForEach-Object { "--ignore=$_" }) + '--ignore=tests/test_benchmark.py' }
$letter = [int][char]'b'
foreach ($file in $files) { $parts["test$([char]$letter)_"] = @($file); $letter++ }
$run = {
    param($root, $prefix, $arguments)
    Set-Location (Join-Path $root 'backend')
    $env:ERP_TEST_PREFIX = $prefix
    & (Join-Path $root '.venv\Scripts\python.exe') -m pytest --show-capture=no @arguments
    if ($LASTEXITCODE) { throw "Tests failed: $arguments" }
}
$tests = foreach ($part in $parts.GetEnumerator()) {
    Start-Job -Name $part.Key -ArgumentList $root, $part.Key, $part.Value -ScriptBlock $run
}
$frontend = Start-Job -ArgumentList $root -ScriptBlock {
    param($root)
    Set-Location (Join-Path $root 'frontend')
    $failed = $false
    npm.cmd test -- --watch=false; if ($LASTEXITCODE) { $failed = $true }
    npm.cmd run build;             if ($LASTEXITCODE) { $failed = $true }
    if ($failed) { throw 'Frontend checks failed.' }
}
$jobs = @($checks) + $tests + $frontend
Wait-Job $jobs | Out-Null
$last = Start-Job -ArgumentList $root, "test$([char]$letter)_", @('tests/test_benchmark.py') -ScriptBlock $run
Wait-Job $last | Out-Null
$jobs += $last
foreach ($job in $jobs) { Receive-Job $job -ErrorAction Continue }
$failedJobs = @($jobs | Where-Object { $_.State -ne 'Completed' })
Remove-Job $jobs
if ($failedJobs.Count) { Write-Host 'CHECKS FAILED'; exit 1 }
Write-Host 'ALL CHECKS PASSED'
