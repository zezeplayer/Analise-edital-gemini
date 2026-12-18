# Instalacao do sistema de editais (Windows).
# Uso: powershell -ExecutionPolicy Bypass -File scripts\instalar.ps1
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

$env:Path = [System.Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path","User")

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Host "Python nao encontrado. Instalando Python 3.12 via winget..."
    winget install --id Python.Python.3.12 --exact --silent --accept-package-agreements --accept-source-agreements
    $env:Path = [System.Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path","User")
}

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    python -m venv .venv
}
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host ".env criado a partir de .env.example - preencha GEMINI_API_KEY."
} else {
    Write-Host ".env ja existe, mantido."
}

Write-Host ""
Write-Host "Proximos passos (ver README.md):"
Write-Host "1) Coloque sua chave do Gemini em GEMINI_API_KEY no .env"
Write-Host "2) Baixe credentials.json da conta de servico do Google e coloque nesta pasta"
Write-Host "3) Compartilhe a planilha (Editor) com o e-mail da conta de servico"
Write-Host "4) Rode: powershell -ExecutionPolicy Bypass -File scripts\iniciar.ps1"
Write-Host "5) Opcional: scripts\instalar_tarefa_agendada.ps1 (inicia junto com o Windows)"
