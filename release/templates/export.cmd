@echo off
setlocal
title Campaign Studio - Export a campaign
set "ROOT=%~dp0"
rem The friend backup path (ticket 58, hardened ticket 74; README.txt
rem "Backing up"): runs the export on the BUNDLED python -- no python on
rem PATH is needed -- against the same data root launch.cmd uses, so it
rem always sees the installed campaigns. Caller's CWD is preserved so
rem relative --out / --restore paths never land inside %ROOT%studio\.
rem Headless runs (STUDIO_NO_BROWSER set, the build's smoke tests) skip
rem the closing pause and propagate the exit code.
if not defined CAMPAIGN_DATA_ROOT set "CAMPAIGN_DATA_ROOT=%ROOT%campaign-data"
echo.
echo   Campaign Studio export
echo   Writes one campaign as a zip you can copy somewhere safe.
echo   (Run it with no arguments to list your campaigns.)
echo.
"%ROOT%runtime\python\python.exe" -X utf8 "%ROOT%studio\export_campaign.py" %*
set "RC=%ERRORLEVEL%"
echo.
if defined STUDIO_NO_BROWSER exit /b %RC%
echo Finished. Press any key to close.
pause >nul
exit /b %RC%
