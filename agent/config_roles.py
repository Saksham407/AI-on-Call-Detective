import os
import re


ROLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]{0,62}$")
DSN_ROLE_RE = re.compile(
    r"^[A-Za-z][A-Za-z0-9+.-]*://([^:/@\s]+)(?::[^@\s]*)?@"
)
ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,}$")
PLACEHOLDER_RE = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*(?::-([^}]*))?\}")

EXPLICIT_ROLE_KEYS = {
    "role",
    "db_role",
    "database_role",
    "database_username",
    "db_username",
    "dbuser_role",
    "job_role",
    "workload_role",
    "application_role",
    "app_role",
    "login_role",
    "role_name",
}
USER_KEYS = {
    "user",
    "username",
    "db_user",
    "database_user",
    "login",
    "pguser",
}
ENV_REF_KEYS = {
    "dsn_env",
    "database_url_env",
    "db_url_env",
    "connection_env",
    "role_env",
    "db_role_env",
    "database_role_env",
    "database_user_env",
    "db_user_env",
}
DSN_KEYS = {
    "dsn",
    "database_url",
    "db_url",
    "url",
    "connection_url",
    "connection_string",
    "uri",
    "pgurl",
}
STOPWORDS = {
    "true",
    "false",
    "none",
    "null",
    "unknown",
    "auto",
    "all",
    "any",
    "default",
    "on",
    "off",
    "yes",
    "no",
}
DOWNRANK_TOKENS = (
    "admin",
    "agent",
    "readonly",
    "read_only",
    "migration",
    "test",
    "bootstrap",
    "superuser",
    "monitor",
)
JOB_SERVICE_NAMES = {"pipeline", "ingestion", "worker", "job", "etl", "runner"}
PERMISSION_RE = re.compile(
    r"(?i)(insufficient\w*privilege|permission denied|access denied|"
    r"not authorized|must be owner|privilege|permission)"
)


def indicates_permission_failure(text):
    return bool(PERMISSION_RE.search(str(text or "")))


def _looks_like_role(value):
    if not isinstance(value, str):
        return False
    text = value.strip().strip("\"'")
    if not text or text.lower() in STOPWORDS:
        return False
    if PLACEHOLDER_RE.search(text) or ENV_NAME_RE.match(text):
        return False
    if not ROLE_RE.match(text):
        return False
    return any(char.isalpha() for char in text)


def _role_from_dsn(value):
    if not isinstance(value, str):
        return None
    match = DSN_ROLE_RE.match(value.strip().strip("\"'"))
    if not match:
        return None
    role = match.group(1).strip()
    if not _looks_like_role(role):
        return None
    return role


def _resolve_placeholder(text, env_values):
    if not isinstance(text, str):
        return text
    stripped = text.strip().strip("\"'")
    match = PLACEHOLDER_RE.fullmatch(stripped)
    if match:
        env_name_match = re.match(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)", stripped)
        env_name = env_name_match.group(1) if env_name_match else ""
        return env_values.get(env_name) or os.environ.get(env_name) or match.group(1)
    if ENV_NAME_RE.match(stripped):
        return env_values.get(stripped) or os.environ.get(stripped)
    return stripped


def _env_entries(value):
    entries = {}
    if isinstance(value, dict):
        for key, item in value.items():
            if item is not None:
                entries[str(key).strip()] = str(item).strip()
    elif isinstance(value, list):
        for item in value:
            if not isinstance(item, str) or "=" not in item:
                continue
            key, val = item.split("=", 1)
            entries[key.strip()] = val.strip()
    return entries


