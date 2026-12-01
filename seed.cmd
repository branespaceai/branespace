@echo off
setlocal
set "AREA=%ProgramData%\Branespace-RD-Win11"
set "SOURCE=%~dp0guest"
if exist "%AREA%" exit /b 1
mkdir "%AREA%\python"
if errorlevel 1 exit /b 1
set "BRANE_RD_ARCHIVE=%SOURCE%\python-win-x64.zip"
powershell.exe -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop';if ((Get-FileHash -LiteralPath $env:BRANE_RD_ARCHIVE -Algorithm SHA256).Hash -ne '4873947a8afc037846b180312b83c744a4146a851cfd316a75c3125a4d8299da') {exit 1}"
if errorlevel 1 exit /b 1
"%SystemRoot%\System32\tar.exe" -xf "%BRANE_RD_ARCHIVE%" -C "%AREA%\python"
if errorlevel 1 exit /b 1
"%AREA%\python\python.exe" -I -B "%SOURCE%\prepare_session.py"
exit /b %ERRORLEVEL%
