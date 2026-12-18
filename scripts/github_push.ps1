# Envia o CODIGO/DOCUMENTACAO para um repositorio PRIVADO no GitHub.
# Dados (data/), planilha e SEGREDOS (.env, credentials.json) ficam fora do repo
# por construcao (.gitignore) e este script bloqueia qualquer tentativa de inclui-los.
#
# Primeira vez (uma vez so, interativo no seu navegador):
#   gh auth login
#   git config user.name "Seu Nome"
#   git config user.email "seu-email@dominio"
# Depois, com repositorio remoto criado (ou pelo gh), para enviar:
#   powershell -ExecutionPolicy Bypass -File scripts\github_push.ps1
param([string]$Mensagem)
$ErrorActionPreference = "Stop"

$Root = if ($PSScriptRoot) { Split-Path $PSScriptRoot -Parent } else { (Get-Location).Path }
Set-Location $Root
$env:Path = [System.Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path","User")

if (-not (Test-Path ".git")) {
    Write-Error "Esta pasta ainda nao e um repositorio git. Rode: git init -b main"
    exit 1
}
if (-not (git config user.name)) {
    Write-Error "Defina sua identidade antes: git config user.name `"Seu Nome`" e git config user.email `"voce@dominio`""
    exit 1
}

git add -A
$staged = @(git diff --cached --name-only)
$bloqueados = @($staged | Where-Object { $_ -match '(^|/)\.env$' -or $_ -match 'credentials.*\.json$' -or $_ -match '^data/' -or $_ -match '^\.venv/' })
if ($bloqueados.Count -gt 0) {
    git reset | Out-Null
    Write-Error ("BLOQUEADO: arquivos sensiveis entrariam no commit: " + ($bloqueados -join ", "))
    exit 1
}

if ($staged.Count -gt 0) {
    if (-not $Mensagem) { $Mensagem = "backup(codigo): " + (Get-Date -Format "yyyyMMdd-HHmmss") }
    git commit -m $Mensagem | Out-Null
    Write-Host "Commit criado: $Mensagem ($($staged.Count) arquivo(s))"
} else {
    Write-Host "Nenhuma alteracao de codigo para enviar."
}

$remotes = @(git remote 2>$null)
$origin = if ($remotes -contains "origin") { git remote get-url origin } else { $null }
if (-not $origin) {
    $prevEAP = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    gh auth status *> $null
    $logado = ($LASTEXITCODE -eq 0)
    $ErrorActionPreference = $prevEAP
    if ($logado) {
        Write-Host "Criando repositorio PRIVADO projeto-IA no GitHub e enviando..."
        gh repo create projeto-IA --private --source=. --push
        Write-Host "Pronto: repositorio privado criado e enviado."
    } else {
        Write-Host "Ainda falta o vinculo com o GitHub (faca uma vez):"
        Write-Host "  1) gh auth login"
        Write-Host "  2) git config user.name `"Seu Nome`" ; git config user.email `"voce@dominio`""
        Write-Host "  3) rode este script de novo (ele cria o repo privado projeto-IA e envia)"
        Write-Host "  Alternativa manual: crie o repo vazio em https://github.com/new (PRIVADO), depois:"
        Write-Host "  git remote add origin https://github.com/SEU-USUARIO/projeto-IA.git ; git push -u origin main"
        exit 2
    }
} else {
    git push -u origin main
    Write-Host "Push concluido para o GitHub (codigo/docs; dados e segredos ficam fora)."
}
