@echo off
setlocal
set "CS_UPDATER_012=1"
rem Campaign Studio updater (tickets 52, 74, 89, 93, 98). Queries the
rem latest GitHub release, compares app-release:, downloads + SHA256-checks
rem the app ZIP, snapshots the app tree, and mirrors over the install while
rem keeping campaign-data/, llm.env, runtime/, and dnd-mapping\tools\.
rem Native tools: powershell (.NET ZipFile), curl, certutil, robocopy, ping.
rem UPDATE_API_BASE overrides releases/latest (test seam only).

rem -- 0. stage a copy in TEMP so robocopy /MIR never overwrites the
rem       running script (ticket 74); removed on exit (:drop_self_copy, 93) --
if defined CS_UPDATE_STAGED goto :staged
set "CS_UPDATE_STAGED=1"
set "CS_SELF_DIR=%TEMP%\cs-update-self-%RANDOM%-%RANDOM%"
mkdir "%CS_SELF_DIR%" 2>nul
copy /y "%~f0" "%CS_SELF_DIR%\update.cmd" >nul
if errorlevel 1 (
  echo   Could not stage updater copy in "%TEMP%". Nothing was changed.
  rem THIS copy still executes from the install, not from the folder it
  rem just made, so the removal can be synchronous here. Every exit below
  rem runs FROM the folder and must detach first - :drop_self_copy.
  rmdir /s /q "%CS_SELF_DIR%" >nul 2>&1
  if not defined STUDIO_NO_BROWSER pause >nul
  exit /b 1
)
"%CS_SELF_DIR%\update.cmd" %*

