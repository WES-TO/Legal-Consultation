@echo off
REM ASCII-only wrapper: cmd.exe reads .bat in the OEM codepage, so keep this file ASCII.
REM All the real logic (and all the Chinese comments) live in start-all.ps1.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-all.ps1" %*
exit /b %ERRORLEVEL%
