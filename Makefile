.PHONY: setup db-up db-down migrate dev dev-backend dev-frontend test test-backend test-frontend lint fmt clean

PY := backend/.venv/bin/python
PIP := backend/.venv/bin/pip

setup: ## instala dependências do backend (venv) e do frontend
	python3 -m venv backend/.venv
	$(PIP) install --upgrade pip
	$(PIP) install -e "backend[dev,providers]"
	cd frontend && npm install
	@test -f .env || cp .env.example .env
	@echo ">> Preencha o .env (AILANG_MASTER_KEY, JWT_SECRET, WhatsApp)."

db-up: ## sobe Postgres + pgvector
	docker compose up -d db

db-down:
	docker compose down

migrate: ## aplica migrations
	cd backend && ../$(PY) -m alembic upgrade head

dev: ## backend :8000 + frontend :5173
	@$(MAKE) -j2 dev-backend dev-frontend

dev-backend:
	cd backend && ../$(PY) -m uvicorn app.main:app --reload --port 8000

dev-frontend:
	cd frontend && npm run dev

test: test-backend test-frontend

test-backend:
	cd backend && ../$(PY) -m pytest

test-frontend:
	cd frontend && npm test

lint: ## ruff + mypy + tsc + eslint
	cd backend && ../$(PY) -m ruff check . && ../$(PY) -m ruff format --check . && ../$(PY) -m mypy
	cd frontend && npm run typecheck && npm run lint

fmt:
	cd backend && ../$(PY) -m ruff format . && ../$(PY) -m ruff check --fix .

clean:
	rm -rf backend/.venv backend/.pytest_cache backend/.mypy_cache backend/.ruff_cache frontend/node_modules frontend/dist
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
