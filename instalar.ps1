<#
Instala ou atualiza o Tzolkin Gestao no Windows. Rode na pasta do projeto:

    powershell -ExecutionPolicy Bypass -File .\instalar.ps1

  -Exemplos   preenche o app com dados de exemplo (so num banco vazio)
  -SemAtalho  nao cria os atalhos
  -SemAbrir   nao abre o app no fim

Pode ser repetido: seus dados, em data\, e suas chaves nao sao tocados.
#>
# Este arquivo fica sem acentos de proposito: o PowerShell 5.1 le .ps1 sem BOM em ANSI.
param([switch]$Exemplos, [switch]$SemAtalho, [switch]$SemAbrir)

$ErrorActionPreference = 'Stop'
$pasta = $PSScriptRoot
$python = Join-Path $pasta '.venv\Scripts\python.exe'

function Find-Python {
    foreach ($tentativa in @(@('py', '-3.13'), @('py', '-3.12'), @('py', '-3'), @('python'))) {
        $programa = Get-Command $tentativa[0] -ErrorAction SilentlyContinue
        if (-not $programa) { continue }
        $extra = @($tentativa | Select-Object -Skip 1)
        try {
            $achado = & $programa.Source @extra -c "import sys; print(sys.executable if sys.version_info >= (3, 12) else '')" 2>$null
        } catch { continue }
        if ($LASTEXITCODE -eq 0 -and $achado) { return "$achado".Trim() }
    }
}

function Invoke-Step([string]$Texto, [scriptblock]$Passo) {
    Write-Host $Texto
    & $Passo
    if ($LASTEXITCODE -ne 0) { throw "Parou em: $Texto" }
}

if (-not (Test-Path $python)) {
    $base = Find-Python
    if (-not $base) {
        Write-Host 'Falta o Python 3.12 ou mais novo. Instale com o comando abaixo, abra outro terminal e rode de novo:'
        Write-Host '    winget install Python.Python.3.12'
        exit 1
    }
    Invoke-Step '1/3 Preparando a pasta do app' { & $base -m venv (Join-Path $pasta '.venv') }
} else {
    Write-Host '1/3 A pasta do app ja existe: atualizando.'
}

Invoke-Step '2/3 Baixando as bibliotecas (um a dois minutos)' {
    & $python -m pip install --quiet --disable-pip-version-check -e "$pasta[desktop]"
}
if ($Exemplos) { Invoke-Step '    Dados de exemplo' { & $python -m gestao.seed } }

$app = Join-Path $pasta '.venv\Scripts\gestao-desktop.exe'
if ($SemAtalho) {
    Write-Host '3/3 Sem atalhos.'
} else {
    Write-Host '3/3 Criando os atalhos'
    $shell = New-Object -ComObject WScript.Shell
    foreach ($lugar in 'Desktop', 'Programs') {
        $atalho = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath($lugar)) 'Tzolkin Gestao.lnk'))
        $atalho.TargetPath = $app
        $atalho.WorkingDirectory = $pasta
        $atalho.IconLocation = Join-Path $pasta 'assets\tzolkin.ico'
        $atalho.Save()
    }
}

Write-Host ''
Write-Host 'Pronto. No app, abra Integracoes e toque em "Ver o que falta configurar".'
if (-not $SemAbrir) { Start-Process $app -WorkingDirectory $pasta }
