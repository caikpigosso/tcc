.PHONY: setup setup-embeddings setup-whatsapp-qr coverage test-pg db-up db-down migrate dev dev-backend dev-frontend test test-backend test-frontend lint fmt clean

# Interpretador usado para criar o venv. O python3 do sistema (macOS) ainda é
# 3.9; o projeto exige >= 3.10. Sobrescreva com: make setup PYTHON=python3.12
PYTHON ?= $(shell for v in python3.13 python3.12 python3.11 python3.10; do \
	command -v $$v >/dev/null 2>&1 && echo $$v && break; done)

#: Banco usado por `make test-pg` (o operador <=> do pgvector não existe em SQLite).
PG_TEST_DSN ?= postgresql+asyncpg://ailang:ailang@localhost:5432/ailang_test

PY := backend/.venv/bin/python
PIP := backend/.venv/bin/pip

setup: ## instala dependências do backend (venv) e do frontend
	@test -n "$(PYTHON)" || { echo "Nenhum Python >= 3.10 encontrado no PATH."; exit 1; }
	$(PYTHON) -m venv backend/.venv
	$(PIP) install --upgrade pip
	$(PIP) install -e "backend[dev]"
	cd frontend && npm install
	@test -f .env || cp .env.example .env
	@echo ">> Preencha o .env (AILANG_MASTER_KEY, JWT_SECRET, WhatsApp)."
	@echo ">> RAG local: rode 'make setup-embeddings' para instalar o modelo de"
	@echo "   embeddings (ADR-005). Sem ele, EMBEDDING_PROVIDER=local responde"
	@echo "   sem contexto e o dashboard mostra os materiais como 'erro'."

setup-whatsapp-qr: ## instala o extra do canal por QR Code (ADR-006)
	@command -v brew >/dev/null 2>&1 && brew list libmagic >/dev/null 2>&1 || \
		echo ">> Falta libmagic no sistema: 'brew install libmagic' (macOS) ou 'apt install libmagic1'."
	@{ command -v ffmpeg >/dev/null 2>&1 && command -v ffprobe >/dev/null 2>&1; } || \
		echo ">> Audio por QR exige ffmpeg e ffprobe no PATH: 'brew install ffmpeg' (macOS) ou 'apt install ffmpeg'."
	$(PIP) install -e "backend[whatsapp-qr]"
	@echo ">> Ative com WHATSAPP_MODO=qr no .env. Use um chip separado: o canal"
	@echo "   nao e oficial e o numero pode ser bloqueado (ver docs/adr/ADR-006)."

setup-embeddings: ## instala o extra de embeddings locais (torch, ~2 GB)
	$(PIP) install -e "backend[local-embeddings]"
	@echo ">> Primeiro uso baixa ~640 MB do modelo do Hugging Face."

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

coverage: ## cobertura do backend; falha abaixo do mínimo da Fase 6 (80%)
	cd backend && ../$(PY) -m pytest --cov=app --cov-report=term-missing --cov-fail-under=80

test-pg: ## testes que exigem Postgres real com pgvector (sobe o banco antes)
	@docker exec ailang-db psql -U ailang -d ailang -c \
		"SELECT 1 FROM pg_database WHERE datname='ailang_test'" -tA | grep -q 1 || \
		docker exec ailang-db psql -U ailang -d ailang -c "CREATE DATABASE ailang_test"
	cd backend && AILANG_TEST_PG_DSN=$(PG_TEST_DSN) ../$(PY) -m pytest -m "" -k postgres -v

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
