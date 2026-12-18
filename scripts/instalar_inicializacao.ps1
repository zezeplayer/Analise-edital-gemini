# Coloca o painel dos editais para iniciar junto com o Windows (logon do usuario atual),
# sem precisar de administrador: cria um atalho na pasta "Inicializar" do Windows.
# Instalar:  powershell -ExecutionPolicy Bypass -File scripts\instalar_inicializacao.ps1
# Remover:   powershell -ExecutionPolicy Bypass -File scripts\instalar_inicializacao.ps1 -Remover
param([switch]$Remover)
$ErrorActionPreference = "Stop"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$StartupFolder = [Environment]::GetFolderPath("Startup")
$ShortcutPath = Join-Path $StartupFolder "EditaisSheets.lnk"

if ($Remover) {
    if (Test-Path $ShortcutPath) {
        Remove-Item $ShortcutPath -Force
        Write-Host "Inicializacao automatica removida: $ShortcutPath"
    } else {
        Write-Host "Nenhum atalho encontrado em $ShortcutPath (nada a remover)."
    }
    return
}

$Iniciar = Join-Path $Root "scripts\iniciar.ps1"
$PowerShellExe = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"

$Shell = New-Object -ComObject WScript.Shell
$Shortcut = $Shell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $PowerShellExe
$Shortcut.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$Iniciar`""
$Shortcut.WorkingDirectory = $Root
$Shortcut.WindowStyle = 7
$Shortcut.Description = "Painel local de lancamento de editais no Google Sheets (http://127.0.0.1:8000)"
$Shortcut.Save()

Write-Host "OK: inicializacao com o Windows configurada."
Write-Host "Atalho: $ShortcutPath"
Write-Host "O servidor sobe automaticamente no proximo logon (janela oculta)."
Write-Host "Para remover: powershell -ExecutionPolicy Bypass -File scripts\instalar_inicializacao.ps1 -Remover"
