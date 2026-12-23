@echo off
cd /d "%~dp0"

where py >nul 2>nul
if %ERRORLEVEL%==0 (
  set "PY=py -3"
) else (
  set "PY=python"
)

if "%~1"=="--test" (
  %PY% -c "from bootstrap import _ensure_venv, _ensure_requirements; _ensure_venv(); _ensure_requirements()"
  if errorlevel 1 exit /b 1
  if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m pytest
  ) else (
    ".venv\bin\python.exe" -m pytest
  )
  exit /b %ERRORLEVEL%
)

%PY% ui\app.py
