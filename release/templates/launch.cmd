@echo off
setlocal
title Campaign Studio
set "ROOT=%~dp0"
if not defined STUDIO_PORT set "STUDIO_PORT=8765"
rem ALL runtime campaign data (campaigns, engine home, logs, scratch) lives
rem in the install dir's campaign-data/ — robocopy /MIR never touches it, so
rem it survives version updates. The studio and its engine subprocesses all
rem resolve paths from this variable.
if not defined CAMPAIGN_DATA_ROOT set "CAMPAIGN_DATA_ROOT=%ROOT%campaign-data"
set "PATH=%ROOT%runtime\node;%ROOT%runtime\python;%PATH%"

rem First real run: leave a desktop shortcut for next time. Headless runs
rem (STUDIO_NO_BROWSER set, used by the build's smoke tests) skip this.
if defined STUDIO_NO_BROWSER goto :boot
if exist "%ROOT%runtime\.shortcut-created" goto :boot
set "CS_ROOT=%ROOT%"
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $r=$env:CS_ROOT; $w=New-Object -ComObject WScript.Shell; $s=$w.CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Campaign Studio.lnk'); $s.TargetPath=$r+'launch.cmd'; $s.WorkingDirectory=$r; $s.IconLocation=$r+'runtime\python\python.exe,0'; $s.Save()" >nul 2>&1
if not errorlevel 1 type nul > "%ROOT%runtime\.shortcut-created" 2>nul

:boot
echo.
echo   Campaign Studio
echo   URL: "http://127.0.0.1:%STUDIO_PORT%"  ^(your browser will open^)
echo   Close THIS window to stop the Studio.
echo.
cd /d "%ROOT%studio"
if defined STUDIO_NO_BROWSER (
  "%ROOT%runtime\python\python.exe" -X utf8 server.py
) else (
  "%ROOT%runtime\python\python.exe" -X utf8 run.py
)
echo.
if defined STUDIO_NO_BROWSER goto :done
echo Studio stopped. Press any key to close.
pause >nul
:done
