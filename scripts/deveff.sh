#!/usr/bin/env bash
set -euo pipefail

# DevEff Manager - Cross-Platform Task Runner for Windows Git Bash & macOS Bash
# Zero admin rights required; zero PowerShell dependency.
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8
export PYTHONUNBUFFERED=1
export PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
export OPENCODE_BROWSER_AUTO_UPDATE=off

DEVEFF_HOST="${DEVEFF_HOST:-127.0.0.1}"
DEVEFF_PORT="${DEVEFF_PORT:-8000}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
BACKEND_DIR="${ROOT_DIR}/backend"
FRONTEND_DIR="${ROOT_DIR}/frontend"
DATA_DIR="${ROOT_DIR}/data"

is_windows_bash() {
  case "$(uname -s 2>/dev/null || echo "")" in
    MINGW*|MSYS*|CYGWIN*) return 0 ;;
    *) return 1 ;;
  esac
}

if is_windows_bash; then
  VENV_PYTHON="./.venv/Scripts/python.exe"
else
  VENV_PYTHON="./.venv/bin/python"
fi

run_python() (
  cd "${BACKEND_DIR}"
  if [[ -x "${VENV_PYTHON}" ]]; then
    exec "${VENV_PYTHON}" "$@"
  fi
  exec uv run python "$@"
)

