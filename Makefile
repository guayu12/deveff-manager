SHELL := /bin/bash
.PHONY: package-windows package-windows-delta help setup dev backend frontend build-frontend serve-prebuilt backup-db lint test migrate seed-mock browser-login sync-shenbing inspect-snapshot acp-check

ROOT_DIR := $(CURDIR)
BACKEND_DIR := $(ROOT_DIR)/backend
FRONTEND_DIR := $(ROOT_DIR)/frontend
UV := uv
PYTHON ?= python3
DEVEFF_HOST ?= 127.0.0.1
DEVEFF_PORT ?= 8000

help:
	@echo "DevEff Manager - Phase 1 Local-First MVP Commands"
	@echo ""
	@echo "  make setup            Install backend (uv) & frontend (npm) deps, init .env & SQLite"
	@echo "  make dev              Run FastAPI backend ($(DEVEFF_PORT)) + Vite frontend (5173) concurrently"
	@echo "  make backend          Run FastAPI backend with reload on http://$(DEVEFF_HOST):$(DEVEFF_PORT)"
	@echo "  make frontend         Run Vite frontend dev server on http://127.0.0.1:5173"
	@echo "  make build-frontend   Build frontend static bundle into frontend/dist"
	@echo "  make package-windows  Build the Windows x64 offline probe ZIP"
	@echo "  make package-windows-delta  Build the Windows code-only overlay ZIP"
	@echo "  make serve-prebuilt   Run single-process FastAPI using prebuilt frontend/dist"
	@echo "  make migrate          Apply Alembic migrations to data/deveff.db"
	@echo "  make seed-mock        Seed isolated demo DB (data/deveff_mock.db) with 8-stage + UAT mock data"
	@echo "  make backup-db        Create WAL-consistent SQLite backup into data/backups/"
	@echo "  make browser-login    Verify daily Chrome extension / intranet SSO session"
	@echo "  make sync-shenbing    Run real Shenbing sync via @playwright/mcp"
	@echo "  make inspect-snapshot Capture sanitized Shenbing XHR & accessibility snapshot (URL=...)"
	@echo "  make acp-check        Verify ACP JSON-RPC handshake with OpenCode"
	@echo "  make lint             Run ruff, mypy, tsc, and eslint"
	@echo "  make test             Run backend pytest and frontend vitest"

setup:
	@mkdir -p $(ROOT_DIR)/data
	@if [ ! -f "$(BACKEND_DIR)/.env" ]; then \
		cp "$(BACKEND_DIR)/.env.example" "$(BACKEND_DIR)/.env"; \
		echo "Created backend/.env from backend/.env.example"; \
	fi
	@cd $(BACKEND_DIR) && $(UV) sync --extra dev
	@cd $(FRONTEND_DIR) && (npm ci || npm install)
	@$(MAKE) migrate
	@if [ -d "$(ROOT_DIR)/.git" ]; then \
		git config core.hooksPath .githooks; \
		echo "Configured git hooksPath -> .githooks"; \
	fi

migrate:
	@mkdir -p $(ROOT_DIR)/data
	@cd $(BACKEND_DIR) && $(UV) run alembic upgrade head

backend:
	@cd $(BACKEND_DIR) && $(UV) run uvicorn app.main:app --host $(DEVEFF_HOST) --port $(DEVEFF_PORT) --reload

frontend:
	@cd $(FRONTEND_DIR) && npm run dev -- --host 127.0.0.1 --port 5173

build-frontend:
	@cd $(FRONTEND_DIR) && npm run build

package-windows: build-frontend
	$(PYTHON) scripts/package_windows_bundle.py

package-windows-delta: build-frontend
	$(PYTHON) scripts/package_windows_bundle.py --delta

serve-prebuilt:
	@if [ ! -f "$(FRONTEND_DIR)/dist/index.html" ]; then \
		echo "frontend/dist/index.html not found; run make build-frontend first." >&2; \
		exit 1; \
	fi
	@$(MAKE) migrate
	@cd $(BACKEND_DIR) && SERVE_FRONTEND_DIST=true $(UV) run uvicorn app.main:app --host $(DEVEFF_HOST) --port $(DEVEFF_PORT) --workers 1

dev:
	@echo "Starting FastAPI (http://$(DEVEFF_HOST):$(DEVEFF_PORT)) and Vite (http://127.0.0.1:5173)..."
	@bash -c ' \
		cleanup() { kill $$BPID $$FPID 2>/dev/null || true; }; \
		trap cleanup EXIT INT TERM; \
		(cd "$(BACKEND_DIR)" && $(UV) run uvicorn app.main:app --host $(DEVEFF_HOST) --port $(DEVEFF_PORT) --reload) & BPID=$$!; \
		(cd "$(FRONTEND_DIR)" && npm run dev -- --host 127.0.0.1 --port 5173) & FPID=$$!; \
		wait $$BPID $$FPID'

seed-mock:
	@cd $(BACKEND_DIR) && $(UV) run python -m app.collector.cli sync-mock

backup-db:
	@cd $(BACKEND_DIR) && $(UV) run python -m app.collector.cli backup-db

browser-login:
	@cd $(BACKEND_DIR) && $(UV) run python -m app.collector.cli browser-login

sync-shenbing:
	@cd $(BACKEND_DIR) && $(UV) run python -m app.collector.cli sync-shenbing

inspect-snapshot:
	@cd $(BACKEND_DIR) && $(UV) run python -m app.collector.cli inspect-snapshot $(if $(URL),--url "$(URL)",)

acp-check:
	@cd $(BACKEND_DIR) && $(UV) run python -m app.collector.cli acp-check

lint:
	@cd $(BACKEND_DIR) && $(UV) run ruff check app tests alembic
	@cd $(BACKEND_DIR) && $(UV) run mypy app
	@cd $(FRONTEND_DIR) && npx tsc --noEmit
	@cd $(FRONTEND_DIR) && npm run lint

test:
	@cd $(BACKEND_DIR) && $(UV) run pytest -v
	@cd $(FRONTEND_DIR) && npm run test
