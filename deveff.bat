@echo off
setlocal DisableDelayedExpansion

REM DevEff Manager - Windows CMD Task Runner (No Admin Rights, No PowerShell Required)
REM Note: Delayed expansion is intentionally OFF so paths/URLs containing `!` stay intact.
set "ORIG_CP="
for /f "tokens=2 delims=:" %%A in ('chcp') do set "ORIG_CP=%%A"
chcp 65001 >nul

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUNBUFFERED=1"
set "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1"
set "OPENCODE_BROWSER_AUTO_UPDATE=off"

if "%DEVEFF_HOST%"=="" set "DEVEFF_HOST=127.0.0.1"
if "%DEVEFF_PORT%"=="" set "DEVEFF_PORT=8000"

set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"
set "BACKEND_DIR=%ROOT_DIR%\backend"
set "FRONTEND_DIR=%ROOT_DIR%\frontend"
set "DATA_DIR=%ROOT_DIR%\data"

set "PYTHON_EXE=uv"
set "PYTHON_PREFIX=run python"
if exist "%BACKEND_DIR%\.venv\Scripts\python.exe" (
  set "PYTHON_EXE=%BACKEND_DIR%\.venv\Scripts\python.exe"
  set "PYTHON_PREFIX="
)

set "CMD=%~1"
set "RC=0"

if "%CMD%"=="" goto :help
if /i "%CMD%"=="help" goto :help
if /i "%CMD%"=="setup" goto :setup
if /i "%CMD%"=="setup-offline" goto :setup_offline
if /i "%CMD%"=="probe-env" goto :probe_env
if /i "%CMD%"=="migrate" goto :migrate
if /i "%CMD%"=="seed-mock" goto :seed_mock
if /i "%CMD%"=="backup-db" goto :backup_db
if /i "%CMD%"=="backend" goto :backend
if /i "%CMD%"=="frontend" goto :frontend
if /i "%CMD%"=="build-frontend" goto :build_frontend
if /i "%CMD%"=="dev" goto :dev
if /i "%CMD%"=="serve-single" goto :serve_single
if /i "%CMD%"=="serve-prebuilt" goto :serve_prebuilt
if /i "%CMD%"=="browser-login" goto :browser_login
if /i "%CMD%"=="sync-shenbing" goto :sync_shenbing
if /i "%CMD%"=="inspect-snapshot" goto :inspect_snapshot
if /i "%CMD%"=="acp-check" goto :acp_check
if /i "%CMD%"=="lint" goto :lint
if /i "%CMD%"=="test" goto :test

echo [DevEff] Unknown command: %CMD%
set "RC=1"
goto :help

:help
echo DevEff Manager - Windows CMD Commands (Zero Admin / No PowerShell)
echo.
echo   deveff.bat setup            Install backend (uv) and frontend (npm), init .env and SQLite
echo   deveff.bat setup-offline    Install runtime dependencies from bundled wheels and migrate SQLite
echo   deveff.bat probe-env        Write local environment diagnostics to data\probe_env_report.*
echo   deveff.bat migrate          Run Alembic migrations to data\deveff.db
echo   deveff.bat seed-mock        Seed isolated demo DB (data\deveff_mock.db) with 8-stage + UAT mock data
echo   deveff.bat backup-db        Create WAL-consistent SQLite backup into data\backups\
echo   deveff.bat serve-prebuilt   Run single-process FastAPI using prebuilt frontend\dist (offline friendly)
echo   deveff.bat serve-single     Build frontend and run single-process FastAPI on %DEVEFF_HOST%:%DEVEFF_PORT%
echo   deveff.bat dev              Launch FastAPI and Vite in two CMD windows
echo   deveff.bat backend          Run FastAPI backend only on http://%DEVEFF_HOST%:%DEVEFF_PORT%
echo   deveff.bat frontend         Run Vite frontend only on http://127.0.0.1:5173
echo   deveff.bat build-frontend   Build static bundle into frontend\dist
echo   deveff.bat browser-login    Verify daily Chrome extension / intranet SSO session
echo   deveff.bat sync-shenbing    Sync real Shenbing data via @playwright/mcp
echo   deveff.bat inspect-snapshot [URL] Capture sanitized Shenbing XHR list and accessibility snapshot
echo   deveff.bat acp-check        Verify ACP JSON-RPC handshake with local OpenCode
echo   deveff.bat lint             Run ruff, mypy, tsc, and eslint
echo   deveff.bat test             Run backend pytest and frontend vitest
goto :cleanup

