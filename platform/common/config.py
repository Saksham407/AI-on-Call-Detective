import os
from pathlib import Path

import yaml


def find_config_path():
    env_path = os.environ.get("PLATFORM_CONFIG")
    candidates = []
    if env_path:
        candidates.append(Path(env_path))
    candidates.extend(
        [
            Path.cwd() / "config" / "pipeline.yaml",
            Path("/app/config/pipeline.yaml"),
            Path(__file__).resolve().parent.parent / "config" / "pipeline.yaml",
        ]
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("pipeline.yaml not found; set PLATFORM_CONFIG")


def load_config():
    path = find_config_path()
    with path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    fault_flag = os.environ.get("FAULT_INJECTION_ENABLED")
    if fault_flag is not None:
        data.setdefault("fault_injection", {})["enabled"] = fault_flag.strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )
    data["_config_path"] = str(path)
    return data


def project_root(config=None):
    if config and config.get("_config_path"):
        return Path(config["_config_path"]).resolve().parent.parent
    return Path(__file__).resolve().parent.parent


def resolve_path(config, value):
    path = Path(value)
    if path.is_absolute():
        return path
    return project_root(config) / path
