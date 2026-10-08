<#
    前端产物进网关托管：legal-frontend/dist  →  legal-backend/src/main/resources/static/

    ★ 为什么是**独立脚本**而不是挂到 Maven 生命周期上（比如 exec-maven-plugin）：
      挂上去之后 `mvn package` 就依赖 Node —— 一台只装了 JDK 的机器将无法构建网关，
      哪怕它只是想改一行 Java。而且失败点会变得很难定位：`mvn` 报的错是
      "npm 不是内部或外部命令"，看起来像 Maven 坏了。
      构建前端和构建后端本来就是两件独立的事，用两条命令表达它们是诚实的。

    ★ 为什么复制到 src/main/resources/static/（而不是配 spring.web.resources）：
      static/ 是 Spring Boot 的默认静态资源位置，复制进去就等于"进 jar"，
      不需要任何配置。那个目录已在 legal-backend/.gitignore 里 ——
      它是产物不是源码，与根 .gitignore 排除 dist/ 是同一个道理。

    用法（在仓库任意位置）：
        powershell -ExecutionPolicy Bypass -File scripts\build-frontend.ps1
    加 -SkipBuild 只重新复制、不重新构建（改了 Java 想快速验证时用）。
#>
[CmdletBinding()]
param(
    [switch]$SkipBuild
)

$ErrorActionPreference = 'Stop'

$root    = Split-Path -Parent $PSScriptRoot          # B:\demo
$front   = Join-Path $root 'legal-frontend'
$gateway = Join-Path $root 'legal-backend'
$dist    = Join-Path $front 'dist'
$static  = Join-Path $gateway 'src\main\resources\static'

function Say([string]$msg) { Write-Host "[build-frontend] $msg" }

if (-not (Test-Path $front)) { throw "找不到前端目录：$front" }

if (-not $SkipBuild) {
    # ⚠️ 先确认 npm 在，再进目录 —— 否则报错会变成一句莫名其妙的
    #    "无法将 'npm' 项识别为 cmdlet"，让人以为是路径写错了。
    #    Windows 上 npm 是 npm.cmd，Get-Command 会把两种形态都算上。
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
        throw "PATH 里没有 npm。请先装 Node.js（本机开发用 22 LTS 即可），或用 -SkipBuild 只复制已有的 dist/。"
    }

    Say "构建前端（vue-tsc 类型检查 + vite build）…"
    Push-Location $front
    try {
        # npm run build = "vue-tsc -b && vite build"（见 legal-frontend/package.json）
        # ⚠️ 类型检查是构建的一部分，**不要**为了图快改成只跑 vite ——
        #    这个项目的接口类型是"契约的可执行版本"，跳过它等于把契约检查关掉。
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "前端构建失败（退出码 $LASTEXITCODE）" }
    } finally {
        Pop-Location
    }
}

$index = Join-Path $dist 'index.html'
if (-not (Test-Path $index)) {
    throw "dist\index.html 不存在：$dist —— 前端构建没产出东西。先不带 -SkipBuild 跑一次。"
}

# ⚠️ 必须先清空再复制：vite 每次给资源文件带内容哈希（index-Ab12Cd.js），
#    只复制不清空的话，旧哈希的文件会一直堆在 static/ 里。
#    它们不会被 index.html 引用，但会**一起打进 jar**，包越来越大，
#    而且以后排查"这个 chunk 是哪来的"时会出现已经删掉的版本。
if (Test-Path $static) {
    Say "清空 $static"
    Remove-Item -Path $static -Recurse -Force
}
New-Item -ItemType Directory -Path $static -Force | Out-Null

Say "复制 dist → static"
Copy-Item -Path (Join-Path $dist '*') -Destination $static -Recurse -Force

$files = Get-ChildItem -Path $static -Recurse -File
$bytes = ($files | Measure-Object -Property Length -Sum).Sum
Say ("完成：{0} 个文件，{1:N1} MB" -f $files.Count, ($bytes / 1MB))
Say "下一步：cd legal-backend; mvn -DskipTests package; java -jar target\gateway-1.0.0.jar"