:setup
if not exist "%DATA_DIR%" mkdir "%DATA_DIR%"
if not exist "%BACKEND_DIR%\.env" (
  copy "%BACKEND_DIR%\.env.example" "%BACKEND_DIR%\.env" >nul || (set "RC=1" & goto :cleanup)
  echo [DevEff] Created backend\.env from backend\.env.example
)
pushd "%BACKEND_DIR%" || (set "RC=1" & goto :cleanup)
uv sync --extra dev || (popd & set "RC=1" & goto :cleanup)
popd
pushd "%FRONTEND_DIR%" || (set "RC=1" & goto :cleanup)
call npm ci || call npm install || (popd & set "RC=1" & goto :cleanup)
popd
call "%~f0" migrate || (set "RC=1" & goto :cleanup)
if exist "%ROOT_DIR%\.git" (
  git config core.hooksPath .githooks
  echo [DevEff] Configured git hooksPath -^> .githooks
)
echo [DevEff] Setup completed.
goto :cleanup

:setup_offline
pushd "%BACKEND_DIR%" || (set "RC=1" & goto :cleanup)
call :install_offline
set "RC=%ERRORLEVEL%"
popd
if not "%RC%"=="0" goto :cleanup
goto :migrate

:install_offline
if not exist ".venv\Scripts\python.exe" (
  where uv >nul 2>&1 && uv --offline venv --no-python-downloads --python 3.12 .venv
  if not exist ".venv\Scripts\python.exe" (
    where uv >nul 2>&1 && uv --offline venv --no-python-downloads --python 3.11 .venv
  )
  if not exist ".venv\Scripts\python.exe" py -3.12 -m venv .venv
  if not exist ".venv\Scripts\python.exe" py -3.11 -m venv .venv
  if not exist ".venv\Scripts\python.exe" python -m venv .venv
)
if not exist ".venv\Scripts\python.exe" (
  echo [DevEff] Install user-mode CPython 3.12 or 3.11 x64 first.>&2
  exit /b 1
)
set "WHEEL_TAG="
for /f %%V in ('.venv\Scripts\python.exe -c "import sys, sysconfig; assert sysconfig.get_platform() == 'win-amd64' and sys.implementation.name == 'cpython' and sys.version_info[:2] in ((3, 11), (3, 12)); print(sys.version_info.major * 100 + sys.version_info.minor)"') do set "WHEEL_TAG=py%%V"
if not defined WHEEL_TAG (
  echo [DevEff] The backend venv must use CPython 3.11 or 3.12 x64.>&2
  exit /b 1
)
set "WHEEL_DIR=%ROOT_DIR%\offline-wheels\%WHEEL_TAG%"
if not exist "%WHEEL_DIR%\" set "WHEEL_DIR=%ROOT_DIR%\offline-wheels"
if not exist "%WHEEL_DIR%\*.whl" (
  echo [DevEff] Offline wheels missing in "%WHEEL_DIR%".>&2
  exit /b 1
)
set "PYTHON_EXE=%BACKEND_DIR%\.venv\Scripts\python.exe"
set "PYTHON_PREFIX="
"%PYTHON_EXE%" -m pip --version >nul 2>&1 || "%PYTHON_EXE%" -m ensurepip --upgrade || exit /b 1
"%PYTHON_EXE%" -m pip --isolated install --no-index --only-binary=:all: --find-links "%WHEEL_DIR%" -r requirements-runtime.txt || exit /b 1
"%PYTHON_EXE%" -m pip check || exit /b 1
if not exist ".env" (
  copy /-y ".env.example" ".env" >nul || exit /b 1
)
exit /b 0

:probe_env
pushd "%BACKEND_DIR%" || (set "RC=1" & goto :cleanup)
"%PYTHON_EXE%" %PYTHON_PREFIX% -m app.collector.cli probe-env
set "RC=%ERRORLEVEL%"
popd
goto :cleanup

:migrate
if not exist "%DATA_DIR%" mkdir "%DATA_DIR%"
pushd "%BACKEND_DIR%" || (set "RC=1" & goto :cleanup)
"%PYTHON_EXE%" %PYTHON_PREFIX% -m alembic upgrade head
set "RC=%ERRORLEVEL%"
popd
goto :cleanup

:seed_mock
pushd "%BACKEND_DIR%" || (set "RC=1" & goto :cleanup)
"%PYTHON_EXE%" %PYTHON_PREFIX% -m app.collector.cli sync-mock
set "RC=%ERRORLEVEL%"
popd
goto :cleanup

:backup_db
pushd "%BACKEND_DIR%" || (set "RC=1" & goto :cleanup)
"%PYTHON_EXE%" %PYTHON_PREFIX% -m app.collector.cli backup-db
set "RC=%ERRORLEVEL%"
popd
goto :cleanup

