@echo off
setlocal
rem The friend-visible updater (ticket 52, hardened ticket 74). Double-click
rem this in the install root (or run it from anywhere): it asks the repo's
rem latest GitHub release, compares it to this install's stamp block,
rem downloads the app payload (a few MB), hash-verifies it against the
rem release body, snapshots the current app files, then mirrors the app
rem surface over the install. It NEVER touches campaign-data/, llm.env,
rem runtime/, or dnd-mapping\tools\ - the once-shipped packs and the
rem friend's data and key stay exactly as they are. Explicit, never
rem silent: every step prints what it is doing, and any failed check
rem keeps the current tree and says so plainly. launch.cmd NEVER calls
rem this - updating is a gesture the DM chooses.
rem
rem The native-tool chain, so a friend needs nothing installed:
rem   powershell (always present)  - query the release, parse it
rem   curl.exe (Windows 10 1803+)  - download the payload
rem   certutil (always present)    - SHA256 the download
rem   Expand-Archive via powershell- unpack (the payload is a ZIP)
rem   robocopy (always present)    - snapshot + swap
rem UPDATE_API_BASE overrides the releases/latest URL - test seam only.

rem -- 0. stage a copy in TEMP and transfer control without `call` so
rem       robocopy /MIR never overwrites the script cmd.exe is reading --
if defined CS_UPDATE_STAGED goto :staged
set "CS_UPDATE_STAGED=1"
set "CS_SELF_DIR=%TEMP%\cs-update-self-%RANDOM%-%RANDOM%"
mkdir "%CS_SELF_DIR%" 2>nul
copy /y "%~f0" "%CS_SELF_DIR%\update.cmd" >nul
if errorlevel 1 (
  echo   Could not stage updater copy in "%TEMP%". Nothing was changed.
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
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $api=$env:CS_API; $r = Invoke-RestMethod -Uri $api -TimeoutSec 30; $tag = [string]$r.tag_name; if ($tag -notmatch '^v?[0-9]+\.[0-9]+\.[0-9]+([+-][A-Za-z0-9._-]+)?$') { throw ('unsafe release tag: ' + $tag) }; $a = $r.assets | Where-Object { $_.name -like 'CampaignStudio-app-*' } | Select-Object -First 1; if (-not $a) { throw 'the latest release carries no CampaignStudio-app-* asset' }; $u = [string]$a.browser_download_url; $uri = $null; if (-not [Uri]::TryCreate($u, [UriKind]::Absolute, [ref]$uri)) { throw 'unparseable asset URL' }; $localTest = ($api -match '^http://(127\.0\.0\.1|localhost)(:[0-9]+)?/'); if ($uri.Scheme -ne 'https' -and -not ($localTest -and $uri.Scheme -eq 'http' -and ($uri.Host -eq '127.0.0.1' -or $uri.Host -eq 'localhost'))) { throw ('refused asset URL scheme/host: ' + $u) }; if ($u -match '[\s\x22\x3c\x3e\x7c\x26\x5e\x60]') { throw 'unsafe characters in asset URL' }; if ($r.body -notmatch 'sha256: ([0-9a-f]{64})') { throw 'the release body carries no parseable sha256 line' }; Write-Output ('latest: ' + $tag); Write-Output ('asset: ' + $u); Write-Output ('sha256: ' + $Matches[1])" > "%META%"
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
if errorlevel 2 (
  echo   Kept current. Run update.cmd again any time.
  goto :ok
)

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
rem Expand-Archive can lose a race with antivirus scanning the fresh
rem download (seen live: fails right after heavy disk activity, passes
rem on the identical retry). One bounded retry, five seconds apart.
rem
rem Two things Expand-Archive does not do for us (ticket 89) - together
rem they once mirrored an EMPTY unpack over an install and said "Updated":
rem   - an entry it refuses, it only writes an error about and SKIPS, then
rem     exits 0. $ErrorActionPreference='Stop' makes every refusal a failed
rem     attempt, so only the retry decides.
rem   - its containment check compares the destination as TEXT, and a TEMP
rem     spelled as an 8.3 short name (C:\Users\RUNNER~1\...) got EVERY entry
rem     refused. Both paths are handed over in long form instead, resolved
rem     by Get-Item inside the same call.
rem Step 7b then verifies the unpack is a complete payload before the mirror.
set "CS_ZIP=%ZIP%"
set "CS_UNPACK=%UNPACK%"
set "UNPACK_OK="
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $zip=(Get-Item -LiteralPath $env:CS_ZIP).FullName; $null=[System.IO.Directory]::CreateDirectory($env:CS_UNPACK); $dst=(Get-Item -LiteralPath $env:CS_UNPACK).FullName; Expand-Archive -LiteralPath $zip -DestinationPath $dst -Force" && set "UNPACK_OK=1"
if defined UNPACK_OK goto :unpacked
echo   Unpack hiccupped ^(often antivirus holding the fresh download^) - retrying once...
rem timeout.exe exits at once when stdin is redirected, so it cannot space the retries
powershell -NoProfile -Command "Start-Sleep -Seconds 5" >nul 2>&1
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $zip=(Get-Item -LiteralPath $env:CS_ZIP).FullName; $null=[System.IO.Directory]::CreateDirectory($env:CS_UNPACK); $dst=(Get-Item -LiteralPath $env:CS_UNPACK).FullName; Expand-Archive -LiteralPath $zip -DestinationPath $dst -Force" && set "UNPACK_OK=1"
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
echo [%DATE% %TIME%] update complete - %LATEST% >> "%DEST%\install-log.txt"
echo.
echo   Updated to %LATEST%. Start Campaign Studio from the desktop
echo   shortcut - your campaigns and key were never touched.
goto :ok

:ok
rmdir /s /q "%WORK%" >nul 2>&1
exit /b 0

:fail
rmdir /s /q "%WORK%" >nul 2>&1
exit /b 1
