@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo   EvalKit - LLM output verification console
echo ============================================
echo.
python -c "import sys" >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Python not found in PATH.
  pause
  exit /b 1
)
echo Starting server at http://127.0.0.1:8765/
echo Keep this window open. Press Ctrl+C to stop.
echo.
python -m evalkit.cli serve --port 8765
pause
