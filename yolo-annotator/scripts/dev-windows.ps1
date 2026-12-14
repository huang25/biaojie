$ErrorActionPreference = 'Stop'
$projectDir = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$pythonExe = Join-Path $projectDir '.venv\Scripts\python.exe'
$viteScript = Join-Path $projectDir 'frontend\node_modules\vite\bin\vite.js'
$runtimeDir = Join-Path $projectDir 'var'

if (-not (Test-Path $pythonExe) -or -not (Test-Path $viteScript)) {
    throw 'Install backend and frontend dependencies first; see README.md.'
}
foreach ($port in @(8000, 5173)) {
    if (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) {
        throw "Port $port is already in use. Stop the existing service before starting."
    }
}
New-Item -ItemType Directory -Force -Path $runtimeDir, (Join-Path $runtimeDir 'storage'), (Join-Path $runtimeDir 'staging') | Out-Null
$env:APP_ENV = 'development'
if (-not $env:POSTGRES_HOST) {
    $env:DATABASE_URL = 'sqlite:///' + (Join-Path $runtimeDir 'app.db').Replace('\', '/')
} else {
    Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
}
$env:STORAGE_BACKEND = 'local'
$env:STORAGE_ROOT = Join-Path $runtimeDir 'storage'
$env:STAGING_ROOT = Join-Path $runtimeDir 'staging'
$env:STORAGE_MASTER_KEY_FILE = Join-Path $runtimeDir 'local-storage-master.key'
if (-not (Test-Path $env:STORAGE_MASTER_KEY_FILE)) {
    throw 'Storage master key is missing. Restore the existing key before starting.'
}
$env:TASK_MODE = 'eager'
$env:SESSION_COOKIE_SECURE = 'false'
$env:BOOTSTRAP_ADMIN_USERNAME = if ($env:DEV_ADMIN_USERNAME) { $env:DEV_ADMIN_USERNAME } else { 'admin' }
$env:BOOTSTRAP_ADMIN_PASSWORD = if ($env:DEV_ADMIN_PASSWORD) { $env:DEV_ADMIN_PASSWORD } else { 'Annotate2026!' }
$env:PUBLIC_ORIGIN = 'http://127.0.0.1:5173'

$api = Start-Process -FilePath $pythonExe -ArgumentList '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000' -WorkingDirectory (Join-Path $projectDir 'backend') -WindowStyle Hidden -RedirectStandardOutput (Join-Path $runtimeDir 'api.out.log') -RedirectStandardError (Join-Path $runtimeDir 'api.err.log') -PassThru
try {
    $nodeExe = (Get-Command node.exe -ErrorAction Stop).Source
    $web = Start-Process -FilePath $nodeExe -ArgumentList @('"' + $viteScript + '"', '--host', '127.0.0.1', '--port', '5173', '--strictPort') -WorkingDirectory (Join-Path $projectDir 'frontend') -WindowStyle Hidden -RedirectStandardOutput (Join-Path $runtimeDir 'web.out.log') -RedirectStandardError (Join-Path $runtimeDir 'web.err.log') -PassThru
} catch {
    Stop-Process -Id $api.Id -ErrorAction SilentlyContinue
    throw
}
Write-Output "Started backend PID $($api.Id) and frontend PID $($web.Id)."
Write-Output 'URL: http://127.0.0.1:5173'
Write-Output "Logs: $runtimeDir"
Write-Output "Stop: Stop-Process -Id $($api.Id),$($web.Id)"
