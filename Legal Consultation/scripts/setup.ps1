# -*- coding: utf-8 -*-
<#
.SYNOPSIS
    一键初始化：建 venv、装依赖、跑离线自检。

.DESCRIPTION
    优先使用 py -3.12（文档推荐），没有则退回 py -3.14 / py -3.11。
    阶段一依赖全是纯 Python，3.11~3.14 均可。

.EXAMPLE
    pwsh -File scripts\setup.ps1
    pwsh -File scripts\setup.ps1 -Python "A:\python\python.exe"
#>
[CmdletBinding()]
param(
    [string]$Python,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
Write-Host "项目根目录：$root" -ForegroundColor Cyan

# ---------- 1. 选解释器 ----------
# 优先 3.12（文档推荐），其次 3.11 / 3.13，最后任意 3.x。
# 注意：py 启动器可能注册了已失效的路径（本机就踩过这个坑），
# 所以每个候选都必须实机验证能跑起来才算数。

# 安全地跑一个外部命令：本机 py 启动器会往 stderr 打
# "No suitable Python runtime found"，在 $ErrorActionPreference='Stop'
# 下会被升级成终止错误，把整个脚本打断。这里必须临时降级。
#
# ⚠️ 参数名必须是 $Arguments，绝不能叫 $Args：
# $Args 是 PowerShell 的自动变量，同名参数会导致绑定拿不到值（实测 Count=0），
# 于是 `& $Exe @Args` 变成不带任何参数的裸调用 —— 对 py 来说就是打开交互式
# REPL 并永远挂住，整个脚本静默卡死。
function Invoke-Quiet {
    param([string]$Exe, [string[]]$Arguments)
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = & $Exe @Arguments 2>$null
        $code = $LASTEXITCODE
        return [pscustomobject]@{ Out = ($out | Out-String).Trim(); Code = $code }
    } catch {
        return [pscustomobject]@{ Out = ''; Code = 1 }
    } finally {
        $ErrorActionPreference = $old
    }
}

function Resolve-BasePython {
    param([string]$Explicit)

    if ($Explicit) {
        if (-not (Test-Path $Explicit)) { throw "指定的解释器不存在：$Explicit" }
        return $Explicit
    }

    $candidates = [System.Collections.Generic.List[string]]::new()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($v in '3.12', '3.11', '3.13', '3.14', '3.10') {
            $r = Invoke-Quiet -Exe 'py' -Arguments @("-$v", '-c',
                 'import sys;print(sys.executable)')
            if ($r.Code -eq 0 -and $r.Out -and (Test-Path $r.Out)) {
                $candidates.Add($r.Out)
            }
        }
    }
    $g = Get-Command python -ErrorAction SilentlyContinue
    if ($g) { $candidates.Add($g.Source) }
    foreach ($p in 'A:\Python\Python312\python.exe',
                   "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
                   "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
                   'A:\python\python314\python.exe', 'C:\Python312\python.exe') {
        if (Test-Path $p) { $candidates.Add($p) }
    }

    $found = [System.Collections.Generic.List[object]]::new()
    foreach ($c in ($candidates | Select-Object -Unique)) {
        if (-not (Test-Path $c)) { continue }
        $r = Invoke-Quiet -Exe $c -Arguments @('-c',
             "import sys;print('%d.%d.%d'%sys.version_info[:3])")
        if ($r.Code -ne 0 -or -not $r.Out) { continue }
        $parts = $r.Out.Split('.')
        $found.Add([pscustomobject]@{
            Path  = $c
            Ver   = $r.Out
            Major = [int]$parts[0]
            Minor = [int]$parts[1]
        })
    }
    if ($found.Count -eq 0) {
        throw ("找不到可用的 Python 解释器。`n" +
               "  安装 3.12：winget install --id Python.Python.3.12 -e --accept-source-agreements --accept-package-agreements`n" +
               "  或指定现有解释器：powershell -File scripts\setup.ps1 -Python <python.exe 路径>")
    }

    $preferred = $found | Where-Object { $_.Major -eq 3 -and $_.Minor -eq 12 } |
                 Select-Object -First 1
    if ($preferred) {
        Write-Host "找到 Python $($preferred.Ver)（文档推荐版本）" -ForegroundColor Green
        return $preferred.Path
    }
    $best = $found | Sort-Object Minor -Descending | Select-Object -First 1
    Write-Host "未找到 Python 3.12，退回 Python $($best.Ver)" -ForegroundColor Yellow
    Write-Host "  （阶段一依赖为纯 Python，3.11~3.14 均可；如要走 torch 路线请再装 3.12）" -ForegroundColor DarkGray
    return $best.Path
}

