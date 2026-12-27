@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  py -3 -m venv .venv || exit /b 1
)
call .venv\Scripts\activate.bat
python -m pip install -r requirements.txt || exit /b 1
if exist .env (
  python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --env-file .env
) else (
  python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
)
