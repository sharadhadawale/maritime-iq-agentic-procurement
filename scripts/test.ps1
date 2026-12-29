# Runs every check. The backend and frontend run side by side.
$root = Split-Path $PSScriptRoot -Parent
$backend = Start-Job -ArgumentList $root -ScriptBlock {
    param($root)
    Set-Location (Join-Path $root 'backend')
    $python = Join-Path $root '.venv\Scripts\python.exe'
    $failed = $false
    & $python -m ruff check .;          if ($LASTEXITCODE) { $failed = $true }
    & $python -m ruff format --check .; if ($LASTEXITCODE) { $failed = $true }
    & $python -m pytest;                if ($LASTEXITCODE) { $failed = $true }
    if ($failed) { throw 'Backend checks failed.' }
}
$frontend = Start-Job -ArgumentList $root -ScriptBlock {
    param($root)
    Set-Location (Join-Path $root 'frontend')
    $failed = $false
    npm.cmd test -- --watch=false; if ($LASTEXITCODE) { $failed = $true }
    npm.cmd run build;             if ($LASTEXITCODE) { $failed = $true }
    if ($failed) { throw 'Frontend checks failed.' }
}
$jobs = @($backend, $frontend)
Wait-Job $jobs | Out-Null
foreach ($job in $jobs) { Receive-Job $job -ErrorAction Continue }
$failedJobs = @($jobs | Where-Object { $_.State -ne 'Completed' })
Remove-Job $jobs
if ($failedJobs.Count) { Write-Host 'CHECKS FAILED'; exit 1 }
Write-Host 'ALL CHECKS PASSED'
