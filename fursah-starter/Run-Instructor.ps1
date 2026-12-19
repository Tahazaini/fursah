[CmdletBinding()]
param([switch]$Live, [switch]$Trace)
$ErrorActionPreference = 'Stop'
$runtime = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
$backend = Join-Path $PSScriptRoot 'backend'
$frontend = Join-Path $PSScriptRoot 'frontend'

if (-not (Test-Path $runtime)) {
    python -m venv (Join-Path $PSScriptRoot '.venv')
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python environment.' }
}
& $runtime -m pip install --disable-pip-version-check -q -r (Join-Path $backend 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Could not install backend dependencies.' }

if ($Trace) {
    & $runtime -m pip install --disable-pip-version-check -q -r (Join-Path $backend 'requirements-observability.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Could not install the optional tracing dependencies.' }
}

Push-Location $frontend
try {
    if (-not (Test-Path 'node_modules/vite/bin/vite.js')) {
        npm.cmd ci --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { throw 'Could not install frontend dependencies.' }
    }
} finally { Pop-Location }

$previous = @{}
$configuration = @{
    FURSAH_EVALUATION_TIME = '2026-10-18T12:00:00+03:00'
    FURSAH_ALLOWED_ORIGINS = 'http://localhost:5173,http://127.0.0.1:5173'
}
if ($Trace) {
    $configuration.FURSAH_PHOENIX_ENABLED = 'true'
    $configuration.FURSAH_PHOENIX_INSTRUMENT = 'none'
}
if ($Live) {
    if (-not $env:OPENROUTER_API_KEY) {
        $configuration.OPENROUTER_API_KEY = [IO.File]::ReadAllText((Join-Path $env:LOCALAPPDATA 'FURSAH/openrouter.key')).Trim()
    }
}
try {
    foreach ($name in $configuration.Keys) {
        $previous[$name] = [Environment]::GetEnvironmentVariable($name)
        [Environment]::SetEnvironmentVariable($name,$configuration[$name])
    }
    Push-Location $backend
    try {
        & $runtime -m prepare
        if ($LASTEXITCODE -ne 0) { throw 'Could not prepare the dataset.' }
        $api = Start-Process -WindowStyle Hidden -FilePath $runtime -ArgumentList '-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8000' -WorkingDirectory $backend -PassThru
    } finally { Pop-Location }
    for ($attempt=0; $attempt -lt 30; $attempt++) {
        if ($api.HasExited) { throw 'Backend stopped during startup. Check whether port 8000 is in use.' }
        try { $up = Invoke-RestMethod 'http://127.0.0.1:8000/health' -TimeoutSec 1 } catch { $up = $null }
        if ($up) { break }
        Start-Sleep -Milliseconds 200
    }
    if (-not $up) { throw 'Backend did not start.' }
    if ($Live) {
        try { $ready = Invoke-RestMethod 'http://127.0.0.1:8000/ready' -TimeoutSec 5 } catch { $ready = $null }
        if ($ready.status -ne 'ready') { throw 'Backend readiness check failed. Check the OpenRouter key.' }
    }
    foreach ($name in @('OPENROUTER_API_KEY','FURSAH_MODEL_API_KEY')) {
        if (-not $previous.ContainsKey($name)) {
            $previous[$name] = [Environment]::GetEnvironmentVariable($name)
        }
        [Environment]::SetEnvironmentVariable($name,$null)
    }
    $mode = if ($Live) { 'live' } else { 'no model key' }
    Write-Host "FURSAH ($mode). Open http://127.0.0.1:5173 . Press Ctrl+C to stop."
    Push-Location $frontend
    try { & node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5173 --strictPort }
    finally { Pop-Location }
} finally {
    if ($api -and -not $api.HasExited) { $api.Kill(); $api.WaitForExit() }
    foreach ($name in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($name,$previous[$name])
    }
}
