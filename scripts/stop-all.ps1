<#
    停止本项目启动的服务：Java 网关(8080) + Python 分析服务(8000)。

    ★ **绝不动 Ollama(11434)** —— 这是本脚本最重要的一条约束。
      理由不是"它不属于本项目"，而是：Ollama 通常还在被别的东西用（编辑器插件、
      另一个终端里的实验、下载中的模型）。在这里顺手把它停掉，用户遇到的是
      "别的工具莫名其妙连不上模型"，而根本不会想到是这个脚本干的。
      所以下面有一道硬闸：任何端口号等于 11434 的一律拒绝操作。

    ★ 按**端口**找 PID，不按进程名杀。
      `Stop-Process -Name python` 会连带杀掉用户自己开的 python。端口是本项目
      唯一独占的东西。

    ★ 但"按端口"还不够 —— **还要确认那个 PID 真的是我们的服务**。
      这台机器上 8080 实测就被一个无关的 Tomcat 占着（同样是 java 进程）。
      只看端口就杀的话，脚本会安安静静地杀掉别人的服务。所以下面用**命令行**
      判断：网关的进程里带着本项目那个 jar 的路径，Python 的带着 uvicorn + api:app。
      对不上一律**拒绝**，要停得自己加 -Force。

    用法：
        powershell -ExecutionPolicy Bypass -File scripts\stop-all.ps1
        powershell ... -WhatIf          只看会停什么，不动手
        powershell ... -Force           停掉"看起来不像本项目"的进程
        powershell ... -GatewayPort 18080 -PythonPort 18000
#>
[CmdletBinding(SupportsShouldProcess, ConfirmImpact = 'Low')]
param(
    [int]$GracefulSeconds = 8,     # 先礼后兵：给优雅关闭留的秒数（网关配了 shutdown: graceful）
    [int]$GatewayPort = 8080,
    [int]$PythonPort = 8000,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'

# ★ -WhatIf 要自己处理，不能用 ShouldProcess 那把标准路子。
#   原因：SupportsShouldProcess 会把 $WhatIfPreference 设成 true，于是**所有**支持
#   它的 cmdlet 都开始喊话 —— Get-NetTCPConnection、Get-CimInstance、Get-Process 一个不落，
#   实测先刷出十几行 "WhatIf: 正在目标...上执行操作"，把真正要报告的内容埋掉了。
#   这里把它关掉，-WhatIf 表达成下面那个 $dry。**删掉这一行的话输出立刻变得没法看。**
$dry = $WhatIfPreference
$WhatIfPreference = $false

# ⚠️ 本文件必须是 **UTF-8 with BOM**。Windows PowerShell 5.1 把没有 BOM 的 .ps1
#    当 ANSI（本机是 GBK）读，中文注释会被拆成乱码字节，然后报一串
#    "非法字符 / 未结束的字符串"——错的位置和真正的原因隔几十行，极难查。
#    本仓库另外两个脚本（downloads\fix_py314_registry.ps1、start-ollama.ps1）
#    是干脆写成纯 ASCII 来规避同一件事的；这里选择保留中文注释，代价是必须带 BOM。

# ★ Ollama 的端口写在这里，只为让下面那道闸有据可依 —— 它**不在** $Targets 里。
$OLLAMA_PORT = 11434

function Say([string]$m) { Write-Host "[stop-all] $m" }
function Warn([string]$m) { Write-Host "[stop-all] 警告：$m" -ForegroundColor Yellow }

function Get-PortOwner([int]$Port) {
    $c = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($c) { return [int]($c | Select-Object -First 1).OwningProcess }
    return 0
}

function Get-CmdLine([int]$ProcId) {
    try {
        return (Get-CimInstance Win32_Process -Filter "ProcessId=$ProcId" -ErrorAction SilentlyContinue).CommandLine
    } catch { return $null }
}

# 本项目启动的进程长什么样。**用 jar 名 / 模块名，不用进程名** —— 进程名分辨不了
# "我们的 java"和"别人的 java"。
$Targets = @(
    @{
        Port = $GatewayPort; Name = 'Java 网关'
        # spring-boot fat jar 一定在自己的命令行里
        LooksLikeOurs = { param($cl) $cl -and $cl -match 'gateway-[\d.]+\.jar' }
    },
    @{
        Port = $PythonPort; Name = 'Python 分析服务'
        LooksLikeOurs = { param($cl) $cl -and $cl -match 'uvicorn' -and $cl -match 'api:app' }
    }
)

$stopped = 0
foreach ($t in $Targets) {
    if ($t.Port -eq $OLLAMA_PORT) {
        throw "内部错误：目标列表里出现了 $OLLAMA_PORT —— 这个脚本不应该停 Ollama。"
    }

    $procId = Get-PortOwner $t.Port
    if ($procId -eq 0) {
        Say ("{0}（:{1}）没在跑" -f $t.Name, $t.Port)
        continue
    }

    $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
    $pname = if ($proc) { $proc.ProcessName } else { '(已退出)' }
    $cl = Get-CmdLine $procId
    $ours = & $t.LooksLikeOurs $cl

    if (-not $ours -and -not $Force) {
        Warn ("{0}（:{1}）上的 PID {2}（{3}）**不像是本项目启动的** —— 已跳过。" -f $t.Name, $t.Port, $procId, $pname)
        Warn ("  命令行：{0}" -f $(if ($cl) { $cl } else { '(取不到)' }))
        Warn  "  确定要停它再加 -Force。"
        continue
    }

    if ($dry) {
        Say ("  （-WhatIf）会停止 PID {0}（{1}，:{2}）" -f $procId, $pname, $t.Port)
        continue
    }

    Say ("{0}（:{1}）→ PID {2}（{3}），正在停止…" -f $t.Name, $t.Port, $procId, $pname)

    try { Stop-Process -Id $procId -ErrorAction Stop }   # 不加 -Force = 请求优雅关闭
    catch { Warn "优雅停止没成功：$($_.Exception.Message)" }

    $deadline = (Get-Date).AddSeconds($GracefulSeconds)
    while ((Get-Date) -lt $deadline -and (Get-PortOwner $t.Port) -ne 0) {
        Start-Sleep -Milliseconds 400
    }

    if ((Get-PortOwner $t.Port) -ne 0) {
        Warn "还在监听，强制结束"
        Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 600
    }

    if ((Get-PortOwner $t.Port) -ne 0) {
        Warn ("{0}（:{1}）仍然占着端口 —— 手动查：Get-NetTCPConnection -LocalPort {1} -State Listen" -f $t.Name, $t.Port)
    } else {
        Say ("{0} 已停止" -f $t.Name)
        $stopped++
    }
}

# Ollama：只报告，明确地说"没动它"
try {
    $r = Invoke-WebRequest -Uri "http://127.0.0.1:$OLLAMA_PORT/api/tags" -TimeoutSec 3 -UseBasicParsing
    if ($r.StatusCode -eq 200) {
        Say "Ollama（:$OLLAMA_PORT）**未受影响，仍在运行** —— 本脚本刻意不动它。"
    }
} catch {
    Say "Ollama（:$OLLAMA_PORT）当前没在跑（本脚本不会启停它）。"
}

Say "完成，共停止 $stopped 个服务。"
