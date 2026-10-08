<#
    一键拉起：Python 分析服务(8000) + Java 网关(8080)。Ollama **只检测，不启动**。

    用法（在仓库任意位置）：
        powershell -ExecutionPolicy Bypass -File scripts\start-all.ps1
        或直接双击 scripts\start-all.bat

    ── 四条刻意的取舍，每一条都是踩出来的 ──────────────────────────────

    ★ 1. Ollama **只检测不启动**。
         它的模型目录由 OLLAMA_MODELS 决定，而托盘程序和命令行启动认的不是同一份配置
         （系统状态页里那条提示说的就是这个）。脚本替你选一个，很可能选错，
         而且错的表现是"模型不见了"——比"没启动"难查得多。
         所以这里只报告"通/不通"，怎么做由人决定。

    ★ 2. Java 用 `java -jar`，不用 `mvn spring-boot:run`。
         后者会 fork 出一个子 JVM，`mvn` 自己只是前台壳子 —— 按进程名杀很容易只杀掉壳子，
         留下真正占着 8080 的子进程。`java -jar` 就是一个进程，PID 直接对得上端口。

    ★ 3. Python **绝不加 `--reload`**。
         reload 模式会盯着整个目录树起一个监视进程，而本项目要读写 out/ 与 logs/
         （报告和审计就写在那里）——每落一份报告都可能触发一次重载。
         表现是"分析到一半服务重启了"，而且日志上看不出原因。

    ★ 4. 已经在跑的就不重复起。
         判断依据是**端口**，不是进程名 —— 这台机器上同时可能有别的 python、别的 java
         （实测 8080 上就曾经有过一个无关的 Tomcat）。
#>
[CmdletBinding()]
param(
    [int]$TimeoutSeconds = 90,    # 等健康检查的上限，冷启动（读 2000 多条法条）要几秒
    # ★ 端口可以改。默认就是 application.yml / api.py 里写的那两个，改它们只为一种情况：
    #   那个端口**已经被别的东西占着**（本机实测 8080 上常年有一个无关的 Tomcat）。
    #   与其让人去改项目的配置文件（改完就忘了改回来），不如在这里给一对参数。
    #   ⚠️ 改了以后网关的 legal.analysis-service 要跟着指到同一个 Python 端口 ——
    #      脚本会替你把这一条传进去，所以只有走它启动才是一致的。
    [int]$GatewayPort = 8080,
    [int]$PythonPort = 8000
)

$ErrorActionPreference = 'Stop'

$root     = Split-Path -Parent $PSScriptRoot          # B:\demo
$pyDir    = Join-Path $root 'Legal Consultation'
$gwDir    = Join-Path $root 'legal-backend'
$logDir   = Join-Path $root 'logs'
$pyExe    = Join-Path $pyDir '.venv\Scripts\python.exe'
$staticD  = Join-Path $gwDir 'src\main\resources\static'

$PY_PORT = $PythonPort
$GW_PORT = $GatewayPort
$OLLAMA  = 'http://127.0.0.1:11434'

New-Item -ItemType Directory -Path $logDir -Force | Out-Null

function Say([string]$m) { Write-Host "[start-all] $m" }
function Warn([string]$m) { Write-Host "[start-all] 警告：$m" -ForegroundColor Yellow }

# --------------------------------------------------------------------------
# 小工具
# --------------------------------------------------------------------------
function Get-PortOwner([int]$Port) {
    # -State Listen：只认监听中的那个，不认 TIME_WAIT / ESTABLISHED 里的同端口连接
    $c = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($c) { return [int]($c | Select-Object -First 1).OwningProcess }
    return 0
}

function Wait-Http([string]$Url, [int]$Timeout) {
    $deadline = (Get-Date).AddSeconds($Timeout)
    while ((Get-Date) -lt $deadline) {
        try {
            $r = Invoke-WebRequest -Uri $Url -TimeoutSec 3 -UseBasicParsing
            if ($r.StatusCode -eq 200) { return $true }
        } catch { Start-Sleep -Milliseconds 500 }
    }
    return $false
}

function Test-Ollama {
    try {
        $r = Invoke-WebRequest -Uri "$OLLAMA/api/tags" -TimeoutSec 3 -UseBasicParsing
        if ($r.StatusCode -ne 200) { return $null }
        return (($r.Content | ConvertFrom-Json).models | ForEach-Object { $_.name })
    } catch { return $null }
}

# --------------------------------------------------------------------------
# 0) Ollama：只检测
# --------------------------------------------------------------------------
$models = Test-Ollama
if ($null -eq $models) {
    Warn "Ollama 没在跑（$OLLAMA 连不上）。服务照常启动，但**出不了分析结果**。"
    Warn "要用请自己启动（注意 OLLAMA_MODELS 与托盘程序不一样，见系统状态页的提示）。"
} else {
    Say ("Ollama 正常，已装模型：{0}" -f ($models -join ', '))
}

