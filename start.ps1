$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
    Write-Host "Node.js 18+ was not found. Install Node.js first." -ForegroundColor Red
    exit 1
}

if (-not (Test-Path -LiteralPath "editor\dist\index.html")) {
    Write-Host "Building Vue editor (first run only)..." -ForegroundColor Cyan
    Push-Location -LiteralPath "editor"
    try {
        if (!(Test-Path "node_modules\vite")) { & npm.cmd ci; if ($LASTEXITCODE) { throw "npm ci failed" } }
        & npm.cmd run build
        if ($LASTEXITCODE) { throw "Editor build failed" }
    } finally { Pop-Location }
}

$port = if ($env:OHCG_PORT) { $env:OHCG_PORT } else { "8080" }
Write-Host ""
Write-Host "OHCG integrated platform: http://127.0.0.1:$port/" -ForegroundColor Green
Write-Host "  Editor + generator + tuning are in one page. Use 'Generate / Tune' in the header."
Write-Host "  Press Ctrl+C to stop."
Write-Host ""
& node server.js
