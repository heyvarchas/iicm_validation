COMPOSE := docker compose

.PHONY: help env up down restart logs ps rebuild build backend-shell frontend-shell worker-shell test-backend

help: ## Display available Makefile commands
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-18s\033[0m %s\n", $$1, $$2}'

env: ## Create .env from .env.example if not present
	@if [ ! -f .env ]; then cp .env.example .env && echo "Created .env from .env.example"; else echo ".env already exists"; fi

up: env ## Build (if needed) and start all services in detached mode
	$(COMPOSE) up -d --build

down: ## Stop and remove containers and network (preserves named volumes)
	$(COMPOSE) down

restart: ## Restart all running services
	$(COMPOSE) restart

logs: ## Stream logs from all services
	$(COMPOSE) logs -f --tail=100

ps: ## Show container and healthcheck status
	$(COMPOSE) ps

build: ## Build all Docker images
	$(COMPOSE) build

rebuild: env ## Force-rebuild all images without cache and restart the stack
	$(COMPOSE) build --no-cache
	$(COMPOSE) up -d --force-recreate

backend-shell: ## Open an interactive shell inside the backend container
	$(COMPOSE) exec backend /bin/sh

frontend-shell: ## Open an interactive shell inside the frontend container
	$(COMPOSE) exec frontend /bin/sh

worker-shell: ## Open an interactive shell inside the RQ worker container
	$(COMPOSE) exec worker /bin/sh

test-backend: ## Run backend pytest suite inside the backend container
	$(COMPOSE) exec backend pytest -v