def _is_compose_path(source_path):
    name = str(source_path or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name.startswith("docker-compose")


def _is_service_config(doc):
    if _is_compose_path(doc.get("source_path")):
        return True
    data = doc.get("data")
    return isinstance(data, dict) and isinstance(data.get("services"), dict)


def _service_score(name, job_name):
    lower = str(name or "").lower()
    job = str(job_name or "ingestion").lower()
    if job and (lower == job or job in lower or lower in job):
        return 100
    if lower in JOB_SERVICE_NAMES:
        return 100
    if lower in {"agent", "test"}:
        return 20
    if lower in {"postgres", "db", "database"}:
        return 15
    return 35


def _service_priority(name, job_name):
    score = _service_score(name, job_name)
    if score >= 100:
        return 3
    if name.strip().lower() in {"postgres", "db", "database"}:
        return 0
    return 1


def collect_env_values(docs, job_name=None):
    env_values = {}
    env_sources = {}
    for doc in docs or []:
        if not _is_service_config(doc):
            continue
        data = doc.get("data")
        if not isinstance(data, dict):
            continue
        services = data.get("services")
        if not isinstance(services, dict):
            continue
        ordered = sorted(
            services.items(),
            key=lambda item: (_service_priority(str(item[0]), job_name), str(item[0])),
        )
        for _service_name, service in ordered:
            if not isinstance(service, dict):
                continue
            entries = _env_entries(service.get("environment"))
            for key, value in entries.items():
                env_values[key] = value
                bucket = env_sources.setdefault(key, [])
                evidence_id = doc.get("evidence_id")
                if evidence_id and evidence_id not in bucket:
                    bucket.append(evidence_id)
    return env_values, env_sources


def _is_user_key(lower):
    return lower in USER_KEYS or lower.endswith("_user") or lower.endswith("_username")


def _is_role_key(key, parts):
    lower = str(key or "").lower()
    if lower in EXPLICIT_ROLE_KEYS or lower.endswith("_role"):
        return True
    if _is_user_key(lower):
        section = ".".join(str(part) for part in parts).lower()
        return (
            any(
                token in section
                for token in ("database", "db", "postgres", "connection", "sql", "warehouse")
            )
            or lower.startswith(("database_", "db_"))
            or lower in {"pguser"}
        )
    return False


def _role_key_score(key, parts, source_path):
    lower = str(key or "").lower()
    section = ".".join(str(part) for part in parts).lower()
    context = f"{section} {lower}"
    is_database = (
        any(
            token in section
            for token in ("database", "db", "postgres", "connection", "sql", "warehouse")
        )
        or lower.startswith(("database_", "db_"))
        or lower in {"pguser"}
    )
    if lower in EXPLICIT_ROLE_KEYS:
        score = 135 if is_database else 110
    elif lower.endswith("_role") or lower == "role_name":
        score = 125 if is_database else 95
    elif _is_user_key(lower):
        score = 130 if is_database else 60
    else:
        score = 90
    if any(token in context for token in DOWNRANK_TOKENS):
        score -= 70
    basename = str(source_path or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
    if any(token in basename for token in ("agent", "readonly", "admin")):
        score -= 15
    return score


def _add_candidate(
    candidates,
    role,
    score,
    doc,
    key_path,
    source,
    related_evidence_ids=None,
):
    if not role:
        return
    candidates.append(
        {
            "role": role,
            "score": int(score),
            "config_path": doc.get("source_path") or "",
            "config_key": key_path,
            "evidence_id": doc.get("evidence_id"),
            "related_evidence_ids": [
                item
                for item in dict.fromkeys(related_evidence_ids or [])
                if item and item != doc.get("evidence_id")
            ],
            "source": source,
        }
    )


def _generic_candidates(doc, env_values, env_sources, job_name):
    data = doc.get("data")
    candidates = []

    def handle_scalar(key, value, parts):
        if not isinstance(value, str):
            return
        key_lower = str(key or "").lower()
        path_text = ".".join(parts + [str(key)]) if parts else str(key)
        text = value.strip().strip("\"'")
        if not text:
            return
        dsn_role = _role_from_dsn(text)
        if dsn_role:
            section = ".".join(parts).lower()
            score = 110 if (
                any(
                    token in section
                    for token in ("database", "db", "postgres", "connection")
                )
                or key_lower in DSN_KEYS
            ) else 80
            context = f"{path_text} {doc.get('source_path') or ''}".lower()
            if any(token in context for token in DOWNRANK_TOKENS):
                score -= 55
            _add_candidate(
                candidates,
                dsn_role,
                score,
                doc,
                path_text,
                "dsn",
            )
            return
        if key_lower in ENV_REF_KEYS or (
            key_lower.endswith("_env") and ("role" in key_lower or "dsn" in key_lower or "url" in key_lower)
        ):
            env_name = text
            resolved = env_values.get(env_name) or os.environ.get(env_name)
            related = env_sources.get(env_name) or []
            if "role" in key_lower:
                candidate_role = resolved.strip() if isinstance(resolved, str) else None
                if _looks_like_role(candidate_role):
                    _add_candidate(
                        candidates,
                        candidate_role,
                        128,
                        doc,
                        f"{path_text} ({env_name})",
                        "role_env",
                        related,
                    )
            elif resolved:
                dsn_role = _role_from_dsn(resolved)
                if dsn_role:
                    _add_candidate(
                        candidates,
                        dsn_role,
                        120,
                        doc,
                        f"{path_text} ({env_name})",
                        "dsn_env",
                        related,
                    )
            return
        if not _is_role_key(key, parts):
            return
        resolved_text = _resolve_placeholder(text, env_values)
        if not _looks_like_role(resolved_text):
            return
        score = _role_key_score(key, parts, doc.get("source_path"))
        source = "config_env" if resolved_text != text else "config"
        if source == "config_env":
            score -= 5
        _add_candidate(
            candidates,
            resolved_text,
            score,
            doc,
            path_text,
            source,
        )

    def walk(node, parts):
        if isinstance(node, dict):
            for key, value in node.items():
                if isinstance(value, dict):
                    walk(value, parts + [str(key)])
                elif isinstance(value, list):
                    for index, item in enumerate(value):
                        if isinstance(item, (dict, list)):
                            walk(item, parts + [str(key), str(index)])
                        elif isinstance(item, str):
                            handle_scalar(key, item, parts)
                elif isinstance(value, (str, int, float)):
                    handle_scalar(key, str(value), parts)
        elif isinstance(node, list):
            for index, item in enumerate(node):
                if isinstance(item, (dict, list)):
                    walk(item, parts + [str(index)])

    walk(data, [])
    return candidates


def _compose_candidates(doc, env_values, env_sources, job_name):
    data = doc.get("data")
    if not isinstance(data, dict):
        return []
    services = data.get("services")
    if not isinstance(services, dict):
        return []
    candidates = []
    for service_name, service in services.items():
        if not isinstance(service, dict):
            continue
        service_score = _service_score(service_name, job_name)
        for key, value in _env_entries(service.get("environment")).items():
            key_lower = key.lower()
            probe = _resolve_placeholder(value, env_values)
            dsn_role = _role_from_dsn(probe) or _role_from_dsn(value)
            if dsn_role:
                score = service_score
                if any(token in key_lower for token in ("admin", "agent", "readonly", "test")):
                    score -= 55
                _add_candidate(
                    candidates,
                    dsn_role,
                    score,
                    doc,
                    f"services.{service_name}.environment.{key}",
                    "compose_env_dsn",
                )
                continue
            if key_lower in DSN_KEYS or "://" in value:
                if dsn_role:
                    _add_candidate(
                        candidates,
                        dsn_role,
                        service_score,
                        doc,
                        f"services.{service_name}.environment.{key}",
                        "compose_env_dsn",
                    )
                continue
            if (
                key_lower in EXPLICIT_ROLE_KEYS
                or key_lower.endswith("_role")
                or _is_user_key(key_lower)
            ):
                if _looks_like_role(probe):
                    _add_candidate(
                        candidates,
                        probe.strip(),
                        service_score - 5,
                        doc,
                        f"services.{service_name}.environment.{key}",
                        "compose_env_role",
                    )
    return candidates


def extract_role_candidates(docs, job_name=None, env_values=None, env_sources=None):
    if env_values is None or env_sources is None:
        collected_values, collected_sources = collect_env_values(docs, job_name=job_name)
        env_values = env_values if env_values is not None else collected_values
        env_sources = env_sources if env_sources is not None else collected_sources
    raw = []
    for doc in docs or []:
        if _is_service_config(doc):
            raw.extend(_compose_candidates(doc, env_values, env_sources, job_name))
        else:
            raw.extend(_generic_candidates(doc, env_values, env_sources, job_name))
    best = {}
    for candidate in raw:
        existing = best.get(candidate["role"])
        if existing is None:
            best[candidate["role"]] = dict(candidate)
            continue
        if candidate["score"] > existing["score"]:
            related = list(dict.fromkeys(
                (candidate.get("related_evidence_ids") or [])
                + [existing.get("evidence_id")]
                + (existing.get("related_evidence_ids") or [])
            ))
            candidate = dict(candidate)
            candidate["related_evidence_ids"] = [
                item for item in related if item and item != candidate.get("evidence_id")
            ]
            best[candidate["role"]] = candidate
        else:
            related = existing.setdefault("related_evidence_ids", [])
            for item in [candidate.get("evidence_id")] + list(candidate.get("related_evidence_ids") or []):
                if item and item != existing.get("evidence_id") and item not in related:
                    related.append(item)
    ordered = sorted(
        best.values(),
        key=lambda item: (-item["score"], str(item.get("config_path") or ""), item["role"]),
    )
    return ordered
