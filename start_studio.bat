@echo off
cd /d "%~dp0"
echo [PC]     http://127.0.0.1:8000
echo [MOBILE] https://bruce-1.tail15e695.ts.net:8000
start "" http://127.0.0.1:8000
python -m uvicorn studio.app:app --host 127.0.0.1 --port 8000
