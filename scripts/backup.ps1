# Backup completo da operacao para a pasta irma "<projeto>-backups"
# (banco de dados, planilha em CSV, segredos restritos, uploads e codigo).
# Uso, a partir da pasta do projeto:
#   powershell -ExecutionPolicy Bypass -File scripts\backup.ps1
$Root = if ($PSScriptRoot) { Split-Path $PSScriptRoot -Parent } else { (Get-Location).Path }
Set-Location $Root
$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    Write-Error "Ambiente nao criado em $Root. Rode antes: powershell -ExecutionPolicy Bypass -File scripts\instalar.ps1"
    exit 1
}
$env:PYTHONPATH = $Root
& $Python (Join-Path $Root "scripts\backup.py")
exit $LASTEXITCODE