:backend
pushd "%BACKEND_DIR%" || (set "RC=1" & goto :cleanup)
"%PYTHON_EXE%" %PYTHON_PREFIX% -m uvicorn app.main:app --host %DEVEFF_HOST% --port %DEVEFF_PORT% --workers 1
set "RC=%ERRORLEVEL%"
popd
goto :cleanup

:frontend
pushd "%FRONTEND_DIR%" || (set "RC=1" & goto :cleanup)
call npm run dev -- --host 127.0.0.1 --port 5173
set "RC=%ERRORLEVEL%"
popd
goto :cleanup

:build_frontend
pushd "%FRONTEND_DIR%" || (set "RC=1" & goto :cleanup)
call npm run build
set "RC=%ERRORLEVEL%"
popd
goto :cleanup

:dev
echo [DevEff] Launching FastAPI (http://%DEVEFF_HOST%:%DEVEFF_PORT%) and Vite (http://127.0.0.1:5173)...
start "DevEff Backend" /D "%BACKEND_DIR%" cmd /k ""%~f0" backend"
start "DevEff Frontend" /D "%FRONTEND_DIR%" cmd /k "npm run dev -- --host 127.0.0.1 --port 5173"
goto :cleanup

:serve_single
call "%~f0" build-frontend || (set "RC=1" & goto :cleanup)
goto :serve_prebuilt

:serve_prebuilt
if not exist "%FRONTEND_DIR%\dist\index.html" (
  echo [DevEff] frontend\dist\index.html not found. Run `deveff.bat build-frontend` or unpack prebuilt dist first.
  set "RC=1"
  goto :cleanup
)
call "%~f0" migrate || (set "RC=1" & goto :cleanup)
echo [DevEff] Starting single-process server at http://%DEVEFF_HOST%:%DEVEFF_PORT% ...
pushd "%BACKEND_DIR%" || (set "RC=1" & goto :cleanup)
set "SERVE_FRONTEND_DIST=true"
"%PYTHON_EXE%" %PYTHON_PREFIX% -m uvicorn app.main:app --host %DEVEFF_HOST% --port %DEVEFF_PORT% --workers 1
set "RC=%ERRORLEVEL%"
popd
goto :cleanup

:browser_login
pushd "%BACKEND_DIR%" || (set "RC=1" & goto :cleanup)
"%PYTHON_EXE%" %PYTHON_PREFIX% -m app.collector.cli browser-login
set "RC=%ERRORLEVEL%"
popd
goto :cleanup

:sync_shenbing
pushd "%BACKEND_DIR%" || (set "RC=1" & goto :cleanup)
"%PYTHON_EXE%" %PYTHON_PREFIX% -m app.collector.cli sync-shenbing
set "RC=%ERRORLEVEL%"
popd
goto :cleanup

:inspect_snapshot
pushd "%BACKEND_DIR%" || (set "RC=1" & goto :cleanup)
if "%~2"=="" (
  "%PYTHON_EXE%" %PYTHON_PREFIX% -m app.collector.cli inspect-snapshot
) else (
  "%PYTHON_EXE%" %PYTHON_PREFIX% -m app.collector.cli inspect-snapshot --url "%~2"
)
set "RC=%ERRORLEVEL%"
popd
goto :cleanup

:acp_check
pushd "%BACKEND_DIR%" || (set "RC=1" & goto :cleanup)
"%PYTHON_EXE%" %PYTHON_PREFIX% -m app.collector.cli acp-check
set "RC=%ERRORLEVEL%"
popd
goto :cleanup

:lint
pushd "%BACKEND_DIR%" || (set "RC=1" & goto :cleanup)
uv run ruff check app tests alembic || (popd & set "RC=1" & goto :cleanup)
uv run mypy app || (popd & set "RC=1" & goto :cleanup)
popd
pushd "%FRONTEND_DIR%" || (set "RC=1" & goto :cleanup)
call npx tsc --noEmit || (popd & set "RC=1" & goto :cleanup)
call npm run lint || (popd & set "RC=1" & goto :cleanup)
popd
goto :cleanup

:test
pushd "%BACKEND_DIR%" || (set "RC=1" & goto :cleanup)
uv run pytest -v || (popd & set "RC=1" & goto :cleanup)
popd
pushd "%FRONTEND_DIR%" || (set "RC=1" & goto :cleanup)
call npm run test || (popd & set "RC=1" & goto :cleanup)
popd
goto :cleanup

:cleanup
if defined ORIG_CP chcp %ORIG_CP% >nul 2>&1
exit /b %RC%
