import os
from urllib.parse import urlparse

from common.config import load_config, resolve_path


def get_config():
    return load_config()


def database_dsn(config):
    env_name = config.get("database", {}).get("dsn_env", "DATABASE_URL")
    dsn = os.environ.get(env_name)
    if not dsn:
        raise RuntimeError(f"{env_name} is not set")
    return dsn


def admin_database_dsn(config):
    admin = os.environ.get("ADMIN_DATABASE_URL")
    if admin:
        return admin
    return database_dsn(config)


def carrier_api_base_url(config):
    api_cfg = config.get("carrier_api", {})
    if api_cfg.get("base_url_env", "CARRIER_API_BASE_URL") in os.environ:
        return os.environ[api_cfg.get("base_url_env", "CARRIER_API_BASE_URL")].rstrip("/")
    return str(api_cfg.get("default_base_url", "http://carrier-api:8000")).rstrip("/")


def carrier_api_token(config):
    env_name = config.get("carrier_api", {}).get("token_env", "CARRIER_API_TOKEN")
    token = os.environ.get(env_name)
    if not token:
        raise RuntimeError(f"{env_name} is not set")
    return token


def secret_values(config):
    values = []
    for env_name in (
        "CARRIER_API_TOKEN",
        "WEBHOOK_SIGNING_SECRET",
        "POSTGRES_PASSWORD",
        "INGESTION_DB_PASSWORD",
    ):
        value = os.environ.get(env_name)
        if value:
            values.append(value)
    for env_name in ("DATABASE_URL", "ADMIN_DATABASE_URL"):
        dsn = os.environ.get(env_name)
        if not dsn:
            continue
        parsed = urlparse(dsn)
        if parsed.password:
            values.append(parsed.password)
        values.append(dsn)
    return [value for value in dict.fromkeys(values) if value]


def sql_dir(config):
    return resolve_path(config, config.get("paths", {}).get("sql_dir", "warehouse/sql"))


def artifacts_dir(config):
    path = resolve_path(config, config.get("paths", {}).get("artifacts_dir", "artifacts"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def signals_file(config):
    return resolve_path(config, config.get("paths", {}).get("signals_file", "artifacts/signals.jsonl"))


def status_file(config):
    return resolve_path(config, config.get("paths", {}).get("status_file", "artifacts/pipeline_status.json"))


def raw_logs_dir(config):
    path = resolve_path(config, config.get("paths", {}).get("raw_logs_dir", "artifacts/raw"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def masking_fixtures_file(config):
    return resolve_path(
        config,
        config.get("paths", {}).get("masking_fixtures_file", "config/masking_fixtures.yaml"),
    )
