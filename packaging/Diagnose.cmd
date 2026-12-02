@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"
echo Running Divar Ardakan. Keep this window open until the error appears.
echo If the application exits, please send a photo of this window to support.
echo.
if not exist "DivarArdakan.exe" (
  echo ERROR: DivarArdakan.exe not found. Extract the entire ZIP into one folder.
) else if not exist "_internal" (
  echo ERROR: _internal folder not found. Extract the entire ZIP into one folder.
) else (
  DivarArdakan.exe
  echo.
  echo Exit code: !ERRORLEVEL!
)
echo.
pause
