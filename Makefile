.PHONY: setup build lint test init start stop status backup-db

setup:
	cd backend && uv sync --extra dev
	cd frontend && npm ci

build:
	cd frontend && npm run build

init start stop status backup-db:
	./scripts/deveff.sh $@

lint:
	cd backend && uv run ruff check app tests alembic
	cd backend && uv run mypy app
	cd frontend && npm run lint
	cd frontend && npm exec tsc -- --noEmit

test:
	cd backend && uv run pytest
	cd frontend && npm test
