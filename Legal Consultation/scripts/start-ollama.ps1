# Start the Ollama server with the settings this project needs.
#
# WHY THIS EXISTS (two real problems measured on this machine):
#
#   1. The tray app (ollama app.exe) IGNORES OLLAMA_MODELS. It falls back to
#      C:\Users\<you>\.ollama\models, so it cannot see models kept on B:.
#      Ollama 0.34 keeps its own settings in %LOCALAPPDATA%\Ollama\db.sqlite.
#      The plain `ollama serve` binary DOES honour OLLAMA_MODELS.
#
#   2. Newer Ollama DROPS integrated GPUs by default:
#        msg="dropping integrated GPU; to enable, set OLLAMA_IGPU_ENABLE=1"
#      Without OLLAMA_IGPU_ENABLE=1 the Radeon 780M is skipped and you get
#      100% CPU (~5x slower) even though Vulkan is detected fine.
#
# So we start `ollama serve` ourselves with an explicit environment.
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File scripts\start-ollama.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\start-ollama.ps1 -Foreground
#
# NOTE: ASCII-only on purpose. Windows PowerShell 5.1 reads BOM-less .ps1
#       files as ANSI, which mangles non-ASCII text and breaks parsing.

[CmdletBinding()]
param(
    [string]$OllamaExe  = 'B:\Ollama\ollama.exe',
    [string]$ModelsDir  = 'B:\ollama-models',
    [int]$Port          = 11434,
    [switch]$Foreground
)

$ErrorActionPreference = 'Stop'

if (-not (Test-Path $OllamaExe)) {
    throw "ollama.exe not found at $OllamaExe -- pass -OllamaExe <path>"
}

# Report which models are resident and whether they run on GPU.
# A freshly started server has NO model loaded, so `ollama ps` is an empty
# table -- telling the user to "check the PROCESSOR column" would be
# misleading. GPU/CPU only shows once a model is actually resident.
function Show-ModelStatus {
    $ps = & $OllamaExe ps
    $ps | Write-Host
    Write-Host ""
    $rows = @($ps | Select-Object -Skip 1 | Where-Object { $_.Trim() })
    if ($rows.Count -gt 0) {
        Write-Host "PROCESSOR column must say 100% GPU." -ForegroundColor Yellow
        Write-Host "If it says 100% CPU, OLLAMA_IGPU_ENABLE did not take effect." -ForegroundColor Yellow
    } else {
        Write-Host "No model loaded yet, so the table is empty -- that is normal." -ForegroundColor DarkGray
        Write-Host "The GPU/CPU verdict appears after the first request loads a model:" -ForegroundColor DarkGray
        Write-Host '  ollama run qwen2.5:3b-instruct "hi"   then   ollama ps' -ForegroundColor DarkGray
    }
}

# ---------- already running? ----------
$listening = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($listening) {
    Write-Host "Ollama already listening on port $Port (pid $($listening[0].OwningProcess))" -ForegroundColor Green
    Write-Host ""
    Show-ModelStatus
    exit 0
}

# ---------- environment ----------
$env:OLLAMA_MODELS          = $ModelsDir
$env:OLLAMA_IGPU_ENABLE     = '1'      # without this the 780M is skipped -> CPU
$env:OLLAMA_NUM_PARALLEL    = '1'      # one request at a time (16GB machine)
$env:OLLAMA_MAX_LOADED_MODELS = '1'    # keep a single model resident
$env:OLLAMA_KV_CACHE_TYPE   = 'q8_0'   # quantised KV cache saves memory
$env:OLLAMA_FLASH_ATTENTION = '1'

if (-not (Test-Path $ModelsDir)) {
    New-Item -ItemType Directory -Force -Path $ModelsDir | Out-Null
}

Write-Host "Starting Ollama" -ForegroundColor Cyan
Write-Host "  exe    : $OllamaExe"
Write-Host "  models : $ModelsDir"
Write-Host "  iGPU   : enabled (Vulkan on Radeon 780M)"
Write-Host ""

if ($Foreground) {
    & $OllamaExe serve
    exit $LASTEXITCODE
}

Start-Process -FilePath $OllamaExe -ArgumentList 'serve' -WindowStyle Hidden

# ---------- wait for the API to come up ----------
$deadline = (Get-Date).AddSeconds(60)
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Milliseconds 800
    try {
        $r = Invoke-WebRequest "http://127.0.0.1:$Port/api/version" -TimeoutSec 3 -UseBasicParsing
        if ($r.StatusCode -eq 200) { break }
    } catch { }
}

$listening = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if (-not $listening) {
    Write-Host "Server did not come up on port $Port within 60s." -ForegroundColor Red
    exit 1
}

Write-Host "Ollama is up on 127.0.0.1:$Port" -ForegroundColor Green
Write-Host ""
Show-ModelStatus
