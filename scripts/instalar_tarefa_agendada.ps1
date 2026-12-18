# Registra a abertura automatica junto com o logon do Windows (substitui Docker/NSSM).
# Instalar:    powershell -ExecutionPolicy Bypass -File scripts\instalar_tarefa_agendada.ps1
# Remover:     powershell -ExecutionPolicy Bypass -File scripts\instalar_tarefa_agendada.ps1 -Remover
param([switch]$Remover)
$ErrorActionPreference = "Stop"
$TaskName = "EditaisSheets-Gemini"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

if ($Remover) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Tarefa '$TaskName' removida."
    return
}

$Iniciar = Join-Path $Root "scripts\iniciar.ps1"
$Action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$Iniciar`"" `
    -WorkingDirectory $Root
$Trigger = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 0)
try {
    Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings `
        -Description "Painel local de lancamento de editais no Google Sheets (http://127.0.0.1:8000)" -Force | Out-Null
} catch {
    Write-Error ("Sem permissao para registrar a tarefa ({0}). Feche esta janela, abra o PowerShell como Administrador e rode este script novamente." -f $_.Exception.Message)
    exit 1
}
Write-Host "Tarefa '$TaskName' registrada: o painel sobe no proximo logon."
Write-Host "Para subir agora:  Start-ScheduledTask -TaskName $TaskName"