$base = Resolve-BasePython -Explicit $Python
$ver = & $base --version 2>&1
Write-Host "使用解释器：$base ($ver)" -ForegroundColor Green

# ---------- 2. 建 venv ----------
if ($Force -and (Test-Path '.venv')) {
    Write-Host "删除旧的 .venv …" -ForegroundColor Yellow
    Remove-Item -Recurse -Force '.venv'
}
if (-not (Test-Path '.venv\Scripts\python.exe')) {
    Write-Host "创建虚拟环境 .venv …" -ForegroundColor Cyan
    & $base -m venv .venv
    if ($LASTEXITCODE -ne 0) {
        # ensurepip 在受限环境下可能因临时目录被拒而失败，退一步不带 pip 建
        Write-Host "标准 venv 创建失败，改用 --without-pip 并手动补 pip …" -ForegroundColor Yellow
        if (Test-Path '.venv') { Remove-Item -Recurse -Force '.venv' }
        & $base -m venv .venv --without-pip
        if ($LASTEXITCODE -ne 0) { throw "venv 创建失败" }

        $sp = Join-Path $root '.venv\Lib\site-packages'
        $baseSp = Join-Path (Split-Path $base) 'Lib\site-packages'
        if (Test-Path (Join-Path $baseSp 'pip')) {
            Copy-Item (Join-Path $baseSp 'pip') -Destination $sp -Recurse -Force
            Get-ChildItem $baseSp -Filter 'pip-*.dist-info' -Directory -ErrorAction SilentlyContinue |
                ForEach-Object { Copy-Item $_.FullName -Destination $sp -Recurse -Force }
        }
    }
} else {
    Write-Host ".venv 已存在，跳过创建（-Force 可重建）" -ForegroundColor DarkGray
}

$venvPy = Join-Path $root '.venv\Scripts\python.exe'

# ---------- 3. 装依赖 ----------
# 受限环境下 pip 的解包临时目录可能被拒绝写入，所以：
#   ① 把 TEMP 指向工作区内已存在的目录（避开系统临时目录的限制）
#   ② pip 仍然失败就回退到 bootstrap_deps.ps1（自己下 wheel 并解压）
$tmpDir = Join-Path $root 'artifacts\tmp'
New-Item -ItemType Directory -Force -Path $tmpDir | Out-Null
$env:TEMP = $tmpDir
$env:TMP = $tmpDir

Write-Host "安装依赖（httpx + jieba）…" -ForegroundColor Cyan
& $venvPy -m pip install --no-input --disable-pip-version-check -r requirements.txt
$pipOk = ($LASTEXITCODE -eq 0)

if (-not $pipOk) {
    Write-Host "pip 安装失败，回退到无 pip 方案（下载 wheel 后直接解压）…" -ForegroundColor Yellow
    & (Join-Path $PSScriptRoot 'bootstrap_deps.ps1')
    if ($LASTEXITCODE -ne 0) { throw "依赖安装失败：pip 与 bootstrap 都没成功" }
}

# ---------- 4. 离线自检 ----------
Write-Host "`n运行离线自检 …" -ForegroundColor Cyan
& $venvPy -m tests.test_offline
$rc = $LASTEXITCODE

Write-Host ""
if ($rc -eq 0) {
    Write-Host "✅ 骨架就绪。" -ForegroundColor Green
    Write-Host "   下一步装 Ollama 并拉模型："
    Write-Host "     winget install --id Ollama.Ollama -e --accept-source-agreements --accept-package-agreements"
    Write-Host "     ollama pull qwen2.5:3b-instruct"
    Write-Host "   然后运行： .\scripts\run.ps1 `"我借给朋友10万，到现在没还……`""
} else {
    Write-Host "❌ 自检未通过，请检查上面的 ❌ 项。" -ForegroundColor Red
}
exit $rc
