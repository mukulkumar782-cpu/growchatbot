# Start the FastAPI backend and the Vite frontend in two PowerShell windows.
# Usage (from the repository root):  .\run.ps1
$ErrorActionPreference = 'Stop'

$root = $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
$backend = Join-Path $root 'backend'
$frontend = Join-Path $root 'frontend'

if (-not (Test-Path -LiteralPath $python)) {
    throw "Python venv not found at $python. Run the setup steps in README.md first."
}
if (-not (Test-Path -LiteralPath (Join-Path $frontend 'node_modules'))) {
    throw "frontend/node_modules missing. Run 'npm install' in frontend/ first."
}
if (-not (Test-Path -LiteralPath (Join-Path $root 'storage\chroma'))) {
    Write-Warning "storage/chroma not found. Run the ingestion scripts (01 -> 02 -> 03) first, or chat will return no_answer."
}

$backendCmd = "Set-Location -LiteralPath '$backend'; & '$python' -m uvicorn app.main:app --host 127.0.0.1 --port 8000"
$frontendCmd = "Set-Location -LiteralPath '$frontend'; npm run dev -- --host 127.0.0.1"

Start-Process powershell -ArgumentList '-NoExit', '-Command', $backendCmd
Start-Process powershell -ArgumentList '-NoExit', '-Command', $frontendCmd

Write-Host "Backend : http://127.0.0.1:8000  (docs at /docs)"
Write-Host "Frontend: http://127.0.0.1:5173"
Write-Host "Close the two spawned windows to stop the demo."
