@echo off
cd /d "%~dp0"

set "PYEXE="
where py >nul 2>nul
if %ERRORLEVEL%==0 (
  for /f "delims=" %%I in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do set "PYEXE=%%I"
)

if not defined PYEXE (
  where python >nul 2>nul
  if %ERRORLEVEL%==0 (
    for /f "delims=" %%I in ('python -c "import sys; print(sys.executable)" 2^>nul') do set "PYEXE=%%I"
  )
)

if not defined PYEXE (
  echo Install official Windows Python 3.11+ from https://www.python.org/downloads/
  echo Then run: py -3 ui\app.py
  exit /b 1
)

echo %PYEXE% | find /i "msys64" >nul
if %ERRORLEVEL%==0 goto :badpython
echo %PYEXE% | find /i "mingw" >nul
if %ERRORLEVEL%==0 goto :badpython
echo %PYEXE% | find /i "\git\usr\bin" >nul
if %ERRORLEVEL%==0 goto :badpython
echo %PYEXE% | find /i "WindowsApps" >nul
if %ERRORLEVEL%==0 goto :badpython

if "%~1"=="--test" (
  "%PYEXE%" -c "from bootstrap import _ensure_venv, _ensure_requirements; _ensure_venv(); _ensure_requirements()"
  if errorlevel 1 exit /b 1
  if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m pytest
  ) else (
    echo Official Windows virtualenv was not created. Delete .venv and retry.
    exit /b 1
  )
  exit /b %ERRORLEVEL%
)

"%PYEXE%" ui\app.py
exit /b %ERRORLEVEL%

:badpython
echo This project needs official Windows Python from https://www.python.org/downloads/
echo MSYS2, Git Bash, and the Microsoft Store stub cannot install the dashboard packages.
echo Detected: %PYEXE%
exit /b 1
