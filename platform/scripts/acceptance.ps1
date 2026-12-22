python scripts/init_platform_repo.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
docker compose up -d --build --wait
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
docker compose --profile test run --rm test
exit $LASTEXITCODE
