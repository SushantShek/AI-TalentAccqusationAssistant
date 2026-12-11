# Interview Agent -- developer entry points.
# All targets are thin wrappers; see README.md and docs/DESIGN.md.

SHELL := /bin/bash
.DEFAULT_GOAL := help

BACKEND := backend
FRONTEND := frontend
# Podman Desktop by default; `make CONTAINER=docker ...` switches back to Docker.
CONTAINER ?= podman
COMPOSE ?= $(CONTAINER) compose
POLICIES := policies/cerbos
CERBOS_IMAGE := ghcr.io/cerbos/cerbos:latest
HELM_CHART := infra/helm/interview-agent
TF_DIRS := infra/terraform/modules/cell infra/terraform/modules/global infra/terraform/envs/staging infra/terraform/envs/prod

.PHONY: help setup dev-up dev-down app-up app-down api agent worker console candidate \
        demo e2e eval eval-live qa-interview seed migrate test policy-test lint fmt typecheck tf-validate helm-lint docker-build

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

# ---- setup / infra -----------------------------------------------------------

setup: ## Install backend (uv) and frontend (pnpm) dependencies
	cd $(BACKEND) && uv sync
	cd $(FRONTEND) && pnpm install

dev-up: ## Start the local infra stack (postgres, redis, minio, livekit, keycloak, cerbos)
	$(COMPOSE) up -d

dev-down: ## Stop the local infra stack
	$(COMPOSE) down

app-up: ## Start infra + application containers (compose profile `app`: migrate, api, worker, agent, console, candidate)
	$(COMPOSE) --profile app up -d --build

app-down: ## Stop everything including the `app` profile
	$(COMPOSE) --profile app down

# ---- run on the host ---------------------------------------------------------

api: ## Run the FastAPI server with reload
	cd $(BACKEND) && uv run uvicorn interview_agent.api.main:app --reload --host 0.0.0.0 --port 8000

agent: ## Run the LiveKit voice agent in dev mode (needs `uv sync --extra voice`)
	cd $(BACKEND) && uv run python -m interview_agent.agent.main dev

worker: ## Run the Celery worker
	cd $(BACKEND) && uv run celery -A interview_agent.workers.celery_app worker -l info

console: ## Run the recruiter console (Next.js, :3000)
	cd $(FRONTEND) && pnpm dev:console

candidate: ## Run the candidate app (Next.js, :3001)
	cd $(FRONTEND) && pnpm dev:candidate

demo: ## Run a scripted end-to-end interview against the mock LLM, no browser needed
	cd $(BACKEND) && uv run python -m interview_agent.core.simulate

e2e: ## Full backend flow over HTTP: API + real agent session (text mode) + grading + review + publish
	cd $(BACKEND) && uv run python scripts/e2e_text_interview.py

eval: ## Golden-set grading eval, offline replay (pipeline regression; gated)
	cd $(BACKEND) && uv run python -m interview_agent.evals.runner

eval-live: ## Golden-set grading eval against the real grading model; loads ./.env (LLM_PROVIDER=anthropic) and ANTHROPIC_API_KEY from the environment; writes evals-report.json
	cd $(BACKEND) && uv run $(if $(wildcard .env),--env-file ../.env) python -m interview_agent.evals.runner --mode live --json evals-report.json

qa-interview: ## Question-bank interview in the console (NAME="Asha Rao" RESUME=resume.pdf); writes reports/<Name>_<date>_<time>.txt
	cd $(BACKEND) && uv run $(if $(wildcard .env),--env-file ../.env) python -m interview_agent.qa_interview $(if $(NAME),--name "$(NAME)") $(if $(RESUME),--resume "$(RESUME)")

# ---- database ----------------------------------------------------------------

migrate: ## Apply database migrations
	cd $(BACKEND) && uv run alembic upgrade head

seed: ## Seed the demo requisition, topic sheet, candidate and interview
	cd $(BACKEND) && uv run python scripts/seed.py

# ---- quality -----------------------------------------------------------------

test: ## Run backend tests (with coverage) and frontend typecheck
	cd $(BACKEND) && uv run pytest --cov
	cd $(FRONTEND) && pnpm typecheck

policy-test: ## Compile Cerbos policies and run the policy tests (local `cerbos` binary if present, else a container)
	@if command -v cerbos >/dev/null 2>&1; then \
		cerbos compile --tests=$(POLICIES)/tests $(POLICIES)/policies; \
	else \
		$(CONTAINER) run --rm \
			-v "$(CURDIR)/$(POLICIES)/policies":/policies:ro \
			-v "$(CURDIR)/$(POLICIES)/tests":/tests:ro \
			$(CERBOS_IMAGE) compile --tests=/tests /policies; \
	fi

lint: ## Lint backend (ruff) and frontend (eslint)
	cd $(BACKEND) && uv run ruff check . && uv run ruff format --check .
	cd $(FRONTEND) && pnpm lint

fmt: ## Auto-format backend (ruff) and terraform
	cd $(BACKEND) && uv run ruff format . && uv run ruff check --fix .
	@command -v terraform >/dev/null 2>&1 && terraform -chdir=infra/terraform fmt -recursive || true

typecheck: ## Type-check backend (mypy) and frontend (tsc)
	cd $(BACKEND) && uv run mypy interview_agent
	cd $(FRONTEND) && pnpm typecheck

tf-validate: ## terraform fmt -check and validate every module and environment (no apply)
	terraform -chdir=infra/terraform fmt -check -recursive -diff
	@for d in $(TF_DIRS); do \
		echo "== $$d"; \
		terraform -chdir=$$d init -backend=false -input=false >/dev/null && terraform -chdir=$$d validate || exit 1; \
	done

helm-lint: ## helm lint the chart with default and prod example values
	helm lint $(HELM_CHART)
	helm lint $(HELM_CHART) -f $(HELM_CHART)/values-prod.example.yaml

docker-build: ## Build the backend, agent (voice extra), console and candidate images locally
	$(CONTAINER) build -t interview-agent/backend:dev $(BACKEND)
	$(CONTAINER) build -t interview-agent/agent:dev --build-arg UV_EXTRAS=voice $(BACKEND)
	$(CONTAINER) build -t interview-agent/console:dev -f $(FRONTEND)/console/Dockerfile $(FRONTEND)
	$(CONTAINER) build -t interview-agent/candidate:dev -f $(FRONTEND)/candidate/Dockerfile $(FRONTEND)
