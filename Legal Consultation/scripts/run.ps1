# -*- coding: utf-8 -*-
<#
.SYNOPSIS
    跑一次咨询分析（Windows 启动入口）。

.EXAMPLE
    .\scripts\run.ps1 "去年3月我借给朋友10万，说好3个月还，到现在没还"
    .\scripts\run.ps1 -File .\tests\sample_query.txt
    .\scripts\run.ps1 -Check          # 环境自检
    .\scripts\run.ps1 -Search "催告 返还"   # 只跑检索，不调模型
    .\scripts\run.ps1                 # 交互模式
#>
[CmdletBinding(DefaultParameterSetName = 'Query')]
param(
    [Parameter(ParameterSetName = 'Query', Position = 0, ValueFromRemainingArguments = $true)]
    [string[]]$Query,

    [Parameter(ParameterSetName = 'File', Mandatory = $true)]
    [string]$File,

    [Parameter(ParameterSetName = 'Check', Mandatory = $true)]
    [switch]$Check,

    [Parameter(ParameterSetName = 'Search', Mandatory = $true)]
    [string]$Search,

    [Parameter(ParameterSetName = 'Interactive', Mandatory = $true)]
    [switch]$Interactive,

    [Parameter(ParameterSetName = 'Consistency', Mandatory = $true)]
    [switch]$Consistency,

    # 下面三个只配合 -Consistency 使用
    [int]$N = 5,
    [string]$Question,
    [string]$Watch,

    [string]$Model
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$venvPy = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $venvPy)) {
    Write-Host "❌ 还没建虚拟环境。请先运行： .\scripts\setup.ps1" -ForegroundColor Red
    exit 1
}

# -Consistency：同案例跑 N 次，量出模型自身的波动。
# 为什么必须留着这条路：本机带 format 时输出不可复现（seed 和 temperature=0
# 都救不回来，见 mvp/config.py 里 SEED 那段说明），所以"改前跑一次 vs 改后跑
# 一次"分不出改动效果和采样噪声。改提示词 / 改检索后请一律走这个。
if ($Consistency) {
    # -u：不缓冲。这个命令要跑几分钟，被重定向到日志时若不关缓冲，
    # 进度会一直看不到、直到整个跑完才吐出来（踩过一次）。
    $cArgs = @('-u', '-m', 'tools.consistency', '-N', $N)
    if ($Model)    { $cArgs += @('-Model', $Model) }
    if ($Question) { $cArgs += @('-Q', $Question) }
    if ($Watch)    { $cArgs += @('-W', $Watch) }
    & $venvPy @cArgs
    exit $LASTEXITCODE
}

$cliArgs = @('-m', 'mvp.cli')
if ($Model)       { $cliArgs += @('--model', $Model) }
if ($Check)       { $cliArgs += '--check' }
elseif ($Search)  { $cliArgs += @('--search', $Search) }
elseif ($File)    { $cliArgs += @('-f', (Resolve-Path $File).Path) }
elseif ($Query)   { $cliArgs += ($Query -join ' ') }
# Interactive：不加参数即进入交互模式

& $venvPy @cliArgs
exit $LASTEXITCODE
