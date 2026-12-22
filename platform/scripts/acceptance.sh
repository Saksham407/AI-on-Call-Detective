python scripts/init_platform_repo.py
docker compose up -d --build --wait
docker compose --profile test run --rm test