# --------------------------------------------------------------------------
# 1) Python 分析服务
# --------------------------------------------------------------------------
if ((Get-PortOwner $PY_PORT) -ne 0) {
    Say ":$PY_PORT 已有服务在监听，跳过 Python（继续检查它是否健康）"
} else {
    if (-not (Test-Path $pyExe)) {
        throw "找不到虚拟环境：$pyExe`n先按 README 建好 .venv 并装依赖（httpx + jieba）。"
    }
    Say "启动 Python 分析服务（:$PY_PORT）…"
    # ★ 显式 --host 127.0.0.1：这个服务**没有鉴权**，绝不能对外。
    #   写成默认值的话，哪天 uvicorn 改了默认绑定地址就会静默地把 2085 条法条
    #   和整条分析链路暴露到局域网上，而且不会有任何提示。
    Start-Process -FilePath $pyExe `
        -ArgumentList @('-m', 'uvicorn', 'api:app', '--host', '127.0.0.1', '--port', "$PY_PORT") `
        -WorkingDirectory $pyDir -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $logDir 'python.out.log') `
        -RedirectStandardError  (Join-Path $logDir 'python.err.log') | Out-Null
}

if (-not (Wait-Http "http://127.0.0.1:$PY_PORT/api/v1/health" $TimeoutSeconds)) {
    throw "Python 分析服务起不来（等了 $TimeoutSeconds 秒）。看 logs\python.err.log。"
}
$h = (Invoke-WebRequest -Uri "http://127.0.0.1:$PY_PORT/api/v1/health" -UseBasicParsing).Content | ConvertFrom-Json
Say ("Python 就绪：{0} 法条库（{1} 条）" -f $h.model, (($h.norms.PSObject.Properties | ForEach-Object { $_.Value.count }) -join '/'))

# --------------------------------------------------------------------------
# 2) Java 网关
# --------------------------------------------------------------------------
if ((Get-PortOwner $GW_PORT) -ne 0) {
    Warn ":$GW_PORT 已经被别的进程占着（PID $(Get-PortOwner $GW_PORT)）—— 不重复启动，也不替你杀掉它。"
    Warn "先跑 scripts\stop-all.ps1，或者确认那个进程是不是本项目的网关。"
} else {
    # spring-boot-maven-plugin 会同时产出 gateway-1.0.0.jar 和 gateway-1.0.0.jar.original，
    # 后者不是可执行的 fat jar —— 必须排掉，否则可能选中它然后报"没有主清单属性"。
    $jar = Get-ChildItem -Path (Join-Path $gwDir 'target') -Filter 'gateway-*.jar' -ErrorAction SilentlyContinue |
           Where-Object { $_.Name -notlike '*.original' } |
           Sort-Object LastWriteTime -Descending | Select-Object -First 1

    if (-not $jar) {
        Say "还没打包过，先 mvn package（跳过测试）…"
        Push-Location $gwDir
        try { mvn -q -DskipTests package } finally { Pop-Location }
        $jar = Get-ChildItem -Path (Join-Path $gwDir 'target') -Filter 'gateway-*.jar' |
               Where-Object { $_.Name -notlike '*.original' } |
               Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if (-not $jar) { throw "打包完也找不到 jar，看 legal-backend\target 目录。" }
    }

    if (-not (Test-Path $staticD)) {
        Warn "前端的构建产物还没复制进网关 —— 打开 8080 会看到 404。"
        Warn "先跑：powershell -ExecutionPolicy Bypass -File scripts\build-frontend.ps1"
    }

    Say ("启动 Java 网关（:$GW_PORT），jar = {0}" -f $jar.Name)
    # 两个 --参数 都是"只在非默认时才需要"，但一律显式传：显式传递不会有歧义，
    # 而"有时候传有时候不传"会让下一次改端口时漏掉一条。
    Start-Process -FilePath 'java' `
        -ArgumentList @('-jar', $jar.FullName,
                        "--server.port=$GW_PORT",
                        "--legal.analysis-service=http://127.0.0.1:$PY_PORT") `
        -WorkingDirectory $gwDir -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $logDir 'gateway.out.log') `
        -RedirectStandardError  (Join-Path $logDir 'gateway.err.log') | Out-Null
}

if (-not (Wait-Http "http://127.0.0.1:$GW_PORT/api/v1/health" $TimeoutSeconds)) {
    throw "Java 网关起不来（等了 $TimeoutSeconds 秒）。看 logs\gateway.err.log。"
}

# --------------------------------------------------------------------------
# 3) 收尾
# --------------------------------------------------------------------------
$gh = (Invoke-WebRequest -Uri "http://127.0.0.1:$GW_PORT/api/v1/health" -UseBasicParsing).Content | ConvertFrom-Json
Say ""
Say "──────────────────────────────────────────────"
Say ("网关      http://127.0.0.1:$GW_PORT/    （前端 + API，唯一对外入口）")
Say ("分析服务  http://127.0.0.1:$PY_PORT/    （仅本机，无鉴权，别对外开）")
Say ("Ollama    $OLLAMA              （脚本不管它）")
Say ("整体状态  {0}" -f $(if ($gh.ok) { '正常' } else { 'Python 可达但上游异常（多半是 Ollama 没起）' }))
Say "日志      $logDir\*.log"
Say "停止      scripts\stop-all.ps1"
Say "──────────────────────────────────────────────"
if (-not $gh.ok) { exit 2 }
