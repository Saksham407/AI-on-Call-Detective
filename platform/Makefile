.PHONY: up test agent down logs status repo

up:
	docker compose up -d --build --wait

test:
	docker compose --profile test run --rm test

agent:
	docker compose --profile agent run --rm agent

down:
	docker compose down

logs:
	docker compose logs -f pipeline

status:
	docker compose ps

repo:
	python scripts/init_platform_repo.py
