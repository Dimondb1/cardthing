@echo off
REM Windows: double-click to start the RipRaptor laptop helper. Close the window to stop it.
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 ripraptor_helper.py %*
) else (
  where python >nul 2>nul
  if errorlevel 1 (
    echo Python is not on this computer. Install it free from https://www.python.org/downloads/
    echo and tick "Add python.exe to PATH" during the install, then double-click this again.
  ) else (
    python ripraptor_helper.py %*
  )
)
echo.
pause
