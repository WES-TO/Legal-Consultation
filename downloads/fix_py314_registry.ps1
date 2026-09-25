# Fix the broken 3.14 registration in the "py" launcher.
#
# Problem: HKCU\Software\Python\PythonCore\3.14\InstallPath points at A:\python\,
#          which contains no python.exe. The real interpreter lives in
#          A:\python\python314\ (the folder was renamed from "python311", leaving
#          both this registry key and the machine PATH stale).
#          As a result `py -3.14` fails with "Unable to create process".
#
# This script exports a backup first, then updates the registry.
#
# NOTE: intentionally ASCII-only. Windows PowerShell 5.1 reads BOM-less .ps1
#       files as ANSI, which mangles non-ASCII text and breaks parsing.

$ErrorActionPreference = 'Stop'

$key = 'HKCU\Software\Python\PythonCore\3.14'
$ip  = 'HKCU:\Software\Python\PythonCore\3.14\InstallPath'

# ---------- 0. locate the real 3.14 interpreter ----------
# Do not hardcode the folder name; it has already been renamed once.
$real = $null
foreach ($cand in 'A:\python\python314', 'A:\python\python311', 'A:\python') {
    if (Test-Path "$cand\python.exe") { $real = $cand; break }
}
if (-not $real) { throw "No working python.exe found under A:\python -- aborted." }

$exe = "$real\python.exe"
$ver = (& $exe --version 2>&1 | Out-String).Trim()
Write-Host "Real interpreter : $exe  ($ver)" -ForegroundColor Green
if ($ver -notmatch '3\.14') {
    Write-Host "WARNING: expected a 3.14 build, got '$ver'." -ForegroundColor Yellow
}

# ---------- 1. backup ----------
$bak = 'B:\demo\downloads\py314-registry-backup.reg'
& reg export $key $bak /y | Out-Null
if (-not (Test-Path $bak)) { throw "Backup failed -- aborted, nothing changed." }
Write-Host "Registry backed up to: $bak" -ForegroundColor Cyan

# ---------- 2. before ----------
$before = Get-Item $ip
Write-Host ""
Write-Host "BEFORE:" -ForegroundColor Yellow
Write-Host ("  InstallPath (Default) = " + $before.GetValue(''))
Write-Host ("  ExecutablePath        = " + $before.GetValue('ExecutablePath'))

# ---------- 3. fix ----------
Set-Item -Path $ip -Value "$real\"
Set-ItemProperty -Path $ip -Name 'ExecutablePath' -Value $exe

# ---------- 4. after ----------
$after = Get-Item $ip
Write-Host ""
Write-Host "AFTER:" -ForegroundColor Green
Write-Host ("  InstallPath (Default) = " + $after.GetValue(''))
Write-Host ("  ExecutablePath        = " + $after.GetValue('ExecutablePath'))

# ---------- 5. verify ----------
Write-Host ""
Write-Host "Verify:" -ForegroundColor Cyan
& py -0p
Write-Host ""
Write-Host ("py -3.14 -> " + ((& py -3.14 --version 2>&1 | Out-String).Trim()))
Write-Host ("py -3.12 -> " + ((& py -3.12 --version 2>&1 | Out-String).Trim()))
