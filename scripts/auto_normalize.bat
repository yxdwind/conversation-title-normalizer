@echo off
setlocal
set "SCRIPT=%~dp0auto_normalize.py"
set "LOG=%~dp0auto_normalize_stdout.log"
set "PY="

if exist "%~dp0..\.venv\Scripts\python.exe" set "PY=%~dp0..\.venv\Scripts\python.exe"
if defined PY goto run

for /f "delims=" %%P in ('where python 2^>nul') do if not defined PY set "PY=%%P"
if defined PY goto run

for /f "delims=" %%P in ('where py 2^>nul') do if not defined PY set "PY=%%P"
if defined PY goto runpy

echo [%date% %time%] No Python interpreter found >> "%LOG%"
exit /b 1

:runpy
"%PY%" -3 "%SCRIPT%" --apply >> "%LOG%" 2>&1
exit /b %ERRORLEVEL%

:run
"%PY%" "%SCRIPT%" --apply >> "%LOG%" 2>&1
exit /b %ERRORLEVEL%
