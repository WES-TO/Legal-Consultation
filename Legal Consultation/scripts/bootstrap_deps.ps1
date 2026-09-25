# -*- coding: utf-8 -*-
<#
.SYNOPSIS
    Install dependencies WITHOUT pip (fallback for restricted/sandboxed hosts).

.DESCRIPTION
    On受限 hosts pip's unpack temp dir may be denied (PermissionError). This
    script instead: query PyPI JSON API -> resolve wheel deps recursively ->
    download wheels -> extract them straight into .venv\Lib\site-packages
    using Python's zipfile.

    Use this ONLY when `pip install -r requirements.txt` fails.
    NOTE: this file is intentionally ASCII-only, because Windows PowerShell 5.1
    reads BOM-less .ps1 files as ANSI and would mangle non-ASCII content.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\bootstrap_deps.ps1
#>
[CmdletBinding()]
param(
    [string[]]$Package = @('httpx', 'jieba'),
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root '.venv\Scripts\python.exe'
$wheels = Join-Path $root 'artifacts\wheels'
$sitePackages = Join-Path $root '.venv\Lib\site-packages'

if (-not (Test-Path $py)) { throw "venv python not found: $py" }
New-Item -ItemType Directory -Force -Path $wheels | Out-Null

$pyTag = (& $py -c "import sys;print('cp%d%d'%sys.version_info[:2])").Trim()
Write-Host "Python tag: $pyTag" -ForegroundColor Cyan

function Test-WheelCompatible {
    param([string]$FileName)
    # e.g. httpx-0.28.1-py3-none-any.whl
    $parts = ($FileName -replace '\.whl$', '') -split '-'
    if ($parts.Count -lt 5) { return $false }
    $pyPart = $parts[-3]
    $platPart = $parts[-1]

    if ($platPart -ne 'any') { return $false }
    if ($pyPart -eq 'py3' -or $pyPart -eq 'py2.py3') { return $true }
    foreach ($t in ($pyPart -split '\.')) {
        if ($t -eq $pyTag) { return $true }
        if ($t -match '^cp3(\d+)$') {
            if ([int]$Matches[1] -le [int]$pyTag.Substring(3)) { return $true }
        }
    }
    return $false
}

function Resolve-Wheel {
    param([string]$Name)
    $meta = Invoke-RestMethod -Uri "https://pypi.org/pypi/$Name/json" -TimeoutSec 30
    $ver = $meta.info.version
    $urls = $meta.releases.$ver | Where-Object { $_.filename -like '*.whl' }
    $pick = $urls | Where-Object { Test-WheelCompatible $_.filename } |
            Select-Object -First 1
    if (-not $pick) { throw "no pure-python wheel found for $Name $ver" }
    return [pscustomobject]@{
        Name     = $Name
        Version  = $ver
        Url      = $pick.url
        File     = $pick.filename
        Requires = @($meta.info.requires_dist)
    }
}

# ---------- 1. resolve dependency tree ----------
$seen = @{}
$plan = [System.Collections.Generic.List[object]]::new()
$queue = [System.Collections.Generic.Queue[string]]::new()
foreach ($p in $Package) { $queue.Enqueue($p) }

while ($queue.Count -gt 0) {
    $name = $queue.Dequeue().ToLower()
    if ($seen.ContainsKey($name)) { continue }
    $seen[$name] = $true

    $w = Resolve-Wheel -Name $name
    $plan.Add($w)
    Write-Host ("  {0} == {1}" -f $w.Name, $w.Version) -ForegroundColor Green

    foreach ($req in $w.Requires) {
        if (-not $req) { continue }
        $depName = ($req -split ';')[0].Trim()
        $depName = ($depName -split '\[')[0].Trim()
        $depName = ($depName -split '[<>=!~\s]')[0].Trim()
        if ($depName -and -not $seen.ContainsKey($depName.ToLower())) {
            $queue.Enqueue($depName)
        }
    }
}

# ---------- 2. download ----------
$downloaded = [System.Collections.Generic.List[string]]::new()
foreach ($w in $plan) {
    $dest = Join-Path $wheels $w.File
    if (-not (Test-Path $dest) -or $Force) {
        Write-Host "downloading $($w.File) ..." -ForegroundColor Cyan
        Invoke-WebRequest -Uri $w.Url -OutFile $dest -TimeoutSec 120
    } else {
        Write-Host "cached $($w.File)" -ForegroundColor DarkGray
    }
    $downloaded.Add($dest)
}

# ---------- 3. extract into site-packages ----------
$extractor = Join-Path $PSScriptRoot '_extract_wheels.py'
@'
import sys, zipfile, pathlib
dest = pathlib.Path(sys.argv[1])
bad = 0
for w in sys.argv[2:]:
    try:
        with zipfile.ZipFile(w) as z:
            z.extractall(dest)
        print("  extracted", pathlib.Path(w).name)
    except Exception as e:
        print("  FAILED", w, e)
        bad += 1
sys.exit(1 if bad else 0)
'@ | Set-Content -Path $extractor -Encoding ASCII

Write-Host "extracting into $sitePackages ..." -ForegroundColor Cyan
& $py $extractor $sitePackages @downloaded
if ($LASTEXITCODE -ne 0) { throw "extract failed" }

Write-Host ""
Write-Host "verify imports:" -ForegroundColor Cyan
& $py -c "import httpx, jieba; print('httpx OK'); print('jieba OK')"
