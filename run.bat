@echo off
cd /d "%~dp0"

where py >nul 2>nul
if %ERRORLEVEL%==0 (
  py -3 main.py %*
  exit /b %ERRORLEVEL%
)

where python >nul 2>nul
if %ERRORLEVEL%==0 (
  python main.py %*
  exit /b %ERRORLEVEL%
)

echo Install official Windows Python 3.11+ from https://www.python.org/downloads/
echo Then run: py -3 main.py --invoice_path=data/invoices/invoice_1001.txt --trace
exit /b 1
