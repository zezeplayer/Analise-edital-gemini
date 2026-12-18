# Inicia o painel web em http://127.0.0.1:8000 (somente local)
# Uso (a partir da pasta do projeto):
#   powershell -ExecutionPolicy Bypass -File scripts\iniciar.ps1
$Root = if ($PSScriptRoot) { Split-Path $PSScriptRoot -Parent } else { (Get-Location).Path }
Set-Location $Root

if (-not (Test-Path (Join-Path $Root ".venv\Scripts\python.exe"))) {
    Write-Error "Ambiente nao criado em $Root. Rode antes, da pasta do projeto: powershell -ExecutionPolicy Bypass -File scripts\instalar.ps1"
    exit 1
}

$emUso = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() |
    Where-Object { $_.Port -eq 8000 }
if ($emUso) {
    Write-Host "A porta 8000 ja esta em uso: o painel provavelmente JA esta rodando."
    Write-Host "Abra http://127.0.0.1:8000 no navegador. Para reiniciar, feche a janela do servidor anterior e rode este comando de novo."
    exit 0
}

Write-Host "Iniciando o painel em http://127.0.0.1:8000 (feche com Ctrl+C)"
& (Join-Path $Root ".venv\Scripts\python.exe") -m uvicorn app.main:app --host 127.0.0.1 --port 8000