:staged
set "DEST=%LOCALAPPDATA%\Campaign Studio"
if defined CAMPAIGN_STUDIO_HOME set "DEST=%CAMPAIGN_STUDIO_HOME%"
if "%DEST:~-1%"=="\" set "DEST=%DEST:~0,-1%"
set "REPO=seandmatthews/dnd-campaign-generator"
set "API=https://api.github.com/repos/%REPO%/releases/latest"
if defined UPDATE_API_BASE set "API=%UPDATE_API_BASE%"
set "WORK=%TEMP%\cs-update-work-%RANDOM%-%RANDOM%"
mkdir "%WORK%" 2>nul
if not exist "%WORK%" (
  echo   Could not create temporary staging dir in "%TEMP%". Nothing was changed.
  rem pause BEFORE :drop_self_copy at every exit of the staged copy (the
  rem deleter fires one ping beat later and would delete this script
  rem under a friend still reading - seen live: exit code 1 and "The
  rem system cannot find the path specified." after a GOOD update).
  if not defined STUDIO_NO_BROWSER pause >nul
  call :drop_self_copy
  exit /b 1
)
set "ZIP=%WORK%\cs-update-app.zip"
set "UNPACK=%WORK%\unpack"
set "META=%WORK%\meta.txt"
set "BACKUP=%DEST%\.update-backup"

rem -- 1. never update over a running Studio (the install.cmd probe) --
set "PROBE_PORT=8765"
if defined STUDIO_PORT set "PROBE_PORT=%STUDIO_PORT%"
netstat -ano | findstr /C:":%PROBE_PORT% " | findstr /C:"LISTENING" >nul 2>&1
if not errorlevel 1 (
  echo.
  echo   Campaign Studio looks like it is still running ^(port "%PROBE_PORT%"^).
  echo   Close its console window first, then run update.cmd again -
  echo   updating while it is open leaves a half-copied install.
  goto :fail
)

rem -- 2. this must be an install with a stamp block --
if not exist "%DEST%\VERSION" (
  echo.
  echo   No Campaign Studio install found at:
  echo     "%DEST%"
  echo   Run the full installer exe first; after that, update.cmd works.
  goto :fail
)
set "INSTALLED="
findstr /B /C:"app-release:" "%DEST%\VERSION" > "%WORK%\installed.txt" 2>nul
for /f "usebackq tokens=2" %%A in ("%WORK%\installed.txt") do set "INSTALLED=%%A"
if not defined INSTALLED (
  echo.
  echo   This install predates the updater ^(no stamp block in VERSION^).
  echo   Install the latest full exe ONE more time - after that,
  echo   update.cmd handles every update by itself.
  goto :fail
)

echo.
echo   Campaign Studio updater
echo     install : "%DEST%"
set "BUILD_STAMP="
for /f "usebackq delims=" %%A in ("%DEST%\VERSION") do (
  set "BUILD_STAMP=%%A"
  echo     build   : %%A
  goto :built
)
:built
echo     release : "%INSTALLED%"

rem -- 3. ask the repo what is latest (no token - the repo is public) --
echo.
echo   Checking for a newer release ...
if exist "%META%" del "%META%" >nul 2>&1
set "CS_API=%API%"
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $api=$env:CS_API; $r = Invoke-RestMethod -Uri $api -TimeoutSec 30; $tag = [string]$r.tag_name; if ($tag -notmatch '^v?[0-9]+\.[0-9]+\.[0-9]+([+-][A-Za-z0-9._-]+)?$') { throw ('unsafe release tag: ' + $tag) }; $a = $null; if ($r.body -match '(?m)^asset:\s*(\S+)') { $wn = $Matches[1]; $a = $r.assets | Where-Object { $_.name -eq $wn } | Select-Object -First 1 }; if (-not $a) { $a = $r.assets | Where-Object { $_.name -like 'CampaignStudio-app-*.zip' } | Select-Object -First 1 }; if (-not $a) { $a = $r.assets | Where-Object { $_.name -like 'CampaignStudio-app-*' } | Select-Object -First 1 }; if (-not $a) { throw 'the latest release carries no CampaignStudio-app-* asset' }; $u = [string]$a.browser_download_url; $uri = $null; if (-not [Uri]::TryCreate($u, [UriKind]::Absolute, [ref]$uri)) { throw 'unparseable asset URL' }; $localTest = ($api -match '^http://(127\.0\.0\.1|localhost)(:[0-9]+)?/'); if ($uri.Scheme -ne 'https' -and -not ($localTest -and $uri.Scheme -eq 'http' -and ($uri.Host -eq '127.0.0.1' -or $uri.Host -eq 'localhost'))) { throw ('refused asset URL scheme/host: ' + $u) }; if ($u -match '[\s\x22\x3c\x3e\x7c\x26\x5e\x60]') { throw 'unsafe characters in asset URL' }; if ($r.body -notmatch 'sha256: ([0-9a-f]{64})') { throw 'the release body carries no parseable sha256 line' }; Write-Output ('latest: ' + $tag); Write-Output ('asset: ' + $u); Write-Output ('sha256: ' + $Matches[1])" > "%META%"
if errorlevel 1 (
  echo   Could not reach or validate the release list at:
  echo     "%API%"
  echo   Nothing was changed - check your connection and try again.
  goto :fail
)
set "LATEST="
set "ASSET_URL="
set "WANT="
set "MISSING="
findstr /B /C:"latest: " "%META%" > "%WORK%\m_latest.txt" 2>nul
findstr /B /C:"asset: " "%META%" > "%WORK%\m_asset.txt" 2>nul
findstr /B /C:"sha256: " "%META%" > "%WORK%\m_sha.txt" 2>nul
for /f "usebackq tokens=1,* delims=: " %%A in ("%WORK%\m_latest.txt") do set "LATEST=%%B"
for /f "usebackq tokens=1,* delims=: " %%A in ("%WORK%\m_asset.txt") do set "ASSET_URL=%%B"
for /f "usebackq tokens=1,* delims=: " %%A in ("%WORK%\m_sha.txt") do set "WANT=%%B"
if not defined LATEST set "MISSING=1"
if not defined ASSET_URL set "MISSING=1"
if not defined WANT set "MISSING=1"
if defined MISSING (
  echo   The release answer was not readable ^(latest/asset/sha256^).
  echo   Nothing was changed.
  goto :fail
)

rem Check completion stamp alongside VERSION so a partial failed swap that
rem already updated VERSION never traps the user in "Already at ...".
rem Compare line 1 (the build stamp) so both full VERSION copies and
rem single-line stamps match cleanly.
set "STAMP_OK="
set "COMPLETE_STAMP="
if exist "%DEST%\.install-complete" (
  for /f "usebackq delims=" %%A in ("%DEST%\.install-complete") do (
    if not defined COMPLETE_STAMP set "COMPLETE_STAMP=%%A"
  )
)
if defined BUILD_STAMP if defined COMPLETE_STAMP if "%BUILD_STAMP%"=="%COMPLETE_STAMP%" set "STAMP_OK=1"
if "%INSTALLED%"=="%LATEST%" if defined STAMP_OK (
  echo   Already at %LATEST% - nothing to do.
  goto :ok
)
echo     latest : %LATEST%

rem -- 4. the explicit gesture: no keystroke, no update --
choice /C YN /N /M "   Update to %LATEST% now? [Y/N] "
if not "%ERRORLEVEL%"=="1" (
  echo   Kept current. Run update.cmd again any time.
  goto :ok
)
rem ticket 98: next line starts at 7,838 - 0a4174b, full exe, LF ---------
rem ----------------------------------------------------------------------
rem ----------------------------------------------------------------------
rem ----------------------------------------------------------------------
rem ----------------------------------------------------------------------
rem ----------------------------------------------------------------------
rem ---------------------------------------------------------
if not defined CS_UPDATER_012 goto :bridge_old_updater
rem ticket 98: next line starts at 8,024 - 0a4174b with CRLF -------------
rem ------------------------------------------------
if not defined CS_UPDATER_012 goto :bridge_old_updater
rem ticket 98: next line starts at 8,209 - 387d110, GitHub payload -------
rem -----------------------------------------------
if not defined CS_UPDATER_012 goto :bridge_old_updater

rem -- ticket 98, the one-hop bridge for the updaters that shipped in
rem       v0.1.1. Neither staged a copy of itself, so their own
rem       robocopy /MIR replaced them on disk mid-run and cmd.exe went
rem       on reading THIS file at the byte each had reached - the
rem       three guard lines above sit exactly there:
rem         7,838  0a4174b as the full exe of 2026-10-26 shipped it
rem                (8,671 bytes, LF line endings)
rem         8,024  the same script with CRLF line endings
rem         8,209  387d110 as the v0.1.1 GitHub payload shipped it
rem                (9,063 bytes, CRLF)
rem       A guard must START at its offset, so rem lines pad the file
rem       to make it so: an edit ABOVE the last guard means re-padding
rem       - release/README.md says how, and the structural pin in
rem       studio/tests/test_update_cmd.py names the offset that moved.
rem       The new flow never takes the jumps: CS_UPDATER_012 is set on
rem       line 3, and no shipped script defines it.

rem -- 5. download + hash-verify before anything on the install is
rem       touched --
echo   Downloading %LATEST% ...
if exist "%ZIP%" del "%ZIP%" >nul 2>&1
curl -fSL --max-time 600 -o "%ZIP%" "%ASSET_URL%"
if errorlevel 1 (
  echo   The download failed. Nothing was changed - the current install
  echo   is exactly as it was. Try again later.
  goto :fail
)
set "GOT="
certutil -hashfile "%ZIP%" SHA256 > "%WORK%\hash.txt" 2>nul
for /f "usebackq skip=1 delims=" %%A in ("%WORK%\hash.txt") do (
  if not defined GOT set "GOT=%%A"
)
if not defined GOT (
  echo   Could not hash the download. Nothing was changed.
  goto :fail
)
set "GOT=%GOT: =%"
if /I not "%GOT%"=="%WANT%" (
  echo   The downloaded file does not match the release's SHA256.
  echo     expected: %WANT%
  echo     got     : %GOT%
  echo   Deleting it. Nothing was changed - this is worth reporting.
  goto :fail
)
echo   Hash verified.

rem -- 6. snapshot the current app files (the resolve-apply precedent:
rem       a failed swap must leave the previous tree findable). If a
rem       prior swap failed before stamping .install-complete and left a
rem       clean backup behind, KEEP that backup rather than overwriting it
rem       with the half-broken tree. --
if exist "%BACKUP%" if not defined STAMP_OK (
  echo   Keeping existing backup from the interrupted swap at:
  echo     "%BACKUP%"
  goto :after_backup
)
if exist "%BACKUP%" rmdir /s /q "%BACKUP%"
if exist "%BACKUP%" (
  echo   Could not clear previous backup folder at:
  echo     "%BACKUP%"
  echo   Close every Studio window and run update.cmd again. Nothing was changed.
  goto :fail
)
mkdir "%BACKUP%" 2>nul
echo   Snapshotting the current app files ...
for %%D in ("studio" "agentic-simulator" "verification" "avtt-integration" "docs") do (
  if exist "%DEST%\%%~D" (
    robocopy "%DEST%\%%~D" "%BACKUP%\%%~D" /E /R:2 /W:2 /NFL /NDL /NJH /NJS /NP >nul
    if errorlevel 8 (
      echo   Could not snapshot %%~D - nothing was changed.
      goto :fail
    )
  )
)
if exist "%DEST%\dnd-mapping" (
  robocopy "%DEST%\dnd-mapping" "%BACKUP%\dnd-mapping" /E /XD "%DEST%\dnd-mapping\tools" /R:2 /W:2 /NFL /NDL /NJH /NJS /NP >nul
  if errorlevel 8 (
    echo   Could not snapshot dnd-mapping - nothing was changed.
    goto :fail
  )
)
for %%F in (VERSION launch.cmd install.cmd update.cmd export.cmd README.txt llm.env.example) do (
  if exist "%DEST%\%%F" (
    copy /y "%DEST%\%%F" "%BACKUP%\%%F" >nul
    if errorlevel 1 (
      echo   Could not snapshot %%F ^(locked?^) - nothing was changed.
      echo   Close every Studio and cmd window, then run update.cmd again.
      goto :fail
    )
  )
)
:after_backup

rem -- 7. unpack + mirror the app surface. /XD with FULL paths excludes
rem       exactly the once-shipped packs and the data dir (a bare name
rem       would exclude same-named dirs at ANY depth - the install.cmd
rem       lesson). campaign-data is excluded on BOTH sides: the payload
rem       normally carries only an empty seed, and the dest-side exclude
rem       is what guarantees the friend's campaigns survive even a
rem       payload that carries no seed at all (found by the updater's
rem       own end-to-end test). /XF keeps the friend's key file and the
rem       installer's log. Everything else on the dest side that the
rem       payload does not carry is DELETED - that is the /MIR
rem       contract, and the snapshot answers it.
echo   Swapping in %LATEST% ...
if exist "%UNPACK%" rmdir /s /q "%UNPACK%"
if exist "%UNPACK%" (
  echo   Could not clear temporary unpack folder. Nothing was changed.
  goto :fail
)
rem -- 7a. unpack. Expand-Archive is deliberately NOT used (ticket 89): on
rem       GitHub's windows-latest runners it throws "Cannot find an overload
rem       for ExtractToDirectory" - and a failed cmdlet does not fail
rem       powershell -Command, which exits 0 all the same. That 0 once took
rem       an EMPTY unpack to the robocopy /MIR below and on to "Updated".
rem       The payload is extracted with .NET directly instead, under
rem       ErrorActionPreference Stop, refusing unsafe entry names and
rem       anything that would land outside the unpack folder
rem       (:unpack_payload, end of file). Unpacking can lose a race with
rem       antivirus scanning the fresh download (seen live), so: one bounded
rem       retry, five seconds apart.
set "CS_ZIP=%ZIP%"
set "CS_UNPACK=%UNPACK%"
call :unpack_payload
if defined UNPACK_OK goto :unpacked
echo   Unpack hiccupped ^(often antivirus holding the fresh download^) - retrying once...
rem timeout.exe exits at once when stdin is redirected, so it cannot space the retries
powershell -NoProfile -Command "Start-Sleep -Seconds 5" >nul 2>&1
call :unpack_payload
:unpacked
if not defined UNPACK_OK (
  echo   Could not unpack the payload. Nothing was changed.
  goto :fail
)

rem -- 7b. the unpack is a complete payload before anything is mirrored. A
rem       /MIR from an empty or partial unpack DELETES the install, and the
rem       updater used to go right on to "Updated" (ticket 89). VERSION must
rem       carry the release whose hash was just verified, and the app itself
rem       must be there - the minimum every payload build_release.py stages.
set "PAYLOAD_RELEASE="
findstr /B /C:"app-release:" "%UNPACK%\VERSION" > "%WORK%\payload.txt" 2>nul
for /f "usebackq tokens=2" %%A in ("%WORK%\payload.txt") do set "PAYLOAD_RELEASE=%%A"
if not defined PAYLOAD_RELEASE goto :bad_payload
if not "%PAYLOAD_RELEASE%"=="%LATEST%" goto :bad_payload
if not exist "%UNPACK%\studio\server.py" goto :bad_payload
goto :payload_ok
:bad_payload
echo   The download did not unpack into a complete payload for %LATEST%.
echo   Nothing was changed - this is worth reporting.
goto :fail
:payload_ok
robocopy "%UNPACK%" "%DEST%" /MIR /XD "%UNPACK%\campaign-data" "%DEST%\campaign-data" "%DEST%\campaigns" "%DEST%\runtime" "%DEST%\dnd-mapping\tools" "%BACKUP%" /XF llm.env install-log.txt /R:5 /W:2 /NFL /NDL /NJH /NJS /NP >nul
set "RC=%ERRORLEVEL%"
echo [%DATE% %TIME%] update robocopy exit %RC% ^(target %LATEST%^) >> "%DEST%\install-log.txt"
if %RC% GEQ 8 (
  echo   The swap did not finish cleanly ^(robocopy exit %RC%^).
  echo   Your previous app files are kept in:
  echo     "%BACKUP%"
  echo   Close every Studio window and run update.cmd again - a clean
  echo   run keeps the backup and swaps again.
  goto :fail
)

rem -- 8. stamp completion like install.cmd does, clean up, report --
copy /y "%DEST%\VERSION" "%DEST%\.install-complete" >nul
if errorlevel 1 (
  echo   Could not write completion stamp ^(.install-complete^).
  echo   Your previous app files are kept in:
  echo     "%BACKUP%"
  echo   Close every Studio window and run update.cmd again.
  goto :fail
)
call :clear_backup
echo [%DATE% %TIME%] update complete - %LATEST% >> "%DEST%\install-log.txt"
echo.
echo   Updated to %LATEST%. Start Campaign Studio from the desktop
echo   shortcut - your campaigns and key were never touched.
goto :ok

:ok
rmdir /s /q "%WORK%" >nul 2>&1
rem pause BEFORE :drop_self_copy at every exit of the staged copy (the
rem deleter fires one ping beat later and would delete this script
rem under a friend still reading - seen live: exit code 1 and "The
rem system cannot find the path specified." after a GOOD update).
if not defined STUDIO_NO_BROWSER (
  echo.
  echo   Press any key to close.
  pause >nul
)
call :drop_self_copy
exit /b 0

:fail
rmdir /s /q "%WORK%" >nul 2>&1
if not defined STUDIO_NO_BROWSER (
  echo.
  echo   Press any key to close.
  pause >nul
)
call :drop_self_copy
exit /b 1

rem -- 93. remove the staging copy's folder (:ok, :fail and the work-dir
rem       refusal above all run it). This script IS the copy inside that
rem       folder, so the removal cannot be synchronous: a batch that
rem       deleted the folder it is executing from could not read its next
rem       line - exit /b, and the exit code with it, would never run. So
rem       each exit first detaches a one-shot deleter: it waits one ping
rem       beat for this script to finish reading and exit, then removes
rem       the folder. The doubled percents hand the child the variable
rem       NAME unexpanded - the child expands it from its own environment,
rem       so a hostile character in TEMP (an & from the username) cannot
rem       split this command line. If the beat were ever too short, one
rem       folder would survive that run - the pre-93 behavior - instead
rem       of the exit code being truncated.
:drop_self_copy
if not defined CS_SELF_DIR goto :eof
start "" /b cmd /c "ping -n 2 127.0.0.1 >nul 2>&1 & rmdir /s /q "%%CS_SELF_DIR%%" >nul 2>&1"
goto :eof

:unpack_payload
rem Extracts every entry of the CS_ZIP file into the CS_UNPACK folder and
rem sets UNPACK_OK=1 only when all of them landed. Each caret-continued line
rem below is one argument; PowerShell joins them into a single command, so
rem no line may hold a double quote. Any failure is a throw: under Stop that
rem exits 1, and the && keeps UNPACK_OK unset.
set "UNPACK_OK="
if exist "%CS_UNPACK%" rmdir /s /q "%CS_UNPACK%" >nul 2>&1
powershell -NoProfile -Command ^
  "$ErrorActionPreference='Stop';" ^
  "Add-Type -AssemblyName System.IO.Compression.FileSystem;" ^
  "$bs=[string][char]92;" ^
  "$null=[System.IO.Directory]::CreateDirectory($env:CS_UNPACK);" ^
  "$root=[System.IO.Path]::GetFullPath($env:CS_UNPACK)+$bs;" ^
  "$z=[System.IO.Compression.ZipFile]::OpenRead($env:CS_ZIP);" ^
  "try {" ^
  "  if($z.Entries.Count -eq 0){throw 'the payload archive is empty'};" ^
  "  foreach($e in $z.Entries){" ^
  "    $name=$e.FullName.Replace('/',$bs);" ^
  "    if($name -eq '' -or $name -eq '.') {continue};" ^
  "    if($name.Contains(':') -or $name.StartsWith($bs+$bs+'.') -or $name.StartsWith($bs+$bs+'?')){throw ('unsafe entry: '+$name)};" ^
  "    if($name -match '(^|\\)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?$'){throw ('unsafe entry: '+$name)};" ^
  "    $target=[System.IO.Path]::GetFullPath([System.IO.Path]::Combine($root,$name));" ^
  "    if(-not $target.StartsWith($root,[System.StringComparison]::OrdinalIgnoreCase)){throw ('unsafe entry: '+$name)};" ^
  "    if($e.FullName.EndsWith('/')){[System.IO.Directory]::CreateDirectory($target) | Out-Null; continue};" ^
  "    [System.IO.Directory]::CreateDirectory([System.IO.Path]::GetDirectoryName($target)) | Out-Null;" ^
  "    $i=$e.Open(); $o=[System.IO.File]::Open($target,[System.IO.FileMode]::Create);" ^
  "    try {$i.CopyTo($o)} finally {$o.Dispose(); $i.Dispose()};" ^
  "  }" ^
  "} finally {$z.Dispose()}" ^
  && set "UNPACK_OK=1"
goto :eof

:clear_backup
rem the backup removal can lose a race with antivirus (seen live: rd
rem fails once, succeeds seconds later) - retry once, then DISCLOSE
rem rather than claim a clean state that is not there.
rmdir /s /q "%BACKUP%" >nul 2>&1
rem the pause cannot be timeout.exe: it exits at once while stdin is redirected
if exist "%BACKUP%" (
  powershell -NoProfile -Command "Start-Sleep -Seconds 5" >nul 2>&1
  rmdir /s /q "%BACKUP%" >nul 2>&1
)
if exist "%BACKUP%" (
  echo.
  echo   Note: the safety copy at
  echo     "%BACKUP%"
  echo   could not be removed just now ^(often antivirus holding it^).
  echo   It is only a snapshot of the old program files - the next
  echo   update clears it first thing, or delete the folder by hand.
)
goto :eof

:bridge_old_updater
rem Ticket 98 bridge for the two shipped v0.1.1 updaters (0a4174b and
rem 387d110), which ran robocopy /MIR from the install dir and resumed
rem inside this new file at CRLF offsets 8,024 / 8,209. Runs with their
rem variables (DEST, BACKUP, ZIP, UNPACK, META, LATEST) and ERRORLEVEL
rem still holding robocopy's exit code. Captures RC BEFORE logging so
rem echo never clobbers ERRORLEVEL (the ticket 74 fix).
set "RC=%ERRORLEVEL%"
echo [%DATE% %TIME%] update robocopy exit %RC% ^(target %LATEST%^) >> "%DEST%\install-log.txt"
if %RC% GEQ 8 (
  echo   The swap did not finish cleanly ^(robocopy exit %RC%^).
  echo   Your previous app files are kept in:
  echo     "%BACKUP%"
  echo   Close every Studio window and run update.cmd again - a clean
  echo   run keeps the backup and swaps again.
  del "%ZIP%" >nul 2>&1
  rmdir /s /q "%UNPACK%" >nul 2>&1
  del "%META%" >nul 2>&1
  if not defined STUDIO_NO_BROWSER (
    echo.
    echo   Press any key to close.
    pause >nul
  )
  exit /b 1
)
copy /y "%DEST%\VERSION" "%DEST%\.install-complete" >nul
if errorlevel 1 (
  echo   Could not write completion stamp ^(.install-complete^).
  echo   Your previous app files are kept in:
  echo     "%BACKUP%"
  del "%ZIP%" >nul 2>&1
  rmdir /s /q "%UNPACK%" >nul 2>&1
  del "%META%" >nul 2>&1
  if not defined STUDIO_NO_BROWSER (
    echo.
    echo   Press any key to close.
    pause >nul
  )
  exit /b 1
)
call :clear_backup
del "%ZIP%" >nul 2>&1
rmdir /s /q "%UNPACK%" >nul 2>&1
del "%META%" >nul 2>&1
echo [%DATE% %TIME%] update complete - %LATEST% >> "%DEST%\install-log.txt"
echo.
echo   Updated to %LATEST%. Start Campaign Studio from the desktop
echo   shortcut - your campaigns and key were never touched.
if not defined STUDIO_NO_BROWSER (
  echo.
  echo   Press any key to close.
  pause >nul
)
exit /b 0
