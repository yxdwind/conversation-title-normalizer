@echo off
setlocal
set "SCRIPT=%~dp0auto_normalize.py"
set "LOG=%~dp0auto_normalize_stdout.log"
python "%SCRIPT%" --apply >> "%LOG%" 2>&1
exit /b %ERRORLEVEL%
