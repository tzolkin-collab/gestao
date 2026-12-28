<#
.SYNOPSIS
    Sincroniza o cofre (data/cofre) com o repo Git proprio dele.

.DESCRIPTION
    O app reescreve log.md e tracking.canvas a cada 5 min, entao o cofre vive
    sujo. Este script grava o que mudou, traz o que o celular mandou e manda o
    que o PC fez. Rodando sozinho a cada poucos minutos, o Obsidian do celular
    enxerga o cofre do PC quase ao vivo.

    Conflito nao e resolvido no chute: o rebase e desfeito, o estado volta ao
    que era e a linha fica no log para resolver a mao.

.PARAMETER Mensagem
    Texto do commit. Sem ele, "cofre: <data e hora>".

.PARAMETER SemRede
    So grava o que mudou aqui, sem falar com o remoto.

.EXAMPLE
    .\scripts\cofre-sync.ps1

.EXAMPLE
    # A cada 5 minutos, sem janela na tela: so o -WindowStyle Hidden ainda pisca uma (rodar uma vez para registrar):
    $acao = New-ScheduledTaskAction -Execute "conhost.exe" -Argument '--headless powershell.exe -NoProfile -WindowStyle Hidden -File "C:\caminho\gestao\scripts\cofre-sync.ps1"'
    $gatilho = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)
    Register-ScheduledTask -TaskName "Tzolkin cofre sync" -Action $acao -Trigger $gatilho -Description "Sincroniza o cofre da Tzolkin com o Git"
#>
[CmdletBinding()]
param(
    [string]$Mensagem,
    [switch]$SemRede
)

$ErrorActionPreference = "Stop"

$cofre = Join-Path (Split-Path $PSScriptRoot -Parent) "data\cofre"
if (-not (Test-Path (Join-Path $cofre ".git"))) {
    throw "O cofre em $cofre nao e um repo Git. Rode: git init nessa pasta."
}

$pastaLog = Join-Path $cofre ".gestao"
if (-not (Test-Path $pastaLog)) { New-Item -ItemType Directory -Path $pastaLog | Out-Null }
$arquivoLog = Join-Path $pastaLog "cofre-sync.log"

function Escrever([string]$texto) {
    $linha = "{0}  {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $texto
    Add-Content -Path $arquivoLog -Value $linha -Encoding utf8
    Write-Output $linha
}

# Uma rodada por vez: o agendador pode disparar de novo antes desta acabar.
$trava = Join-Path $pastaLog "cofre-sync.lock"
if (Test-Path $trava) {
    $idade = (Get-Date) - (Get-Item $trava).LastWriteTime
    if ($idade.TotalMinutes -lt 30) {
        Escrever "ja ha uma rodada em andamento ($([int]$idade.TotalMinutes) min); saindo."
        exit 0
    }
    Escrever "trava velha de $([int]$idade.TotalMinutes) min; assumindo que a rodada anterior morreu."
}
Set-Content -Path $trava -Value $PID -Encoding utf8

Push-Location $cofre
try {
    # 1. O que mudou aqui vira commit.
    $sujo = git status --porcelain
    if ($sujo) {
        $quantos = ($sujo | Measure-Object -Line).Lines
        if (-not $Mensagem) { $Mensagem = "cofre: " + (Get-Date -Format "yyyy-MM-dd HH:mm") }
        git add -A
        git commit --quiet -m $Mensagem
        if ($LASTEXITCODE -ne 0) { throw "git commit falhou." }
        Escrever "$quantos arquivo(s) gravado(s): $Mensagem"
    }

    if ($SemRede) { Escrever "modo sem rede: nada foi enviado."; exit 0 }

    $remoto = git remote
    if (-not $remoto) {
        Escrever "sem remoto configurado: o cofre tem historico aqui, mas nao sai do PC."
        exit 0
    }

    # 2. O que o celular mandou vem por cima, por rebase: o historico fica em linha.
    $antes = git rev-parse HEAD
    git fetch --quiet origin
    if ($LASTEXITCODE -ne 0) { Escrever "sem internet ou remoto fora do ar; fica para a proxima."; exit 0 }

    $ramo = git rev-parse --abbrev-ref HEAD
    $existeLa = git ls-remote --heads origin $ramo
    if ($existeLa) {
        git rebase --quiet "origin/$ramo"
        if ($LASTEXITCODE -ne 0) {
            git rebase --abort
            git reset --hard $antes
            Escrever "CONFLITO entre o PC e o celular: nada foi enviado e o cofre voltou ao estado anterior. Resolva a mao em $cofre."
            exit 1
        }
    }

    # 3. E o que o PC fez sobe.
    git push --quiet origin $ramo
    if ($LASTEXITCODE -ne 0) {
        Escrever "push recusado (provavel mudanca nova la); fica para a proxima rodada."
        exit 1
    }
    Escrever "em dia com o remoto ($ramo)."
}
finally {
    Pop-Location
    Remove-Item $trava -Force -ErrorAction SilentlyContinue
}
