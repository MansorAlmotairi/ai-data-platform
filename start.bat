@echo off
rem Starts the platform on this computer: http://127.0.0.1:8000
rem First run: creates the Python environment and builds the website (needs Python 3.13 and Node.js).
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo [1/3] Creating the Python environment...
  py -3.13 -m venv .venv 2>nul || python -m venv .venv || goto :nopython
  ".venv\Scripts\python" -m pip install --upgrade pip >nul
  ".venv\Scripts\python" -m pip install -r backend\requirements.txt || goto :fail
)

if not exist ".env" (
  copy ".env.example" ".env" >nul
  echo.
  echo Put your OpenRouter key in the .env file ^(LLM_API_KEY=...^), save it, then run start.bat again.
  notepad ".env"
  exit /b 1
)

if not exist "frontend\dist\index.html" (
  echo [2/3] Building the website...
  pushd frontend
  call npm install --no-audit --no-fund || goto :fail
  call npm run build || goto :fail
  popd
)

echo [3/3] Starting... the browser opens in a few seconds. Close this window to stop.
start "" cmd /c "timeout /t 4 >nul & start http://127.0.0.1:8000"
cd backend
"..\.venv\Scripts\python" -m app.main
exit /b 0

:nopython
echo Python 3.13 was not found. Install it from https://www.python.org/downloads/ and run start.bat again.
exit /b 1
:fail
echo Setup failed; see the messages above.
exit /b 1
