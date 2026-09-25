@echo off
REM ---------------------------------------------------------------------------
REM Windows entry point for cmd.exe / double-click.
REM Runs the legal-consultation CLI using the project venv.
REM
REM Usage:
REM   scripts\run.bat "your question..."
REM   scripts\run.bat -f tests\sample_query.txt
REM   scripts\run.bat                  (interactive mode, type q to quit)
REM
REM NOTE: ASCII-only on purpose. cmd.exe parses .bat files using the OEM code
REM       page (GBK/936 on this machine), so UTF-8 Chinese in this file gets
REM       mangled -- the mangled bytes leak out of REM lines and cmd tries to
REM       execute the fragments ("'xxx' is not recognized as a command").
REM
REM NOTE: .ps1 files cannot be launched from cmd.exe by path alone -- typing
REM       .\scripts\run.ps1 opens it in Notepad. Use this .bat, or:
REM         powershell -ExecutionPolicy Bypass -File scripts\run.ps1 "..."
REM ---------------------------------------------------------------------------

setlocal
cd /d "%~dp0.."

if not exist ".venv\Scripts\python.exe" (
  echo [!] No virtual environment found.
  echo     Run first:  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
  pause
  exit /b 1
)

REM Quick hint if the Ollama server is not listening on 11434.
netstat -ano | findstr /r /c:"LISTENING" | findstr /c:":11434" >nul 2>&1
if errorlevel 1 (
  echo [!] Ollama does not seem to be running on port 11434.
  echo     Start it:   powershell -ExecutionPolicy Bypass -File scripts\start-ollama.ps1
  echo.
)

".venv\Scripts\python.exe" -m mvp.cli %*
set RC=%ERRORLEVEL%

echo.
pause
exit /b %RC%