install_offline() (
  cd "${BACKEND_DIR}"
  if [[ ! -x "${VENV_PYTHON}" ]] && command -v uv >/dev/null; then
    uv --offline venv --no-python-downloads --python 3.12 .venv ||
      uv --offline venv --no-python-downloads --python 3.11 .venv || true
  fi
  if [[ ! -x "${VENV_PYTHON}" ]] && is_windows_bash && command -v py >/dev/null; then
    py -3.12 -m venv .venv || py -3.11 -m venv .venv || true
  fi
  if [[ ! -x "${VENV_PYTHON}" ]]; then
    if command -v python >/dev/null; then
      python -m venv .venv
    else
      python3 -m venv .venv
    fi
  fi
  local wheel_tag wheel_dir
  if ! wheel_tag=$("${VENV_PYTHON}" -c 'import sys, sysconfig
assert sys.implementation.name == "cpython" and sys.version_info[:2] in ((3, 11), (3, 12))
assert sys.platform != "win32" or sysconfig.get_platform() == "win-amd64"
print(f"py{sys.version_info.major}{sys.version_info.minor}")'); then
    echo "[DevEff] The backend venv must use CPython 3.11 or 3.12 (x64 on Windows)." >&2
    return 1
  fi
  wheel_dir="${ROOT_DIR}/offline-wheels/${wheel_tag}"
  [[ -d "${wheel_dir}" ]] || wheel_dir="${ROOT_DIR}/offline-wheels"
  if ! compgen -G "${wheel_dir}/*.whl" >/dev/null; then
    echo "[DevEff] Offline wheels missing in ${wheel_dir}." >&2
    return 1
  fi
  "${VENV_PYTHON}" -m pip --version >/dev/null 2>&1 ||
    "${VENV_PYTHON}" -m ensurepip --upgrade
  "${VENV_PYTHON}" -m pip --isolated install --no-index --only-binary=:all: \
    --find-links "${wheel_dir}" -r requirements-runtime.txt
  "${VENV_PYTHON}" -m pip check
  if [[ ! -f .env ]]; then
    (set -o noclobber; cat .env.example > .env)
  fi
)

run_uvicorn() {
  local extra_flags=()
  # Omit --reload on Windows so Uvicorn keeps ProactorEventLoop for ACP async subprocesses
  if ! is_windows_bash; then
    extra_flags+=("--reload")
  fi
  run_python -m uvicorn app.main:app --host "${DEVEFF_HOST}" --port "${DEVEFF_PORT}" --workers 1 "${extra_flags[@]}"
}

kill_child_pid() {
  local pid="$1"
  if [[ -z "${pid}" ]]; then
    return 0
  fi
  if is_windows_bash; then
    taskkill //PID "${pid}" //T //F >/dev/null 2>&1 || kill "${pid}" >/dev/null 2>&1 || true
  else
    kill "${pid}" >/dev/null 2>&1 || true
  fi
}

usage() {
  cat <<EOF
DevEff Manager - Git Bash / macOS Commands (Zero Admin / No PowerShell)

  bash scripts/deveff.sh setup                 Install backend (uv) & frontend (npm), init .env & SQLite
  bash scripts/deveff.sh setup-offline         Install runtime dependencies from bundled wheels and migrate SQLite
  bash scripts/deveff.sh probe-env             Write local environment diagnostics to data/probe_env_report.*
  bash scripts/deveff.sh migrate               Apply Alembic migrations to data/deveff.db
  bash scripts/deveff.sh seed-mock             Seed isolated demo DB (data/deveff_mock.db)
  bash scripts/deveff.sh backup-db             Create WAL-consistent SQLite backup into data/backups/
  bash scripts/deveff.sh serve-prebuilt        Run single-process FastAPI using prebuilt frontend/dist
  bash scripts/deveff.sh serve-single          Build frontend and run single-process FastAPI on ${DEVEFF_HOST}:${DEVEFF_PORT}
  bash scripts/deveff.sh dev                   Run FastAPI and Vite concurrently
  bash scripts/deveff.sh backend               Run FastAPI backend only
  bash scripts/deveff.sh frontend              Run Vite frontend only
  bash scripts/deveff.sh build-frontend        Build frontend static bundle into frontend/dist
  bash scripts/deveff.sh browser-login         Verify daily Chrome extension / intranet SSO session
  bash scripts/deveff.sh sync-shenbing         Sync real Shenbing data via @playwright/mcp
  bash scripts/deveff.sh inspect-snapshot URL  Capture sanitized Shenbing XHR list & accessibility snapshot
  bash scripts/deveff.sh acp-check             Verify ACP JSON-RPC handshake with local OpenCode
  bash scripts/deveff.sh lint                  Run ruff, mypy, tsc, and eslint
  bash scripts/deveff.sh test                  Run backend pytest and frontend vitest
EOF
}

cmd="${1:-help}"
shift || true

case "${cmd}" in
  help|-h|--help)
    usage
    ;;
  setup)
    mkdir -p "${DATA_DIR}"
    if [[ ! -f "${BACKEND_DIR}/.env" ]]; then
      cp "${BACKEND_DIR}/.env.example" "${BACKEND_DIR}/.env"
      echo "[DevEff] Created backend/.env from backend/.env.example"
    fi
    (cd "${BACKEND_DIR}" && uv sync --extra dev)
    (cd "${FRONTEND_DIR}" && (npm ci || npm install))
    run_python -m alembic upgrade head
    if [[ -d "${ROOT_DIR}/.git" ]]; then
      git -C "${ROOT_DIR}" config core.hooksPath .githooks
      echo "[DevEff] Configured git hooksPath -> .githooks"
    fi
    ;;
  setup-offline)
    install_offline
    mkdir -p "${DATA_DIR}"
    run_python -m alembic upgrade head
    ;;
  probe-env)
    run_python -m app.collector.cli probe-env
    ;;
  migrate)
    mkdir -p "${DATA_DIR}"
    run_python -m alembic upgrade head
    ;;
  seed-mock)
    run_python -m app.collector.cli sync-mock "$@"
    ;;
  backup-db)
    run_python -m app.collector.cli backup-db "$@"
    ;;
  backend)
    run_uvicorn
    ;;
  frontend)
    (cd "${FRONTEND_DIR}" && npm run dev -- --host 127.0.0.1 --port 5173)
    ;;
  build-frontend)
    (cd "${FRONTEND_DIR}" && npm run build)
    ;;
  dev)
    echo "[DevEff] Starting FastAPI (http://${DEVEFF_HOST}:${DEVEFF_PORT}) and Vite (http://127.0.0.1:5173)..."
    BACKEND_PID=""
    FRONTEND_PID=""
    cleanup_dev() {
      kill_child_pid "${BACKEND_PID}"
      kill_child_pid "${FRONTEND_PID}"
    }
    trap cleanup_dev EXIT INT TERM
    run_uvicorn &
    BACKEND_PID=$!
    (cd "${FRONTEND_DIR}" && npm run dev -- --host 127.0.0.1 --port 5173) &
    FRONTEND_PID=$!
    wait "${BACKEND_PID}" "${FRONTEND_PID}"
    ;;
  serve-single)
    (cd "${FRONTEND_DIR}" && npm run build)
    mkdir -p "${DATA_DIR}"
    run_python -m alembic upgrade head
    echo "[DevEff] Starting single-process server at http://${DEVEFF_HOST}:${DEVEFF_PORT} ..."
    SERVE_FRONTEND_DIST=true run_python -m uvicorn app.main:app --host "${DEVEFF_HOST}" --port "${DEVEFF_PORT}" --workers 1
    ;;
  serve-prebuilt)
    if [[ ! -f "${FRONTEND_DIR}/dist/index.html" ]]; then
      echo "[DevEff] frontend/dist/index.html not found. Run build-frontend or unpack prebuilt dist first." >&2
      exit 1
    fi
    mkdir -p "${DATA_DIR}"
    run_python -m alembic upgrade head
    echo "[DevEff] Starting prebuilt single-process server at http://${DEVEFF_HOST}:${DEVEFF_PORT} ..."
    SERVE_FRONTEND_DIST=true run_python -m uvicorn app.main:app --host "${DEVEFF_HOST}" --port "${DEVEFF_PORT}" --workers 1
    ;;
  browser-login)
    run_python -m app.collector.cli browser-login "$@"
    ;;
  sync-shenbing)
    run_python -m app.collector.cli sync-shenbing
    ;;
  inspect-snapshot)
    if [[ $# -ge 1 ]]; then
      run_python -m app.collector.cli inspect-snapshot --url "$1"
    else
      run_python -m app.collector.cli inspect-snapshot
    fi
    ;;
  acp-check)
    run_python -m app.collector.cli acp-check
    ;;
  lint)
    (cd "${BACKEND_DIR}" && uv run ruff check app tests alembic)
    (cd "${BACKEND_DIR}" && uv run mypy app)
    (cd "${FRONTEND_DIR}" && npx tsc --noEmit)
    (cd "${FRONTEND_DIR}" && npm run lint)
    ;;
  test)
    (cd "${BACKEND_DIR}" && uv run pytest -v)
    (cd "${FRONTEND_DIR}" && npm run test)
    ;;
  *)
    echo "[DevEff] Unknown command: ${cmd}" >&2
    usage
    exit 1
    ;;
esac
