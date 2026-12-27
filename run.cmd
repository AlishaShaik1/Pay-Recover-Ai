@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not defined PAYRECOVER_API_PORT set "PAYRECOVER_API_PORT=8000"
if not defined PAYRECOVER_FRONTEND_PORT set "PAYRECOVER_FRONTEND_PORT=5173"

if /i "%~1"=="help" goto usage
if /i "%~1"=="--help" goto usage
if /i "%~1"=="setup" goto setup
if /i "%~1"=="migrate" goto migrate
if /i "%~1"=="api" goto api
if /i "%~1"=="worker" goto worker
if /i "%~1"=="frontend" goto frontend
if "%~1"=="" goto all
if /i "%~1"=="all" goto all
goto usage

:setup
where.exe uv >nul 2>nul || (
    echo Install uv, then run run.cmd setup again.
    exit /b 1
)
where.exe npm.cmd >nul 2>nul || goto no_node
pushd backend || exit /b 1
uv sync --locked
set "status=%errorlevel%"
popd
if not "%status%"=="0" exit /b %status%
pushd frontend || exit /b 1
call npm.cmd ci
set "status=%errorlevel%"
popd
exit /b %status%

:migrate
call :check_backend || exit /b 1
cd backend || exit /b 1
".venv\Scripts\python.exe" -m alembic upgrade head
exit /b %errorlevel%

:api
call :check_backend || exit /b 1
cd backend || exit /b 1
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port "%PAYRECOVER_API_PORT%" --reload --reload-dir app
exit /b %errorlevel%

:worker
call :check_backend || exit /b 1
cd backend || exit /b 1
".venv\Scripts\python.exe" -m app.workers --inline
exit /b %errorlevel%

:frontend
call :check_frontend || exit /b 1
cd frontend || exit /b 1
call npm.cmd run dev
exit /b %errorlevel%

:all
call :check_backend || exit /b 1
call :check_frontend || exit /b 1
start "PayRecover API" "%ComSpec%" /d /k call "%~f0" api
start "PayRecover worker" "%ComSpec%" /d /k call "%~f0" worker
start "PayRecover frontend" "%ComSpec%" /d /k call "%~f0" frontend
echo Open http://localhost:%PAYRECOVER_FRONTEND_PORT% after the services start.
exit /b 0

:check_backend
if not exist ".env" if not exist "backend\.env" (
    echo Copy .env.example to .env before starting the backend.
    exit /b 1
)
if not exist "backend\.venv\Scripts\python.exe" goto no_deps
exit /b 0

:check_frontend
where.exe npm.cmd >nul 2>nul || goto no_node
if not exist "frontend\node_modules\.bin\vite.cmd" goto no_deps
exit /b 0

:no_node
echo Install Node.js with npm before running the frontend.
exit /b 1

:no_deps
echo Run run.cmd setup to install the project dependencies.
exit /b 1

:usage
echo Usage: run.cmd [all ^| setup ^| migrate ^| api ^| worker ^| frontend ^| help]
echo Run setup and migrate before the first start. The default is all.
exit /b 0
