@echo off
setlocal
set "TASK=AutoNormalizeConversationTitles"
set "BAT=%~dp0auto_normalize.bat"
set "MINUTES=10"

if /i "%~1"=="install"   goto install
if /i "%~1"=="status"    goto status
if /i "%~1"=="uninstall" goto uninstall
goto usage

:install
echo Registering scheduled task: %TASK%
schtasks /Create /TN "%TASK%" /SC MINUTE /MO %MINUTES% /TR "%BAT%" /F
if errorlevel 1 (
  echo REGISTRATION FAILED
  exit /b 1
)
echo.
echo Verifying task:
schtasks /Query /TN "%TASK%" /FO LIST
exit /b %errorlevel%

:status
schtasks /Query /TN "%TASK%" /FO LIST
exit /b %errorlevel%

:uninstall
schtasks /Delete /TN "%TASK%" /F
exit /b %errorlevel%

:usage
echo Usage:
echo   %~nx0 install     - register the task every %MINUTES% minutes, then verify
echo   %~nx0 status      - query task status
echo   %~nx0 uninstall   - remove the task
echo(
echo Task name : %TASK%
echo Wrapper   : %BAT%
exit /b 0
