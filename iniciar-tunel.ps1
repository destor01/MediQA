# MediQA - arranque con tunel https de Cloudflare (para probar la videollamada entre 2 laptops)
# Uso (PowerShell, en la carpeta mediqa):   .\iniciar-tunel.ps1
# Requisitos: Docker Desktop abierto y cloudflared instalado
#   winget install --id Cloudflare.cloudflared

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Get-Command cloudflared -ErrorAction SilentlyContinue)) {
    Write-Host "No se encontro cloudflared. Instalalo con:" -ForegroundColor Red
    Write-Host "  winget install --id Cloudflare.cloudflared" -ForegroundColor Yellow
    Write-Host "y abre una nueva ventana de PowerShell." -ForegroundColor Yellow
    exit 1
}

Write-Host "-> Levantando la base de datos (Docker)..." -ForegroundColor Cyan
docker compose up -d

Write-Host "-> Iniciando MediQA en otra ventana (puerto 8000)..." -ForegroundColor Cyan
$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }
Start-Process powershell -ArgumentList "-NoExit", "-Command",
    "Set-Location '$PSScriptRoot'; & '$py' -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000"

Start-Sleep -Seconds 4

Write-Host ""
Write-Host "-> Abriendo el tunel. Busca abajo la linea con https://....trycloudflare.com" -ForegroundColor Green
Write-Host "   Esa URL la usan LOS DOS (tu y tu companero). Para cerrar: Ctrl+C" -ForegroundColor Green
Write-Host ""
cloudflared tunnel --url http://localhost:8000
