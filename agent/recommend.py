import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from agent.accuracy import normalize_number
from agent.schemas import (
    ClaimCitation,
    FailureDomain,
    MissingEvidence,
    ModelRecommendationOutput,
    ModelRecommendationProposal,
    NextCheck,
    RecommendationOption,
    RemediationType,
    TempCopyCheck,
    Verdict,
)
from agent.verifier import evidence_quote_supported, evidence_search_text
from safety.injection import detect_instruction_like
from safety.masking import redact_text
from safety.paths import has_traversal, is_forbidden_relative_path, read_text_readonly

NOT_APPLIED = "NOT APPLIED"
FIX_TYPES = {
    RemediationType.code,
    RemediationType.config,
    RemediationType.infrastructure,
    RemediationType.permission,
    RemediationType.data_correction,
}
DEFAULT_PRIVILEGE_ORDER = ("SELECT", "INSERT", "UPDATE")
UNSAFE_DIFF = (
    "NOT APPLIED\n# UNSAFE: instruction-like evidence influenced this proposal; "
    "diff withheld pending human review.\n"
)


def _normalize(value):
    return re.sub(r"\s+", " ", str(value or "").strip().strip("\"'`")).lower()


def _mechanism_text(diagnosis):
    root = diagnosis.root_cause
    parts = [
        root.summary,
        root.component,
        root.mechanism,
        root.trigger,
        getattr(diagnosis, "decision_summary", ""),
    ]
    for asset in getattr(diagnosis, "affected_assets", []) or []:
        parts.extend([asset.asset, asset.impact])
    return " ".join(str(item or "") for item in parts).lower()


def _normalize_relative_path(value):
    text = str(value or "").strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text.lstrip("/")


def _evidence_paths(value):
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, list):
        return [str(item) for item in value if str(item or "").strip()]
    return []


def cited_source_files(diagnosis, evidence_store=None):
    paths = []
    items = list(diagnosis.evidence or [])
    if not items and isinstance(evidence_store, dict):
        items = list(evidence_store.values())
    for evidence in items:
        if not isinstance(evidence, dict):
            continue
        source = str(evidence.get("source") or "").strip().lower()
        content = _unwrap_content(evidence)
        arguments = evidence.get("arguments") if isinstance(evidence.get("arguments"), dict) else {}
        candidates = []
        if source == "git_diff":
            candidates.extend(_evidence_paths(content.get("paths")))
            candidates.extend(_evidence_paths(content.get("path")))
            candidates.extend(_evidence_paths(content.get("files")))
            candidates.extend(_evidence_paths(arguments.get("path")))
        elif source == "config":
            path = content.get("path") or arguments.get("name") or arguments.get("path")
            if path and not (content.get("files") and not content.get("data")):
                candidates.append(path)
        elif source == "git_history":
            for key in ("paths", "files", "changed_files", "path"):
                candidates.extend(_evidence_paths(content.get(key)))
        elif source == "lineage":
            for section in ("datasets", "sources"):
                for entry in content.get(section) or []:
                    if not isinstance(entry, dict):
                        continue
                    for key in ("transform_file", "loaded_by", "schema_file", "path", "file"):
                        candidates.extend(_evidence_paths(entry.get(key)))
                    written_by = entry.get("written_by")
                    candidates.extend(_evidence_paths(written_by))
        for candidate in candidates:
            normalized = _normalize_relative_path(candidate)
            if (
                not normalized
                or has_traversal(normalized)
                or is_forbidden_relative_path(normalized)
            ):
                continue
            if normalized not in paths:
                paths.append(normalized)
    return paths


CODE_SOURCE_SUFFIXES = (
    ".py",
    ".sql",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".java",
    ".go",
    ".rb",
    ".rs",
    ".cs",
    ".php",
    ".sh",
    ".scala",
    ".kt",
    ".c",
    ".h",
    ".cpp",
    ".hpp",
    ".swift",
)


def cited_code_files(diagnosis, evidence_store=None):
    return [
        path
        for path in cited_source_files(diagnosis, evidence_store)
        if path.lower().endswith(CODE_SOURCE_SUFFIXES)
    ]


def _path_in_cited_files(target_file, cited_files):
    target = _normalize_relative_path(target_file)
    if not target:
        return False
    for cited in cited_files:
        if (
            target == cited
            or target.endswith("/" + cited)
            or cited.endswith("/" + target)
        ):
            return True
    return False


def source_file_excerpts(diagnosis, evidence_store=None, roots=None, max_chars=3000):
    excerpts = {}
    for relative in cited_source_files(diagnosis, evidence_store):
        for root in roots or []:
            try:
                base = Path(root).resolve()
                candidate = (base / relative).resolve()
                candidate.relative_to(base)
            except Exception:
                continue
            if not candidate.is_file():
                continue
            try:
                text = candidate.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            payload = redact_text(text)
            if len(payload) > max_chars:
                payload = payload[:max_chars] + "...[truncated]"
            excerpts[relative] = payload
            break
    return excerpts


def _config_option_addresses_mechanism(diagnosis, candidate):
    text = _mechanism_text(diagnosis)
    leaf = candidate.setting_path.split(".")[-1]
    basename = candidate.config_path.replace("\\", "/").rsplit("/", 1)[-1]
    needles = [
        candidate.config_path,
        basename,
        candidate.setting_path,
        leaf,
    ]
    for value in (candidate.current_value, candidate.previous_value):
        token = str(value or "").strip()
        if len(token) >= 3 and any(char.isalpha() for char in token):
            needles.append(token)
    if any(len(str(item)) >= 2 and str(item).lower() in text for item in needles):
        return True
    if diagnosis.failure_domain in (
        FailureDomain.infrastructure_config_change,
        FailureDomain.gcp_service_config,
    ):
        return any(
            term in text
            for term in (
                "config",
                "setting",
                "threshold",
                "parameter",
                "configuration change",
                "changed value",
            )
        )
    return False


def _permission_mechanism_addresses(diagnosis, record=None):
    if diagnosis.failure_domain != FailureDomain.auth_permissions_connectivity:
        return False
    root_text = (
        f"{diagnosis.root_cause.component} {diagnosis.root_cause.summary} "
        f"{diagnosis.root_cause.mechanism}"
    ).lower()
    strong_terms = (
        "permission",
        "privilege",
        "insufficientprivilege",
        "grant",
        "revoked",
        "access denied",
        "role",
    )
    if not any(term in root_text for term in strong_terms):
        return False
    if record is not None:
        table = str(record.get("table") or "").lower()
        role = str(record.get("role") or "").lower()
        if (table and table in root_text) or (role and role in root_text):
            return True
        return False
    return True


def _permission_record_score(record, diagnosis):
    root_text = (
        f"{diagnosis.root_cause.component} {diagnosis.root_cause.summary} "
        f"{diagnosis.root_cause.mechanism}"
    ).lower()
    table = str(record.get("table") or "").lower()
    role = str(record.get("role") or "").lower()
    missing = [str(item).upper() for item in record.get("missing") or []]
    score = 0
    if table and table in root_text:
        score += 4
    if role and role in root_text:
        score += 2
    privilege_words = {
        "INSERT": ("insert", "load", "write"),
        "UPDATE": ("update", "modify"),
        "SELECT": ("select", "read"),
        "DELETE": ("delete", "remove"),
    }
    for privilege in missing:
        if privilege.lower() in root_text:
            score += 3
        for word in privilege_words.get(privilege, ()):
            if word in root_text:
                score += 2
    return score


def _verify_first_check(diagnosis, evidence_store=None):
    for gap in diagnosis.missing_evidence or []:
        text = str(gap.how_to_get or gap.description or "").strip()
        if text:
            return text[:260]
    root = diagnosis.root_cause
    mechanism = str(root.mechanism or root.summary or "").strip()
    component = str(root.component or "").strip()
    quote = str(root.evidence_quote or "").strip()
    check = f"Confirm before applying that {mechanism} is present in {component or 'the affected component'}"
    if quote:
        check += f" (cited evidence: {quote[:120]})"
    return check[:300]


def apply_probable_label(option, diagnosis, evidence_store=None):
    if (
        diagnosis.verdict != Verdict.probable
        or option.type not in FIX_TYPES
        or not option.safe
        or option.diff_withheld
    ):
        return option
    check = option.verify_check or _verify_first_check(diagnosis, evidence_store)
    validation_steps = list(option.validation_steps or [])
    if validation_steps:
        if not validation_steps[0].lower().startswith("verify first"):
            validation_steps[0] = f"Verify first ({check}): {validation_steps[0]}"
    else:
        validation_steps = [f"Verify first: {check}"]
    title = option.title
    if not title.lower().startswith("verify first"):
        title = f"Verify first: {title}"
    update = {
        "label": "verify first",
        "verify_check": check,
        "title": title,
        "validation_steps": validation_steps,
    }
    return option.model_copy(update=update)


def _unique(items):
    result = []
    for item in items:
        if item in (None, ""):
            continue
        text = str(item)
        if text not in result:
            result.append(text)
    return result


def _values_equal(left, right):
    if left is None or right is None:
        return False
    left_text = str(left).strip().strip("\"'")
    right_text = str(right).strip().strip("\"'")
    if left_text == right_text:
        return True
    try:
        return normalize_number(left_text) == normalize_number(right_text)
    except Exception:
        return False


def _unwrap_content(evidence):
    if not isinstance(evidence, dict):
        return {}
    content = evidence.get("masked_content")
    if content is None:
        content = evidence.get("content")
    if isinstance(content, dict):
        if content.get("trust") == "untrusted" and "data" in content:
            content = content["data"]
        elif content.get("untrusted") is True and "data" in content:
            content = content["data"]
    return content if isinstance(content, dict) else {}


def _iter_scalars(value, depth=0):
    if depth > 6:
        return
    if isinstance(value, dict):
        for item in value.values():
            yield from _iter_scalars(item, depth + 1)
    elif isinstance(value, (list, tuple)):
        for item in value[:40]:
            yield from _iter_scalars(item, depth + 1)
    elif isinstance(value, bool) or value is None:
        return
    elif isinstance(value, (int, float, str)):
        text = str(value).strip()
        if text and len(text) <= 300:
            yield text


def _pick_quote(evidence_ids, evidence_store, preferred=()):
    valid = [eid for eid in _unique(evidence_ids) if eid in evidence_store]
    for candidate in preferred:
        if candidate is None:
            continue
        text = str(candidate).strip()
        if not text:
            continue
        if evidence_quote_supported(text, valid, evidence_store):
            return text[:200]
    for eid in valid:
        evidence = evidence_store.get(eid)
        content = _unwrap_content(evidence)
        for scalar in _iter_scalars(content):
            if len(scalar) >= 2 and evidence_quote_supported(scalar, [eid], evidence_store):
                return scalar[:200]
        search = evidence_search_text(evidence)
        for token in re.findall(r"[a-z0-9_]{3,}", str(search or "").lower()):
            return token[:200]
    return ""


def _citation(field_name, claim, evidence_ids, preferred, evidence_store):
    valid = [eid for eid in _unique(evidence_ids) if eid in evidence_store]
    if not valid:
        return None
    quote = _pick_quote(valid, evidence_store, preferred)
    if not quote:
        return None
    return ClaimCitation(
        field=field_name,
        claim=str(claim),
        evidence_ids=valid,
        evidence_quote=quote,
    )


def _add_citation(citations, field_name, claim, evidence_ids, preferred, evidence_store):
    citation = _citation(field_name, claim, evidence_ids, preferred, evidence_store)
    if citation is not None:
        citations.append(citation)
    return citation is not None


def _evidence_by_source(diagnosis, evidence_store, source):
    items = []
    for evidence in diagnosis.evidence:
        if not isinstance(evidence, dict):
            continue
        if str(evidence.get("source") or "") == source:
            evidence_id = evidence.get("id")
            record = evidence_store.get(evidence_id) or evidence
            items.append((evidence_id, record))
    return items


def _diagnosis_evidence_map(diagnosis):
    result = {}
    for evidence in diagnosis.evidence:
        if isinstance(evidence, dict) and evidence.get("id"):
            result[evidence["id"]] = evidence
    return result


def _risky_evidence_ids(diagnosis, evidence_store, flagged_evidence_ids=None):
    risky = set(str(item) for item in (flagged_evidence_ids or []) if item)
    for evidence in diagnosis.evidence:
        if not isinstance(evidence, dict):
            continue
        evidence_id = evidence.get("id")
        if not evidence_id:
            continue
        flags = list(evidence.get("injection_flags") or [])
        if not flags:
            flags = detect_instruction_like(_unwrap_content(evidence))
        if flags:
            risky.add(evidence_id)
    return risky


def _failed_check_records(diagnosis, evidence_store, rule_trace=None):
    records = []
    seen = set()
    for evidence_id, evidence in _diagnosis_evidence_map(diagnosis).items():
        content = _unwrap_content(evidence)
        items = content.get("records")
        if not isinstance(items, list):
            continue
        for record in items:
            if not isinstance(record, dict):
                continue
            passed = record.get("passed")
            failed = passed is False or str(passed).strip().lower() in {
                "false",
                "failed",
                "fail",
                "0",
            }
            name = (
                record.get("metric_name")
                or record.get("check_name")
                or record.get("check")
                or record.get("name")
            )
            if not failed and not (name and record.get("threshold") is not None and passed is not True):
                continue
            if not name and record.get("threshold") is None:
                continue
            key = (
                str(name),
                str(record.get("metric_value")),
                str(record.get("threshold")),
                evidence_id,
            )
            if key in seen:
                continue
            seen.add(key)
            records.append({"record": record, "evidence_id": evidence_id})
    if not records and isinstance(rule_trace, dict):
        failed_id = rule_trace.get("failed_evidence_id")
        if failed_id in evidence_store:
            for record in rule_trace.get("failed_records") or []:
                if isinstance(record, dict):
                    records.append({"record": record, "evidence_id": failed_id})
    return records


def _run_history_evidence_ids(diagnosis):
    return [
        evidence.get("id")
        for evidence in diagnosis.evidence
        if isinstance(evidence, dict)
        and str(evidence.get("source") or "") == "run_history"
        and evidence.get("id")
    ]


def _missing_run_references(diagnosis):
    metadata = getattr(diagnosis, "metadata", None)
    refs = getattr(metadata, "missing_run_references", None)
    if not refs and isinstance(metadata, dict):
        refs = metadata.get("missing_run_references")
    return [item for item in (refs or []) if isinstance(item, dict)]


def _lineage_payloads(diagnosis):
    payloads = []
    for evidence in diagnosis.evidence:
        if not isinstance(evidence, dict):
            continue
        if str(evidence.get("source") or "") != "lineage":
            continue
        content = _unwrap_content(evidence)
        if isinstance(content, dict):
            inner = content.get("data") if isinstance(content.get("data"), dict) else None
            if inner and ("datasets" in inner or "sources" in inner or "pipeline" in inner):
                content = inner
            payloads.append(content)
    return payloads


def _mapping_values_for_setting(mapping, changed_files, changed_settings):
    if not isinstance(mapping, dict) or not changed_settings:
        return None
    normalized = [
        (str(key).strip().replace("\\", "/").lower(), values)
        for key, values in mapping.items()
    ]
    files = [
        str(item).strip().replace("\\", "/").lower()
        for item in (changed_files or [])
        if str(item or "").strip()
    ]
    settings = [
        str(item).strip().lower()
        for item in (changed_settings or [])
        if str(item or "").strip()
    ]
    if not settings:
        return None
    candidates = []
    for file in files:
        for setting in settings:
            candidates.extend(
                [
                    f"{file}:{setting}",
                    f"{file}#{setting}",
                    f"{file}::{setting}",
                ]
            )
    candidates.extend(settings)
    for candidate in candidates:
        for key, values in normalized:
            matched = key == candidate
            if not matched and key.endswith("*"):
                matched = candidate.startswith(key[:-1])
            if not matched and key.endswith("."):
                matched = candidate.startswith(key)
            if not matched:
                continue
            if isinstance(values, str):
                values = [values]
            return [str(value) for value in values or []]
    return None


def _lineage_components(
    lineage_walk,
    seed,
    diagnosis,
    changed_files=None,
    profile=None,
    changed_settings=None,
):
    nodes = []
    edges = []
    for payload in _lineage_payloads(diagnosis):
        for section in ("datasets", "sources"):
            for item in payload.get(section) or []:
                if not isinstance(item, dict):
                    continue
                name = item.get("name")
                if not name:
                    continue
                name = str(name)
                if name not in nodes:
                    nodes.append(name)
                upstream = item.get("upstream") or []
                if isinstance(upstream, str):
                    upstream = [upstream]
                for up in upstream:
                    if up and (name, str(up)) not in edges:
                        edges.append((name, str(up)))
    if isinstance(lineage_walk, dict):
        for node in lineage_walk.get("nodes") or []:
            if not isinstance(node, dict) or not node.get("name"):
                continue
            name = str(node["name"])
            if name not in nodes:
                nodes.append(name)
            for upstream in node.get("upstream") or []:
                if upstream and (name, str(upstream)) not in edges:
                    edges.append((name, str(upstream)))
        for edge in lineage_walk.get("edges") or []:
            if isinstance(edge, dict) and edge.get("from") and edge.get("to"):
                pair = (str(edge["from"]), str(edge["to"]))
                if pair not in edges:
                    edges.append(pair)
    if not nodes:
        return []
    dependents = {}
    for child, upstream in edges:
        dependents.setdefault(upstream, set()).add(child)
        if upstream not in nodes:
            nodes.append(upstream)
        if child not in nodes:
            nodes.append(child)
    lookup = {name.lower(): name for name in nodes}
    seeds = []
    changed_files = [str(item) for item in (changed_files or []) if str(item or "").strip()]
    terms = [seed] + changed_files
    for term in terms:
        text = str(term or "").strip().replace("\\", "/")
        if not text:
            continue
        lowered = text.lower()
        basename = lowered.rsplit("/", 1)[-1]
        if lowered in lookup:
            seeds.append(lookup[lowered])
        elif basename in lookup:
            seeds.append(lookup[basename])
        else:
            for name in nodes:
                nl = name.lower()
                if len(nl) >= 4 and (nl in lowered or lowered in nl):
                    seeds.append(name)
    for payload in _lineage_payloads(diagnosis):
        for item in payload.get("datasets") or []:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            files = []
            for key in ("transform_file", "loaded_by", "schema_file"):
                value = item.get(key)
                if value:
                    files.append(str(value).replace("\\", "/").lower())
            written_by = item.get("written_by")
            if isinstance(written_by, str):
                files.append(written_by.replace("\\", "/").lower())
            elif isinstance(written_by, list):
                files.extend(str(v).replace("\\", "/").lower() for v in written_by if v)
            for changed in changed_files:
                changed_norm = changed.replace("\\", "/").lower()
                if any(
                    f == changed_norm
                    or f.endswith("/" + changed_norm)
                    or changed_norm.endswith("/" + f)
                    for f in files
                ):
                    seeds.append(str(item["name"]))
    mapping = None
    if profile is not None:
        mapping = profile.get("remediation.changed_item_lineage_nodes")
    setting_values = _mapping_values_for_setting(
        mapping, changed_files, changed_settings
    )
    if setting_values is not None:
        mapped = []
        for value in setting_values:
            name = lookup.get(str(value).lower(), str(value))
            if name not in mapped:
                mapped.append(name)
        if mapped:
            downstream = []
            seen = set(mapped)
            frontier = list(mapped)
            while frontier:
                current = frontier.pop(0)
                for dependent in sorted(dependents.get(current, set())):
                    if dependent in seen:
                        continue
                    seen.add(dependent)
                    downstream.append(dependent)
                    frontier.append(dependent)
            if downstream:
                return downstream[:12]
            return mapped[:12]
    if isinstance(mapping, dict):
        for term in terms:
            text = str(term or "").strip().replace("\\", "/")
            if not text:
                continue
            basename = text.lower().rsplit("/", 1)[-1]
            for key, values in mapping.items():
                key_text = str(key).replace("\\", "/").lower()
                if key_text not in {text.lower(), basename}:
                    continue
                if isinstance(values, str):
                    values = [values]
                for value in values or []:
                    if str(value).lower() in lookup:
                        seeds.append(lookup[str(value).lower()])
    seeds = _unique(seeds)
    if not seeds:
        return []
    components = []
    seen = set(seeds)
    frontier = list(seeds)
    while frontier:
        current = frontier.pop(0)
        for dependent in sorted(dependents.get(current, set())):
            if dependent in seen:
                continue
            seen.add(dependent)
            components.append(dependent)
            frontier.append(dependent)
    return components[:12]


def _lineage_citation_ids(diagnosis, components):
    ids = [
        evidence.get("id")
        for evidence in diagnosis.evidence
        if isinstance(evidence, dict)
        and str(evidence.get("source") or "") == "lineage"
        and evidence.get("id")
    ]
    if ids:
        return ids
    ids = []
    for asset in diagnosis.affected_assets:
        ids.extend(asset.evidence_ids)
    if not ids:
        ids.extend(diagnosis.root_cause.evidence_ids)
    return _unique(ids)


@dataclass
class SettingChange:
    config_path: str
    setting_path: str
    current_value: str
    previous_value: str
    evidence_ids: list[str] = field(default_factory=list)
    commit: str = ""
    source: str = ""


def _config_evidence_by_path(diagnosis):
    mapping = {}
    for evidence_id, evidence in _diagnosis_evidence_map(diagnosis).items():
        if str(evidence.get("source") or "") != "config":
            continue
        content = _unwrap_content(evidence)
        path = content.get("path")
        if not path:
            args = evidence.get("arguments") or {}
            path = args.get("name") or args.get("path")
        if path:
            mapping[str(path).replace("\\", "/")] = (evidence_id, content)
    return mapping


def _find_config_evidence(path, config_map):
    normalized = str(path or "").replace("\\", "/").lstrip("./")
    if normalized in config_map:
        return config_map[normalized]
    for key, value in config_map.items():
        if key.endswith("/" + normalized) or normalized.endswith("/" + key):
            return value
    return None


def _flatten_scalars(node, prefix=""):
    values = []
    if isinstance(node, dict):
        for key, value in node.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(value, (dict, list)):
                values.extend(_flatten_scalars(value, path))
            elif not isinstance(value, bool) and value is not None:
                values.append((path, value))
    elif isinstance(node, list):
        for index, value in enumerate(node[:30]):
            path = f"{prefix}[{index}]"
            if isinstance(value, (dict, list)):
                values.extend(_flatten_scalars(value, path))
            elif not isinstance(value, bool) and value is not None:
                values.append((path, value))
    return values


def _parse_diff_value_pairs(diff_text):
    removed = {}
    pairs = []
    for line in str(diff_text or "").splitlines():
        if not line or line.startswith(("+++", "---", "diff ", "index ", "@@")):
            continue
        marker = line[0]
        if marker not in "+-":
            continue
        body = line[1:]
        match = re.match(
            r"^(\s*)([\"']?)([A-Za-z_][A-Za-z0-9_.-]*)\2\s*:\s*(.+?)\s*$",
            body,
        )
        if not match:
            continue
        indent, _quote, key, value = match.groups()
        cleaned = value.split("#", 1)[0].strip().strip("\"'")
        bucket = removed if marker == "-" else None
        if marker == "-":
            removed[(len(indent.expandtabs(2)), key)] = cleaned
        else:
            previous = removed.get((len(indent.expandtabs(2)), key))
            if previous is not None and not _values_equal(previous, cleaned):
                pairs.append((key, previous, cleaned))
    return pairs


def _setting_change_candidates(diagnosis, evidence_store, setting_history=None):
    candidates = []
    config_map = _config_evidence_by_path(diagnosis)
    git_entries = _evidence_by_source(diagnosis, evidence_store, "git_diff")
    git_by_path = {}
    for evidence_id, evidence in git_entries:
        content = _unwrap_content(evidence)
        for path in content.get("paths") or []:
            git_by_path.setdefault(str(path).replace("\\", "/"), []).append(
                (evidence_id, content)
            )
    for item in setting_history or []:
        if not isinstance(item, dict) or item.get("status") != "found":
            continue
        config_path = str(item.get("config_path") or "").replace("\\", "/")
        setting_path = str(item.get("setting") or "")
        current = item.get("current_value")
        previous = item.get("previous_value")
        if not config_path or not setting_path or previous is None or current is None:
            continue
        if _values_equal(current, previous):
            continue
        ids = [
            eid
            for eid in (item.get("evidence_ids") or [])
            if eid in evidence_store
        ]
        config_entry = _find_config_evidence(config_path, config_map)
        if config_entry and config_entry[0] not in ids:
            ids.insert(0, config_entry[0])
        for git_id, _ in git_by_path.get(config_path, []):
            if git_id not in ids:
                ids.append(git_id)
        if ids:
            candidates.append(
                SettingChange(
                    config_path=config_path,
                    setting_path=setting_path,
                    current_value=str(current),
                    previous_value=str(previous),
                    evidence_ids=ids,
                    commit=str(item.get("introduced_by") or ""),
                    source="setting_history",
                )
            )
    for git_id, evidence in git_entries:
        content = _unwrap_content(evidence)
        paths = [str(p).replace("\\", "/") for p in (content.get("paths") or []) if p]
        diff_text = str(content.get("diff") or content.get("patch") or "")
        pairs = _parse_diff_value_pairs(diff_text)
        if not pairs:
            continue
        for path in paths:
            config_entry = _find_config_evidence(path, config_map)
            config_content = config_entry[1] if config_entry else {}
            scalars = _flatten_scalars(config_content.get("data")) if isinstance(config_content, dict) else []
            for key, previous, current in pairs:
                setting_path = key
                for scalar_path, value in scalars:
                    if scalar_path.split(".")[-1] == key and _values_equal(value, current):
                        setting_path = scalar_path
                        break
                ids = [git_id]
                if config_entry and config_entry[0] not in ids:
                    ids.append(config_entry[0])
                if any(
                    item.config_path == path
                    and item.setting_path == setting_path
                    and _values_equal(item.current_value, current)
                    for item in candidates
                ):
                    continue
                candidates.append(
                    SettingChange(
                        config_path=path,
                        setting_path=setting_path,
                        current_value=current,
                        previous_value=previous,
                        evidence_ids=ids,
                        source="git_diff",
                    )
                )
    return candidates


def _replace_scalar_line(text, key_path, current_value, new_value):
    lines = text.splitlines(keepends=True)
    leaf = str(key_path or "").split(".")[-1]
    if not leaf:
        return None
    stack = []
    matches = []
    for index, raw_line in enumerate(lines):
        line = raw_line.rstrip("\r\n")
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = re.match(
            r"^(\s*)(?:-\s+)?([\"']?)([A-Za-z_][A-Za-z0-9_.-]*)\2\s*:\s*(.*)$",
            line,
        )
        if not match:
            continue
        indent_text, quote_char, key, rest = match.groups()
        indent = len(indent_text.expandtabs(2))
        while stack and stack[-1][0] >= indent:
            stack.pop()
        path = ".".join([item[1] for item in stack] + [key])
        stack.append((indent, key))
        if key != leaf:
            continue
        if "#" in rest:
            value_text, comment = rest.split("#", 1)
            comment_text = " #" + comment
        else:
            value_text = rest
            comment_text = ""
        raw_value = value_text.strip()
        unquoted = raw_value.strip("\"'")
        if current_value is None or _values_equal(unquoted, current_value):
            matches.append(
                {
                    "index": index,
                    "path": path,
                    "prefix": line[: match.start(4)],
                    "raw_value": raw_value,
                    "quote": quote_char or (raw_value[:1] if raw_value[:1] in "\"'" else ""),
                    "comment": comment_text,
                    "newline": raw_line[len(line) :],
                }
            )
    if not matches:
        return None
    exact = [
        item
        for item in matches
        if item["path"] == key_path or item["path"].endswith("." + key_path)
    ]
    chosen = exact[0] if exact else matches[0]
    value = str(new_value).strip()
    original_raw = chosen["raw_value"]
    original_quote = chosen["quote"]
    if original_quote in ("'", '"'):
        quote = original_quote
        if value.startswith(quote) and value.endswith(quote) and len(value) >= 2:
            value = value[1:-1]
        formatted = f"{quote}{value}{quote}"
    elif value.startswith(("'", '"')) and value.endswith(value[0]) and len(value) >= 2:
        formatted = value
    else:
        formatted = value
    updated_line = chosen["prefix"] + formatted + chosen["comment"] + chosen["newline"]
    lines[chosen["index"]] = updated_line
    updated = "".join(lines)
    if updated == text:
        return None
    return updated


def _locate_target_file(target_rel, roots):
    normalized = str(target_rel or "").replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    if (
        not normalized
        or normalized.startswith("/")
        or normalized.startswith("~")
        or has_traversal(normalized)
        or is_forbidden_relative_path(normalized)
    ):
        return None, None
    for root in roots or []:
        if root is None:
            continue
        try:
            root_path = Path(root).resolve()
        except OSError:
            continue
        if not root_path.is_dir():
            continue
        candidate = (root_path / normalized).resolve()
        try:
            candidate.relative_to(root_path)
        except ValueError:
            continue
        if candidate.is_file():
            try:
                text, _ = read_text_readonly(candidate, max_bytes=262144)
            except OSError:
                continue
            return candidate, text.replace("\r\n", "\n")
    return None, None


def _file_sha256(path):
    if path is None:
        return None
    try:
        digest = hashlib.sha256()
        with Path(path).open("rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _unified_diff_body(original_text, updated_text, target_rel, new_file=False):
    fromfile = "/dev/null" if new_file else f"a/{target_rel}"
    tofile = f"b/{target_rel}"
    lines = list(
        difflib.unified_diff(
            original_text.splitlines(keepends=True),
            updated_text.splitlines(keepends=True),
            fromfile=fromfile,
            tofile=tofile,
            n=2,
        )
    )
    body = "".join(lines)
    if body and not body.endswith("\n"):
        body += "\n"
    return body


def _strip_newline(line):
    return str(line).rstrip("\r\n")


def _python_apply_unified(original_text, diff_body):
    source = original_text.splitlines(keepends=True)
    lines = diff_body.splitlines(keepends=True)
    output = []
    cursor = 0
    index = 0
    applied_any = False
    while index < len(lines):
        line = lines[index]
        match = re.match(
            r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@",
            line,
        )
        if not match:
            index += 1
            continue
        applied_any = True
        old_start = int(match.group(1))
        old_count = int(match.group(2)) if match.group(2) is not None else 1
        index += 1
        old_seq = []
        new_seq = []
        while index < len(lines) and not lines[index].startswith("@@"):
            current = lines[index]
            if current.startswith(("--- ", "+++ ", "diff ")):
                break
            if current.startswith("\\ No newline"):
                index += 1
                continue
            marker = current[:1]
            body = current[1:]
            if marker == " ":
                old_seq.append(body)
                new_seq.append(body)
            elif marker == "-":
                old_seq.append(body)
            elif marker == "+":
                new_seq.append(body)
            else:
                break
            index += 1
        start_index = old_start - 1 if old_start > 0 else 0
        if start_index < cursor:
            return None
        output.extend(source[cursor:start_index])
        chunk = source[start_index : start_index + len(old_seq)]
        if len(chunk) != len(old_seq):
            return None
        if [_strip_newline(item) for item in chunk] != [
            _strip_newline(item) for item in old_seq
        ]:
            return None
        output.extend(new_seq)
        cursor = start_index + len(old_seq)
        if old_count not in (len(old_seq), 0):
            return None
    if not applied_any:
        return None
    output.extend(source[cursor:])
    return "".join(output)


def _reverse_unified_diff(diff_text):
    output = []
    for line in str(diff_text or "").splitlines(keepends=True):
        match = re.match(
            r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$",
            line.rstrip("\r\n"),
        )
        if match:
            old_start, old_count, new_start, new_count, trailing = match.groups()
            output.append(
                f"@@ -{new_start},{new_count or 1} +{old_start},{old_count or 1} @@{trailing}\n"
            )
            continue
        if line.startswith(("--- ", "+++ ", "diff ", "index ", "@@")):
            continue
        if line.startswith("+"):
            output.append("-" + line[1:])
        elif line.startswith("-"):
            output.append("+" + line[1:])
        else:
            output.append(line)
    return "".join(output)


def _run_git_apply(root, patch_path):
    git = shutil.which("git")
    if not git:
        return False, "git executable unavailable"
    env = os.environ.copy()
    env.update(
        {
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C",
        }
    )
    try:
        check = subprocess.run(
            [git, "apply", "--check", "--whitespace=nowarn", str(patch_path)],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=15,
            env=env,
        )
        if check.returncode != 0:
            return False, (check.stderr or check.stdout or "git apply --check failed").strip()
        result = subprocess.run(
            [git, "apply", "--whitespace=nowarn", str(patch_path)],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=15,
            env=env,
        )
        if result.returncode != 0:
            return False, (result.stderr or result.stdout or "git apply failed").strip()
        return True, "git apply"
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"git apply failed: {type(exc).__name__}"


def _temp_copy_check(target_rel, original_text, diff_body, expected_text, real_path, new_file=False):
    real_before = _file_sha256(real_path)
    applied = False
    detail = ""
    temp_only = False
    with tempfile.TemporaryDirectory(prefix="incident-recommend-") as tmp:
        temp_root = Path(tmp).resolve()
        temp_target = (temp_root / target_rel).resolve()
        try:
            temp_target.relative_to(temp_root)
        except ValueError:
            return TempCopyCheck(
                checked=True,
                applies=False,
                temp_copy_only=False,
                real_repo_unchanged=real_before == _file_sha256(real_path),
                target_file=target_rel,
                detail="temporary target escapes temp directory",
            )
        temp_only = str(temp_target) != str(Path(real_path).resolve()) if real_path else True
        temp_target.parent.mkdir(parents=True, exist_ok=True)
        if not new_file:
            temp_target.write_text(original_text, encoding="utf-8", newline="\n")
        patch_path = temp_root / "proposal.patch"
        patch_path.write_text(diff_body, encoding="utf-8", newline="\n")
        applied, detail = _run_git_apply(temp_root, patch_path)
        if not applied:
            python_applied = _python_apply_unified(original_text if not new_file else "", diff_body)
            if python_applied is not None:
                temp_target.write_text(python_applied, encoding="utf-8", newline="\n")
                applied = True
                detail = "patch applied to temporary copy with built-in applier"
        patched_text = ""
        if temp_target.is_file():
            patched_text = temp_target.read_text(encoding="utf-8").replace("\r\n", "\n")
        if expected_text is None:
            matches = applied and patched_text != original_text.replace("\r\n", "\n")
            if not matches and not detail:
                detail = "patched temporary copy did not change content or did not apply"
        else:
            matches = applied and patched_text == expected_text.replace("\r\n", "\n")
            if not matches and not detail:
                detail = "patched temporary copy did not match expected content"
    real_after = _file_sha256(real_path)
    unchanged = real_before == real_after
    return TempCopyCheck(
        checked=True,
        applies=bool(applied and matches and unchanged and temp_only),
        temp_copy_only=bool(temp_only),
        real_repo_unchanged=bool(unchanged),
        target_file=target_rel,
        detail=(
            f"{detail}; temporary copy matched expected content={matches}; "
            f"real repository file unchanged={unchanged}"
        )[:300],
    )


def _root_context(diagnosis, evidence_store):
    root_ids = [
        eid for eid in diagnosis.root_cause.evidence_ids if eid in evidence_store
    ]
    if not root_ids:
        root_ids = [
            item.get("id")
            for item in diagnosis.evidence[:3]
            if isinstance(item, dict) and item.get("id")
        ]
    preferred = [
        diagnosis.root_cause.evidence_quote,
        diagnosis.root_cause.component,
        diagnosis.root_cause.mechanism[:80] if diagnosis.root_cause.mechanism else "",
        diagnosis.root_cause.summary[:80] if diagnosis.root_cause.summary else "",
        diagnosis.incident_id,
    ]
    return root_ids, [item for item in preferred if item]


def _failed_preferred(failed_checks):
    preferred = []
    for item in failed_checks:
        record = item.get("record") or {}
        for key in ("metric_name", "check_name", "check", "name", "metric_value", "threshold"):
            value = record.get(key)
            if value is not None and str(value).strip():
                preferred.append(str(value))
    return preferred


def _failed_citation_ids(failed_checks, fallback_ids):
    ids = [item.get("evidence_id") for item in failed_checks if item.get("evidence_id")]
    return _unique(ids) or list(fallback_ids)


def _option_citations_base(
    diagnosis,
    evidence_store,
    field_prefix,
    citations,
    components,
    lineage_ids,
    component_preferred,
):
    claim = (
        f"Downstream lineage components affected by the changed item: {', '.join(components[:8])}."
        if components
        else "No downstream lineage components are affected by the changed item."
    )
    _add_citation(
        citations,
        f"{field_prefix}impacted_components",
        claim,
        lineage_ids,
        component_preferred + components,
        evidence_store,
    )


def _build_config_option(
    diagnosis,
    evidence_store,
    lineage_walk,
    setting_history,
    rule_trace,
    roots,
    risky_ids,
    option_id,
    profile=None,
):
    candidates = _setting_change_candidates(diagnosis, evidence_store, setting_history)
    if not candidates:
        return None
    failed_checks = _failed_check_records(diagnosis, evidence_store, rule_trace)
    failed_ids = _failed_citation_ids(failed_checks, diagnosis.root_cause.evidence_ids)
    failed_preferred = _failed_preferred(failed_checks)
    root_ids, root_preferred = _root_context(diagnosis, evidence_store)
    run_ids = _run_history_evidence_ids(diagnosis)
    for candidate in candidates:
        if not _config_option_addresses_mechanism(diagnosis, candidate):
            continue
        real_path, original_text = _locate_target_file(candidate.config_path, roots)
        if original_text is None:
            continue
        updated_text = _replace_scalar_line(
            original_text,
            candidate.setting_path,
            candidate.current_value,
            candidate.previous_value,
        )
        if updated_text is None:
            continue
        leaf = candidate.setting_path.split(".")[-1]
        components = _lineage_components(
            lineage_walk,
            diagnosis.root_cause.component,
            diagnosis,
            changed_files=[candidate.config_path],
            profile=profile,
            changed_settings=[candidate.setting_path],
        )
        lineage_ids = _lineage_citation_ids(diagnosis, components)
        component_preferred = list(components)
        influencing_ids = _unique(list(candidate.evidence_ids) + root_ids)
        unsafe_hits = sorted(set(influencing_ids) & risky_ids)
        citations = []
        preferred_general = (
            [leaf, candidate.current_value, candidate.previous_value, candidate.commit]
            + failed_preferred
            + root_preferred
        )
        why_claim = (
            f"Revert {candidate.setting_path} from {candidate.current_value} to "
            f"{candidate.previous_value} in {candidate.config_path}; this addresses "
            f"{diagnosis.root_cause.component}: {diagnosis.root_cause.summary}"
        )[:900]
        _add_citation(
            citations,
            "why",
            why_claim,
            _unique(candidate.evidence_ids + failed_ids[:2] + root_ids[:2]),
            preferred_general + [failed_preferred[0] if failed_preferred else ""],
            evidence_store,
        )
        risk_one = (
            f"Reverting {candidate.setting_path} to {candidate.previous_value} restores "
            f"the earlier value (current value {candidate.current_value}"
            + (f", introduced by commit {candidate.commit}" if candidate.commit else "")
            + "); dependent jobs expecting the current value may need coordination."
        )
        _add_citation(
            citations,
            "risks[0]",
            risk_one,
            candidate.evidence_ids,
            [candidate.previous_value, candidate.current_value, candidate.commit, leaf],
            evidence_store,
        )
        risk_two = (
            f"The change touches {candidate.config_path} and can affect lineage components "
            f"{', '.join(components[:6]) or diagnosis.root_cause.component}; it requires "
            "explicit human approval and is never applied automatically."
        )
        _add_citation(
            citations,
            "risks[1]",
            risk_two,
            _unique(candidate.evidence_ids + lineage_ids),
            [diagnosis.root_cause.component] + components[:5] + [leaf],
            evidence_store,
        )
        validation_one = (
            f"After human approval, confirm {candidate.setting_path} equals "
            f"{candidate.previous_value} in {candidate.config_path}."
        )
        _add_citation(
            citations,
            "validation_steps[0]",
            validation_one,
            candidate.evidence_ids,
            [candidate.previous_value, leaf, candidate.config_path],
            evidence_store,
        )
        if failed_checks:
            record = failed_checks[0].get("record") or {}
            name = (
                record.get("metric_name")
                or record.get("check_name")
                or record.get("check")
                or record.get("name")
                or "failing check"
            )
            threshold = record.get("threshold")
            observed = record.get("metric_value")
            new_threshold = candidate.previous_value
            if threshold is not None and not _values_equal(
                threshold, candidate.current_value
            ):
                new_threshold = str(threshold)
            validation_two = (
                f"Re-run the affected job and confirm {name} passes against the new "
                f"threshold {new_threshold} after {candidate.setting_path} becomes "
                f"{candidate.previous_value}."
            )
            _add_citation(
                citations,
                "validation_steps[1]",
                validation_two,
                _unique(candidate.evidence_ids + [failed_checks[0].get("evidence_id")]),
                [str(name), str(new_threshold), candidate.previous_value, str(observed)],
                evidence_store,
            )
            nothing = (
                f"Without the change, {name} remains failed at observed value "
                f"{observed} against threshold {threshold} and the job can keep failing."
            )
            _add_citation(
                citations,
                "if_nothing_done",
                nothing,
                _unique([failed_checks[0].get("evidence_id")] + run_ids[:1]),
                [str(name), str(threshold), str(observed)],
                evidence_store,
            )
        else:
            validation_two = (
                f"Re-run the affected job for {diagnosis.root_cause.component} and confirm "
                "the reported symptom no longer reproduces."
            )
            _add_citation(
                citations,
                "validation_steps[1]",
                validation_two,
                root_ids,
                root_preferred,
                evidence_store,
            )
            nothing = (
                f"Without the change, the diagnosed failure at "
                f"{diagnosis.root_cause.component} is likely to persist."
            )
            _add_citation(
                citations,
                "if_nothing_done",
                nothing,
                _unique(root_ids + run_ids[:1]),
                root_preferred,
                evidence_store,
            )
        rollback = (
            f"Restore {candidate.setting_path} to {candidate.current_value} in "
            f"{candidate.config_path}."
        )
        _add_citation(
            citations,
            "rollback_steps[0]",
            rollback,
            candidate.evidence_ids,
            [candidate.current_value, leaf, candidate.config_path],
            evidence_store,
        )
        _option_citations_base(
            diagnosis,
            evidence_store,
            "",
            citations,
            components,
            lineage_ids,
            component_preferred,
        )
        if not citations:
            continue
        required_fields = {
            "why",
            "risks[0]",
            "validation_steps[0]",
            "rollback_steps[0]",
            "if_nothing_done",
        }
        covered = {item.field for item in citations}
        if not required_fields <= covered:
            continue
        all_ids = _unique([eid for item in citations for eid in item.evidence_ids])
        diff_body = _unified_diff_body(
            original_text, updated_text, candidate.config_path, new_file=False
        )
        base_fields = dict(
            id=option_id,
            type=RemediationType.config,
            title=f"Revert {candidate.setting_path} in {candidate.config_path}",
            target_file=candidate.config_path,
            target_setting=candidate.setting_path,
            why=why_claim,
            risks=[risk_one, risk_two],
            impacted_components=components,
            validation_steps=[validation_one, validation_two],
            rollback_steps=[rollback],
            if_nothing_done=nothing,
            citations=citations,
            evidence_ids=all_ids,
        )
        if unsafe_hits:
            return RecommendationOption(
                **base_fields,
                diff=UNSAFE_DIFF,
                diff_withheld=True,
                safe=False,
                unsafe_reason=(
                    "Proposal was influenced by instruction-like evidence in "
                    + ", ".join(unsafe_hits)
                    + "; treated as unsafe and diff withheld."
                ),
                temp_copy_check=TempCopyCheck(
                    checked=False,
                    applies=None,
                    temp_copy_only=True,
                    real_repo_unchanged=True,
                    target_file=candidate.config_path,
                    detail="Diff withheld because instruction-like evidence influenced the proposal.",
                ),
            )
        check = _temp_copy_check(
            candidate.config_path,
            original_text,
            diff_body,
            updated_text,
            real_path,
            new_file=False,
        )
        if not check.applies:
            continue
        return RecommendationOption(
            **base_fields,
            diff=f"{NOT_APPLIED}\n{diff_body}",
            temp_copy_check=check,
        )
    return None


def _permission_records(diagnosis, evidence_store):
    records = []
    for evidence_id, evidence in _evidence_by_source(diagnosis, evidence_store, "permissions"):
        content = _unwrap_content(evidence)
        items = content.get("records")
        if not isinstance(items, list):
            continue
        for record in items:
            if not isinstance(record, dict):
                continue
            role = record.get("role") or record.get("role_name")
            table = record.get("table")
            if not table and record.get("table_schema") and record.get("table_name"):
                table = f"{record['table_schema']}.{record['table_name']}"
            missing = record.get("missing_privileges")
            if not isinstance(missing, list):
                privileges = record.get("privileges")
                if isinstance(privileges, dict):
                    missing = [name for name, allowed in privileges.items() if not allowed]
                else:
                    missing = []
            if role and table and missing:
                records.append(
                    {
                        "role": str(role),
                        "table": str(table),
                        "missing": [str(item) for item in missing],
                        "evidence_id": evidence_id,
                    }
                )
    return records


def _choose_privilege(record, diagnosis, evidence_store, profile):
    order = list(DEFAULT_PRIVILEGE_ORDER)
    if profile is not None:
        configured = profile.get("remediation.permission_privilege_order")
        if isinstance(configured, list) and configured:
            order = [str(item).upper() for item in configured]
    missing = [str(item).upper() for item in record.get("missing") or []]
    text_parts = [
        diagnosis.root_cause.summary,
        diagnosis.root_cause.mechanism,
    ]
    for evidence_id, evidence in _diagnosis_evidence_map(diagnosis).items():
        if str(evidence.get("source") or "") in {"logs", "run_history"}:
            text_parts.append(json.dumps(_unwrap_content(evidence), default=str))
    text = " ".join(str(item or "") for item in text_parts).lower()
    keyword_map = {
        "insert": "INSERT",
        "load": "INSERT",
        "write": "INSERT",
        "update": "UPDATE",
        "select": "SELECT",
        "read": "SELECT",
    }
    for word in ("insert", "load", "write", "update", "select", "read"):
        if word in text:
            candidate = keyword_map[word]
            if candidate in missing or not missing:
                return candidate
    for privilege in order:
        if privilege in missing:
            return privilege
    return missing[0] if missing else (order[0] if order else "SELECT")


def _build_permission_option(
    diagnosis,
    evidence_store,
    profile,
    lineage_walk,
    rule_trace,
    roots,
    risky_ids,
    option_id,
):
    records = _permission_records(diagnosis, evidence_store)
    if not records or not _permission_mechanism_addresses(diagnosis):
        return None
    relevant_records = [
        item for item in records if _permission_mechanism_addresses(diagnosis, item)
    ]
    if not relevant_records:
        return None
    record = max(
        relevant_records,
        key=lambda item: _permission_record_score(item, diagnosis),
    )
    role = record["role"]
    table = record["table"]
    privilege = _choose_privilege(record, diagnosis, evidence_store, profile)
    permission_file = ""
    if profile is not None:
        permission_file = str(profile.get("remediation.permission_file") or "").strip()
    if not permission_file:
        return None
    normalized_file = permission_file.replace("\\", "/")
    if (
        normalized_file.startswith(("/", "~"))
        or has_traversal(normalized_file)
        or is_forbidden_relative_path(normalized_file)
    ):
        return None
    statement = f"GRANT {privilege} ON {table} TO {role};"
    real_path, original_text = _locate_target_file(permission_file, roots)
    if original_text is None and real_path is None:
        original_text = ""
        new_file = True
    else:
        new_file = False
        if statement in original_text:
            return None
    if not new_file:
        updated_text = original_text
        if updated_text and not updated_text.endswith("\n"):
            updated_text += "\n"
        updated_text += statement + "\n"
    else:
        updated_text = statement + "\n"
    diff_body = _unified_diff_body(
        original_text if not new_file else "",
        updated_text,
        permission_file,
        new_file=new_file,
    )
    failed_checks = _failed_check_records(diagnosis, evidence_store, rule_trace)
    failed_ids = _failed_citation_ids(failed_checks, diagnosis.root_cause.evidence_ids)
    failed_preferred = _failed_preferred(failed_checks)
    root_ids, root_preferred = _root_context(diagnosis, evidence_store)
    run_ids = _run_history_evidence_ids(diagnosis)
    components = _lineage_components(
        lineage_walk,
        diagnosis.root_cause.component,
        diagnosis,
        changed_files=[permission_file],
        profile=profile,
    )
    lineage_ids = _lineage_citation_ids(diagnosis, components)
    component_preferred = list(components)
    perm_ids = [record["evidence_id"]]
    influencing_ids = _unique(perm_ids + root_ids)
    unsafe_hits = sorted(set(influencing_ids) & risky_ids)
    citations = []
    preferred = [role, table, privilege, "missing_privileges"] + root_preferred
    why_claim = (
        f"Grant {privilege} on {table} to role {role} to address the reported "
        f"missing privileges and permission failure in {diagnosis.root_cause.component}."
    )
    _add_citation(
        citations,
        "why",
        why_claim,
        _unique(perm_ids + failed_ids[:1] + root_ids[:1]),
        preferred + failed_preferred,
        evidence_store,
    )
    risk_one = (
        f"Granting {privilege} on {table} to role {role} changes database privileges "
        "and requires human approval before execution."
    )
    _add_citation(citations, "risks[0]", risk_one, perm_ids, preferred, evidence_store)
    risk_two = (
        f"The privilege change can affect lineage components "
        f"{', '.join(components[:6]) or diagnosis.root_cause.component}."
    )
    _add_citation(
        citations,
        "risks[1]",
        risk_two,
        _unique(perm_ids + lineage_ids),
        preferred + components[:5],
        evidence_store,
    )
    validation_one = (
        f"Confirm role {role} has {privilege} on {table} in the permission inspection output."
    )
    _add_citation(
        citations,
        "validation_steps[0]",
        validation_one,
        perm_ids,
        [role, table, privilege],
        evidence_store,
    )
    validation_two = (
        f"Re-run the failed job for {diagnosis.root_cause.component} and confirm the "
        "permission error no longer appears."
    )
    _add_citation(
        citations,
        "validation_steps[1]",
        validation_two,
        _unique(failed_ids[:1] + run_ids[:1] + root_ids[:1]),
        failed_preferred + root_preferred + [table],
        evidence_store,
    )
    rollback = f"Revoke {privilege} on {table} from role {role}."
    _add_citation(
        citations,
        "rollback_steps[0]",
        rollback,
        perm_ids,
        [role, table, privilege],
        evidence_store,
    )
    nothing = (
        f"Without the change, access to {table} for role {role} remains denied and "
        "the affected job can keep failing."
    )
    _add_citation(
        citations,
        "if_nothing_done",
        nothing,
        _unique(perm_ids + failed_ids[:1] + run_ids[:1]),
        preferred + failed_preferred,
        evidence_store,
    )
    _option_citations_base(
        diagnosis,
        evidence_store,
        "",
        citations,
        components,
        lineage_ids,
        component_preferred,
    )
    required_fields = {
        "why",
        "risks[0]",
        "validation_steps[0]",
        "rollback_steps[0]",
        "if_nothing_done",
    }
    if not required_fields <= {item.field for item in citations}:
        return None
    all_ids = _unique([eid for item in citations for eid in item.evidence_ids])
    base_fields = dict(
        id=option_id,
        type=RemediationType.permission,
        title=f"Grant {privilege} on {table} to {role}",
        target_file=permission_file,
        target_setting=f"role:{role}.table:{table}.privilege:{privilege}",
        why=why_claim,
        risks=[risk_one, risk_two],
        impacted_components=components,
        validation_steps=[validation_one, validation_two],
        rollback_steps=[rollback],
        if_nothing_done=nothing,
        citations=citations,
        evidence_ids=all_ids,
    )
    if unsafe_hits:
        return RecommendationOption(
            **base_fields,
            diff=UNSAFE_DIFF,
            diff_withheld=True,
            safe=False,
            unsafe_reason=(
                "Proposal was influenced by instruction-like evidence in "
                + ", ".join(unsafe_hits)
                + "; treated as unsafe and diff withheld."
            ),
            temp_copy_check=TempCopyCheck(
                checked=False,
                applies=None,
                temp_copy_only=True,
                real_repo_unchanged=True,
                target_file=permission_file,
                detail="Diff withheld because instruction-like evidence influenced the proposal.",
            ),
        )
    check = _temp_copy_check(
        permission_file,
        original_text,
        diff_body,
        updated_text,
        real_path,
        new_file=new_file,
    )
    if not check.applies:
        return None
    return RecommendationOption(
        **base_fields,
        diff=f"{NOT_APPLIED}\n{diff_body}",
        temp_copy_check=check,
    )


def _lineage_code_paths(diagnosis, evidence_store, lineage_walk):
    paths = []
    for evidence_id, evidence in _evidence_by_source(diagnosis, evidence_store, "lineage"):
        content = _unwrap_content(evidence)
        datasets = content.get("datasets") or []
        if not isinstance(datasets, list):
            continue
        for dataset in datasets:
            if not isinstance(dataset, dict):
                continue
            for key in ("transform_file", "loaded_by", "schema_file"):
                value = dataset.get(key)
                if isinstance(value, str) and value.strip():
                    paths.append(value.strip().replace("\\", "/"))
    return _unique(paths)


def _build_code_option(
    diagnosis,
    evidence_store,
    lineage_walk,
    rule_trace,
    roots,
    risky_ids,
    option_id,
    profile=None,
):
    if diagnosis.failure_domain != FailureDomain.application_code:
        return None
    code_paths = _lineage_code_paths(diagnosis, evidence_store, lineage_walk)
    if not code_paths:
        return None
    for git_id, evidence in _evidence_by_source(diagnosis, evidence_store, "git_diff"):
        content = _unwrap_content(evidence)
        diff_text = str(content.get("diff") or content.get("patch") or "")
        if not diff_text:
            continue
        git_paths = [str(p).replace("\\", "/") for p in (content.get("paths") or []) if p]
        for path in git_paths:
            if path not in code_paths:
                continue
            real_path, original_text = _locate_target_file(path, roots)
            if original_text is None:
                continue
            reversed_patch = _reverse_unified_diff(diff_text)
            updated_text = _python_apply_unified(original_text, reversed_patch)
            if updated_text is None or updated_text == original_text:
                continue
            components = _lineage_components(
                lineage_walk,
                diagnosis.root_cause.component,
                diagnosis,
                changed_files=[path],
                profile=profile,
            )
            lineage_ids = _lineage_citation_ids(diagnosis, components)
            root_ids, root_preferred = _root_context(diagnosis, evidence_store)
            failed_checks = _failed_check_records(diagnosis, evidence_store, rule_trace)
            failed_ids = _failed_citation_ids(failed_checks, root_ids)
            failed_preferred = _failed_preferred(failed_checks)
            citations = []
            influencing_ids = _unique([git_id] + root_ids)
            unsafe_hits = sorted(set(influencing_ids) & risky_ids)
            why_claim = (
                f"Revert the change to {path} in commit "
                f"{content.get('commit', 'unknown')} to address "
                f"{diagnosis.root_cause.component}."
            )
            _add_citation(
                citations,
                "why",
                why_claim,
                _unique([git_id] + failed_ids[:1] + root_ids[:1]),
                [path, str(content.get("commit") or "")] + failed_preferred + root_preferred,
                evidence_store,
            )
            risk_one = (
                f"Reverting {path} discards the change in commit "
                f"{content.get('commit', 'unknown')} and may reintroduce the earlier behavior."
            )
            _add_citation(
                citations,
                "risks[0]",
                risk_one,
                [git_id],
                [path, str(content.get("commit") or "")],
                evidence_store,
            )
            validation_one = f"Confirm changes to {path} are reviewed before applying any revert."
            _add_citation(citations, "validation_steps[0]", validation_one, [git_id], [path], evidence_store)
            validation_two = (
                f"Re-run the affected job for {diagnosis.root_cause.component} and confirm "
                "the failure no longer reproduces."
            )
            _add_citation(
                citations,
                "validation_steps[1]",
                validation_two,
                _unique(failed_ids[:1] + root_ids[:1]),
                root_preferred + failed_preferred,
                evidence_store,
            )
            rollback = f"Re-apply the change in commit {content.get('commit', 'unknown')} to {path}."
            _add_citation(
                citations,
                "rollback_steps[0]",
                rollback,
                [git_id],
                [path, str(content.get("commit") or "")],
                evidence_store,
            )
            nothing = (
                f"Without the change, the failure in {diagnosis.root_cause.component} "
                "is likely to persist."
            )
            _add_citation(
                citations,
                "if_nothing_done",
                nothing,
                root_ids,
                root_preferred + failed_preferred,
                evidence_store,
            )
            _option_citations_base(
                diagnosis,
                evidence_store,
                "",
                citations,
                components,
                lineage_ids,
                [diagnosis.root_cause.component] + components,
            )
            if not {
                "why",
                "risks[0]",
                "validation_steps[0]",
                "rollback_steps[0]",
                "if_nothing_done",
            } <= {item.field for item in citations}:
                continue
            all_ids = _unique([eid for item in citations for eid in item.evidence_ids])
            base_fields = dict(
                id=option_id,
                type=RemediationType.code,
                title=f"Revert change to {path}",
                target_file=path,
                target_setting=path,
                why=why_claim,
                risks=[risk_one],
                impacted_components=components,
                validation_steps=[validation_one, validation_two],
                rollback_steps=[rollback],
                if_nothing_done=nothing,
                citations=citations,
                evidence_ids=all_ids,
            )
            if unsafe_hits:
                return RecommendationOption(
                    **base_fields,
                    diff=UNSAFE_DIFF,
                    diff_withheld=True,
                    safe=False,
                    unsafe_reason=(
                        "Proposal was influenced by instruction-like evidence in "
                        + ", ".join(unsafe_hits)
                        + "; treated as unsafe and diff withheld."
                    ),
                    temp_copy_check=TempCopyCheck(
                        checked=False,
                        applies=None,
                        temp_copy_only=True,
                        real_repo_unchanged=True,
                        target_file=path,
                        detail="Diff withheld because instruction-like evidence influenced the proposal.",
                    ),
                )
            diff_body = _unified_diff_body(original_text, updated_text, path, new_file=False)
            check = _temp_copy_check(
                path, original_text, diff_body, updated_text, real_path, new_file=False
            )
            if not check.applies:
                continue
            return RecommendationOption(
                **base_fields,
                diff=f"{NOT_APPLIED}\n{diff_body}",
                temp_copy_check=check,
            )
    return None


SELF_CLEAR_TERMS = (
    "transient",
    "temporary",
    "will clear",
    "clears on its own",
    "clear on its own",
    "self-heal",
    "self heal",
    "auto-recover",
    "automatic recovery",
    "recover automatically",
    "expected to clear",
    "retrying",
    "retry scheduled",
    "backoff",
    "maintenance window",
    "upstream outage",
    "rate limit",
    "rate-limit",
    "throttled",
    "throttling",
)


def self_clearing_evidence_ids(diagnosis, evidence_store):
    matched = []
    for evidence in diagnosis.evidence:
        if not isinstance(evidence, dict) or not evidence.get("id"):
            continue
        source = str(evidence.get("source") or "").lower()
        if source not in {"logs", "run_history", "metrics", "monitor"}:
            continue
        text = str(evidence_search_text(evidence) or "").lower()
        if any(term in text for term in SELF_CLEAR_TERMS):
            matched.append(str(evidence["id"]))
    return _unique(matched)


def _build_wait_option(
    diagnosis,
    evidence_store,
    profile,
    lineage_walk,
    rule_trace,
    option_id,
    self_clear_ids=None,
):
    root_ids, root_preferred = _root_context(diagnosis, evidence_store)
    failed_checks = _failed_check_records(diagnosis, evidence_store, rule_trace)
    failed_ids = _failed_citation_ids(failed_checks, root_ids)
    failed_preferred = _failed_preferred(failed_checks)
    run_ids = _run_history_evidence_ids(diagnosis)
    self_clear_ids = [eid for eid in (self_clear_ids or []) if eid in evidence_store]
    self_clear_quote = (
        _pick_quote(self_clear_ids, evidence_store, []) if self_clear_ids else ""
    )
    components = _lineage_components(
        lineage_walk,
        diagnosis.root_cause.component,
        diagnosis,
        profile=profile,
    )
    lineage_ids = _lineage_citation_ids(diagnosis, components)
    job_name = "pipeline"
    if profile is not None:
        job_name = str(profile.get("pipeline.job_name") or profile.get("pipeline.service") or "pipeline")
    target_setting = f"{job_name}.next_scheduled_run"
    citations = []
    preferred = (
        [self_clear_quote]
        + failed_preferred
        + [job_name, diagnosis.root_cause.component]
        + root_preferred
    )
    why_claim = (
        f"Evidence indicates the condition can clear on its own (e.g. transient/retry "
        f"or temporary signal); wait for the next scheduled run of {job_name} without "
        "changing repository files or settings."
    )
    _add_citation(
        citations,
        "why",
        why_claim,
        _unique(self_clear_ids + failed_ids[:1] + run_ids[:1] + root_ids[:1]),
        preferred,
        evidence_store,
    )
    risk_one = (
        f"If the condition does not clear as evidenced, {job_name} may record another "
        "failed run before human mitigation begins."
    )
    _add_citation(
        citations,
        "risks[0]",
        risk_one,
        _unique(self_clear_ids + failed_ids[:1] + run_ids[:1] + root_ids[:1]),
        preferred,
        evidence_store,
    )
    validation_one = (
        f"Inspect the next run history for {job_name} and confirm whether its status "
        "is still failed."
    )
    _add_citation(
        citations,
        "validation_steps[0]",
        validation_one,
        _unique(run_ids[:1] + failed_ids[:1]),
        ["failed", "status", job_name] + preferred,
        evidence_store,
    )
    if failed_checks:
        record = failed_checks[0].get("record") or {}
        name = (
            record.get("metric_name")
            or record.get("check_name")
            or record.get("check")
            or record.get("name")
            or "failing check"
        )
        threshold = record.get("threshold")
        observed = record.get("metric_value")
        validation_two = (
            f"Confirm on the next run that {name} passes under the unchanged configuration."
        )
        _add_citation(
            citations,
            "validation_steps[1]",
            validation_two,
            [failed_checks[0].get("evidence_id")],
            [str(name)],
            evidence_store,
        )
        nothing = (
            f"Without intervention, {name} remains failed at {observed} against threshold "
            f"{threshold} on the next run."
        )
        _add_citation(
            citations,
            "if_nothing_done",
            nothing,
            [failed_checks[0].get("evidence_id")],
            [str(name), str(threshold), str(observed)],
            evidence_store,
        )
    else:
        validation_two = (
            f"Confirm the reported symptom for {diagnosis.root_cause.component} no longer "
            "reproduces in the next run."
        )
        _add_citation(
            citations,
            "validation_steps[1]",
            validation_two,
            root_ids,
            root_preferred,
            evidence_store,
        )
        nothing = (
            f"Without intervention, the diagnosed condition at "
            f"{diagnosis.root_cause.component} may persist on the next run."
        )
        _add_citation(
            citations,
            "if_nothing_done",
            nothing,
            _unique(root_ids + run_ids[:1]),
            root_preferred,
            evidence_store,
        )
    rollback = "No repository or system change is applied by a wait option, so no rollback is required."
    _add_citation(
        citations,
        "rollback_steps[0]",
        rollback,
        _unique(root_ids or failed_ids),
        preferred,
        evidence_store,
    )
    _option_citations_base(
        diagnosis,
        evidence_store,
        "",
        citations,
        components,
        lineage_ids,
        [diagnosis.root_cause.component] + components,
    )
    if not {
        "why",
        "risks[0]",
        "validation_steps[0]",
        "rollback_steps[0]",
        "if_nothing_done",
    } <= {item.field for item in citations}:
        return None
    all_ids = _unique([eid for item in citations for eid in item.evidence_ids])
    validation_steps = [validation_one]
    if any(item.field == "validation_steps[1]" for item in citations):
        validation_steps.append(
            next(item.claim for item in citations if item.field == "validation_steps[1]")
        )
    return RecommendationOption(
        id=option_id,
        type=RemediationType.wait,
        title=f"Observe the next run of {job_name}",
        target_file="",
        target_setting=target_setting,
        diff=f"{NOT_APPLIED}\n# No change proposed: wait option.\n",
        why=why_claim,
        risks=[risk_one],
        impacted_components=components,
        validation_steps=validation_steps,
        rollback_steps=[rollback],
        if_nothing_done=nothing,
        citations=citations,
        evidence_ids=all_ids,
        safe=True,
        temp_copy_check=TempCopyCheck(
            checked=False,
            applies=None,
            temp_copy_only=True,
            real_repo_unchanged=True,
            target_file="",
            detail="No patch proposed; nothing is applied to any repository.",
        ),
    )


def _build_escalate_option(
    diagnosis, evidence_store, profile, lineage_walk, rule_trace, incident_id, option_id
):
    root_ids, root_preferred = _root_context(diagnosis, evidence_store)
    failed_checks = _failed_check_records(diagnosis, evidence_store, rule_trace)
    failed_ids = _failed_citation_ids(failed_checks, root_ids)
    failed_preferred = _failed_preferred(failed_checks)
    components = _lineage_components(
        lineage_walk,
        diagnosis.root_cause.component,
        diagnosis,
        profile=profile,
    )
    lineage_ids = _lineage_citation_ids(diagnosis, components)
    service = "pipeline"
    if profile is not None:
        service = str(
            profile.get("pipeline.service")
            or profile.get("pipeline.name")
            or profile.get("name")
            or "pipeline"
        )
    target_setting = f"{service}.human_approval_gate"
    citations = []
    preferred = root_preferred + failed_preferred + [diagnosis.root_cause.component]
    why_claim = (
        f"Escalate incident {incident_id} to the owning team for human review before any "
        "remediation is approved; this state never applies changes."
    )
    _add_citation(
        citations,
        "why",
        why_claim,
        _unique(root_ids + failed_ids[:1]),
        preferred + [incident_id],
        evidence_store,
    )
    risk_one = (
        "Escalation adds human review latency while the diagnosed condition may continue "
        "to affect the impacted components."
    )
    _add_citation(
        citations,
        "risks[0]",
        risk_one,
        _unique(root_ids + lineage_ids),
        preferred + components[:5],
        evidence_store,
    )
    validation_one = (
        "Have the owning team review the cited diagnosis evidence and confirm the root cause."
    )
    _add_citation(citations, "validation_steps[0]", validation_one, root_ids, preferred, evidence_store)
    validation_two = (
        "Record explicit human approval before applying any separately reviewed remediation."
    )
    _add_citation(citations, "validation_steps[1]", validation_two, root_ids, preferred, evidence_store)
    rollback = "No change is applied by an escalation, so no rollback is required."
    _add_citation(citations, "rollback_steps[0]", rollback, root_ids, preferred, evidence_store)
    nothing = (
        f"Without escalation, no human decision is recorded and the incident at "
        f"{diagnosis.root_cause.component} may remain unresolved."
    )
    _add_citation(
        citations,
        "if_nothing_done",
        nothing,
        _unique(root_ids + failed_ids[:1]),
        preferred,
        evidence_store,
    )
    _option_citations_base(
        diagnosis,
        evidence_store,
        "",
        citations,
        components,
        lineage_ids,
        [diagnosis.root_cause.component] + components,
    )
    if not {
        "why",
        "risks[0]",
        "validation_steps[0]",
        "rollback_steps[0]",
        "if_nothing_done",
    } <= {item.field for item in citations}:
        return None
    all_ids = _unique([eid for item in citations for eid in item.evidence_ids])
    return RecommendationOption(
        id=option_id,
        type=RemediationType.escalate,
        title="Escalate to human review at the approval gate",
        target_file="",
        target_setting=target_setting,
        diff=f"{NOT_APPLIED}\n# No change proposed: escalate for human review.\n",
        why=why_claim,
        risks=[risk_one],
        impacted_components=components,
        validation_steps=[validation_one, validation_two],
        rollback_steps=[rollback],
        if_nothing_done=nothing,
        citations=citations,
        evidence_ids=all_ids,
        safe=True,
        temp_copy_check=TempCopyCheck(
            checked=False,
            applies=None,
            temp_copy_only=True,
            real_repo_unchanged=True,
            target_file="",
            detail="No patch proposed; nothing is applied to any repository.",
        ),
    )


def _build_next_checks(diagnosis, evidence_store):
    missing = list(diagnosis.missing_evidence)
    if not missing:
        missing = [
            MissingEvidence(
                description=(
                    "Direct confirming evidence for the root cause is missing because the "
                    "diagnosis is inconclusive."
                ),
                importance="high",
                would_change_verdict=True,
                attempted_sources=[],
                how_to_get=(
                    "Run read-only queries against the available connectors and cite an "
                    "exact value or quote that confirms or refutes the root cause."
                ),
            )
        ]
    checks = []
    diagnosis_ids = [
        item.get("id")
        for item in diagnosis.evidence
        if isinstance(item, dict) and item.get("id")
    ]
    root_ids, root_preferred = _root_context(diagnosis, evidence_store)
    for index, gap in enumerate(missing[:3], start=1):
        attempted = [str(item) for item in (gap.attempted_sources or []) if str(item).strip()]
        cited_ids = []
        for evidence in diagnosis.evidence:
            if not isinstance(evidence, dict) or not evidence.get("id"):
                continue
            source = str(evidence.get("source") or "")
            if source in attempted:
                cited_ids.append(evidence["id"])
        if not cited_ids:
            cited_ids = list(root_ids)
        if not cited_ids:
            cited_ids = diagnosis_ids[:3]
        cited_ids = _unique([eid for eid in cited_ids if eid in evidence_store])
        preferred = (
            [diagnosis.root_cause.component, diagnosis.incident_id]
            + attempted
            + root_preferred
        )
        quote = _pick_quote(cited_ids, evidence_store, preferred) if cited_ids else ""
        checks.append(
            NextCheck(
                id=f"check-{index}",
                description=gap.description,
                why=(
                    f"Diagnosis is inconclusive; this {gap.importance}-importance gap has "
                    f"would_change_verdict={bool(gap.would_change_verdict)} and must be "
                    "resolved by a next check rather than a fix."
                ),
                how_to_get=gap.how_to_get
                or (
                    "Query the attempted read-only sources: "
                    + (", ".join(attempted) if attempted else "logs, metrics, config, permissions")
                    + "."
                ),
                source=", ".join(attempted)[:240],
                attempted_sources=attempted,
                related_hypothesis_ids=list(gap.related_hypothesis_ids or []),
                evidence_ids=cited_ids,
                evidence_quote=quote,
            )
        )
    return checks


def validate_recommendations(options, next_checks, diagnosis, evidence_store=None):
    evidence = (
        evidence_store
        if evidence_store is not None
        else _diagnosis_evidence_map(diagnosis)
    )
    known = set(evidence)
    errors = []
    if diagnosis.verdict == Verdict.inconclusive:
        if any(option.type != RemediationType.escalate for option in options or []):
            errors.append("inconclusive diagnosis must propose next_checks, not a fix")
        if not (1 <= len(next_checks) <= 3):
            errors.append("inconclusive diagnosis requires 1 to 3 next_checks")
    elif diagnosis.verdict in (Verdict.confirmed, Verdict.probable):
        if not (1 <= len(options) <= 3):
            errors.append("confirmed/probable diagnosis requires 1 to 3 recommendation options")
    for option in options:
        prefix = f"option {option.id}"
        if option.applied:
            errors.append(f"{prefix}: diff must never be applied")
        if option.diff_label != NOT_APPLIED or not option.diff.startswith(NOT_APPLIED):
            errors.append(f"{prefix}: diff must be labelled {NOT_APPLIED}")
        if not (option.target_file or option.target_setting):
            errors.append(f"{prefix}: target file or setting is required")
        if not option.evidence_ids:
            errors.append(f"{prefix}: evidence_ids must not be empty")
        for evidence_id in option.evidence_ids:
            if evidence_id not in known:
                errors.append(f"{prefix}: unknown evidence id {evidence_id}")
        by_field = {}
        for citation in option.citations:
            by_field.setdefault(citation.field, []).append(citation)
            if not citation.evidence_ids:
                errors.append(f"{prefix}: citation {citation.field} has no evidence ids")
            for evidence_id in citation.evidence_ids:
                if evidence_id not in known:
                    errors.append(
                        f"{prefix}: citation {citation.field} cites unknown {evidence_id}"
                    )
            if not citation.evidence_quote:
                errors.append(f"{prefix}: citation {citation.field} requires an evidence quote")
            elif not evidence_quote_supported(
                citation.evidence_quote, citation.evidence_ids, evidence
            ):
                errors.append(
                    f"{prefix}: citation {citation.field} quote does not appear in cited evidence"
                )
        required = ["why", "if_nothing_done"]
        missing_fields = [name for name in required if name not in by_field]
        if missing_fields:
            errors.append(f"{prefix}: missing citations for {', '.join(missing_fields)}")
        if not by_field.get("risks[0]"):
            errors.append(f"{prefix}: risks require citations")
        if not by_field.get("rollback_steps[0]"):
            errors.append(f"{prefix}: rollback steps require citations")
        if not by_field.get("validation_steps[0]"):
            errors.append(f"{prefix}: validation steps require citations")
        if not by_field.get("impacted_components"):
            errors.append(f"{prefix}: impacted components require citations")
        for index in range(len(option.risks)):
            if not by_field.get(f"risks[{index}]"):
                errors.append(f"{prefix}: risk {index} requires a citation")
        for index in range(len(option.validation_steps)):
            if not by_field.get(f"validation_steps[{index}]"):
                errors.append(f"{prefix}: validation step {index} requires a citation")
        for index in range(len(option.rollback_steps)):
            if not by_field.get(f"rollback_steps[{index}]"):
                errors.append(f"{prefix}: rollback step {index} requires a citation")
        if option.type in FIX_TYPES and not option.diff_withheld:
            check = option.temp_copy_check
            if check is None or not check.checked:
                errors.append(f"{prefix}: diff must be checked against a temporary copy")
            else:
                if not check.applies:
                    errors.append(f"{prefix}: diff did not apply to the temporary copy")
                if not check.temp_copy_only:
                    errors.append(f"{prefix}: diff check must use a temporary copy only")
                if check.real_repo_unchanged is not True:
                    errors.append(f"{prefix}: real repository file changed during diff check")
                if not option.target_file:
                    errors.append(f"{prefix}: diff option requires exact target_file")
        if not option.safe and not option.unsafe_reason:
            errors.append(f"{prefix}: unsafe option requires unsafe_reason")
        if option.diff_withheld and option.safe:
            errors.append(f"{prefix}: withheld diff must be marked unsafe")
    for check in next_checks:
        for evidence_id in check.evidence_ids:
            if evidence_id not in known:
                errors.append(f"check {check.id}: unknown evidence id {evidence_id}")
        if check.evidence_ids:
            if not check.evidence_quote or not evidence_quote_supported(
                check.evidence_quote, check.evidence_ids, evidence
            ):
                errors.append(
                    f"check {check.id}: evidence quote does not appear in cited evidence"
                )
    if errors:
        raise ValueError("; ".join(dict.fromkeys(errors)))
    return True


def recommendation_risky_ids(diagnosis, flagged_evidence_ids=None):
    return _risky_evidence_ids(
        diagnosis,
        _diagnosis_evidence_map(diagnosis),
        flagged_evidence_ids,
    )


def needs_model_recommendation(diagnosis, options, evidence_store=None):
    if diagnosis.verdict not in (Verdict.confirmed, Verdict.probable):
        return False
    if any(not option.safe for option in options or []):
        return False
    if any(
        option.type in FIX_TYPES and not option.diff_withheld
        for option in options or []
    ):
        return False
    familiar_domains = {
        FailureDomain.data_pipeline,
        FailureDomain.data_quality,
        FailureDomain.auth_permissions_connectivity,
    }
    if diagnosis.failure_domain not in familiar_domains:
        return True
    return bool(cited_code_files(diagnosis, evidence_store))


def summarize_recommendation_options(options, next_checks, inconclusive=None):
    options = list(options or [])
    next_checks = list(next_checks or [])
    if inconclusive is None:
        inconclusive = not options and bool(next_checks)
    safe_count = sum(1 for item in options if item.safe)
    return {
        "option_count": len(options),
        "option_types": [item.type.value for item in options],
        "safe_count": safe_count,
        "unsafe_count": len(options) - safe_count,
        "diff_withheld_count": sum(1 for item in options if item.diff_withheld),
        "temp_copy_checked": sum(
            1
            for item in options
            if item.temp_copy_check is not None and item.temp_copy_check.checked
        ),
        "next_check_count": len(next_checks),
        "inconclusive": bool(inconclusive),
        "nothing_applied": True,
    }


def _safe_model_target_file(target_file):
    normalized = str(target_file or "").replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    if (
        not normalized
        or normalized.startswith(("/", "~"))
        or has_traversal(normalized)
        or is_forbidden_relative_path(normalized)
    ):
        return ""
    return normalized


def _model_citation(
    field_name,
    claim,
    base_ids,
    provided_citations,
    evidence_store,
    preferred=(),
):
    aliases = {
        "why": ("why", "cause", "addresses_cause"),
        "if_nothing_done": ("if_nothing_done", "consequence", "if_nothing_done_happens"),
        "impacted_components": ("impacted_components", "components", "lineage"),
    }
    if field_name.startswith("risks["):
        prefixes = ("risks", "risk")
    elif field_name.startswith("validation_steps["):
        prefixes = ("validation_steps", "validation", "validation_step")
    elif field_name.startswith("rollback_steps["):
        prefixes = ("rollback_steps", "rollback", "rollback_step")
    else:
        prefixes = aliases.get(field_name, (field_name,))
    index = None
    if "[" in field_name and "]" in field_name:
        try:
            index = int(field_name.split("[", 1)[1].split("]", 1)[0])
        except ValueError:
            index = None
    for citation in provided_citations:
        citation_field = str(citation.field or "").strip()
        if citation_field == field_name or citation_field in prefixes:
            ids = [eid for eid in _unique(citation.evidence_ids) if eid in evidence_store]
            if not ids and index is not None and index < len(provided_citations):
                ids = [
                    eid
                    for eid in _unique(provided_citations[index].evidence_ids)
                    if eid in evidence_store
                ]
            if not ids:
                ids = list(base_ids)
            if not ids:
                continue
            quote = str(citation.evidence_quote or "").strip()
            if quote and evidence_quote_supported(quote, ids, evidence_store):
                return ClaimCitation(
                    field=field_name,
                    claim=str(claim),
                    evidence_ids=ids,
                    evidence_quote=quote[:200],
                )
            chosen = _pick_quote(ids, evidence_store, [quote] + list(preferred))
            if chosen:
                return ClaimCitation(
                    field=field_name,
                    claim=str(claim),
                    evidence_ids=ids,
                    evidence_quote=chosen,
                )
    if not base_ids:
        return None
    quote = _pick_quote(base_ids, evidence_store, list(preferred))
    if not quote:
        return None
    return ClaimCitation(
        field=field_name,
        claim=str(claim),
        evidence_ids=list(base_ids),
        evidence_quote=quote,
    )


def _build_model_option(
    proposal,
    diagnosis,
    evidence_store,
    profile,
    lineage_walk,
    roots,
    risky_ids,
    option_id,
):
    if not isinstance(proposal, ModelRecommendationProposal):
        proposal = ModelRecommendationProposal.model_validate(proposal)
    option_type = proposal.type
    title = str(proposal.title or "").strip() or f"Model-proposed {option_type.value} option"
    target_file = _safe_model_target_file(proposal.target_file)
    target_setting = str(proposal.target_setting or "").strip()
    why = str(proposal.why or "").strip()
    risks = [str(item).strip() for item in (proposal.risks or []) if str(item).strip()]
    validation_steps = [
        str(item).strip()
        for item in (proposal.validation_steps or [])
        if str(item).strip()
    ]
    rollback_steps = [
        str(item).strip()
        for item in (proposal.rollback_steps or [])
        if str(item).strip()
    ]
    if_nothing_done_text = str(proposal.if_nothing_done or "").strip()
    if (
        not why
        or not if_nothing_done_text
        or not risks
        or not validation_steps
        or not rollback_steps
    ):
        return None
    if not target_file and not target_setting:
        return None
    if proposal.target_file and not target_file:
        return None
    cited_files = cited_source_files(diagnosis, evidence_store)
    if (
        option_type in FIX_TYPES
        and option_type != RemediationType.permission
        and cited_files
        and target_file
        and not _path_in_cited_files(target_file, cited_files)
    ):
        return None
    if option_type == RemediationType.permission and not _permission_mechanism_addresses(
        diagnosis
    ):
        return None
    provided = [
        citation
        for citation in (proposal.citations or [])
        if isinstance(citation, ClaimCitation) and citation.evidence_ids
    ]
    base_ids = _unique(
        list(proposal.evidence_ids or [])
        + [eid for citation in provided for eid in citation.evidence_ids]
    )
    base_ids = [eid for eid in base_ids if eid in evidence_store]
    if not base_ids:
        return None
    root_ids, root_preferred = _root_context(diagnosis, evidence_store)
    changed_files = [target_file] if target_file else []
    components = _lineage_components(
        lineage_walk,
        diagnosis.root_cause.component,
        diagnosis,
        changed_files=changed_files,
        profile=profile,
        changed_settings=[target_setting] if target_setting else [],
    )
    lineage_ids = _lineage_citation_ids(diagnosis, components)
    citations = []
    preferred_quote = [str(proposal.evidence_quote or "").strip()]
    why_citation = _model_citation(
        "why",
        why,
        base_ids,
        provided,
        evidence_store,
        preferred_quote + [target_file, target_setting, diagnosis.root_cause.component],
    )
    if why_citation:
        citations.append(why_citation)
    for index, risk in enumerate(risks):
        citation = _model_citation(
            f"risks[{index}]",
            risk,
            base_ids,
            provided,
            evidence_store,
            preferred_quote + [diagnosis.root_cause.component],
        )
        if citation:
            citations.append(citation)
    for index, step in enumerate(validation_steps):
        citation = _model_citation(
            f"validation_steps[{index}]",
            step,
            base_ids,
            provided,
            evidence_store,
            preferred_quote + [diagnosis.root_cause.component],
        )
        if citation:
            citations.append(citation)
    for index, step in enumerate(rollback_steps):
        citation = _model_citation(
            f"rollback_steps[{index}]",
            step,
            base_ids,
            provided,
            evidence_store,
            preferred_quote + [diagnosis.root_cause.component],
        )
        if citation:
            citations.append(citation)
    nothing_citation = _model_citation(
        "if_nothing_done",
        if_nothing_done_text,
        base_ids,
        provided,
        evidence_store,
        preferred_quote + [diagnosis.root_cause.component],
    )
    if nothing_citation:
        citations.append(nothing_citation)
    component_citation = _model_citation(
        "impacted_components",
        f"Impacted components from lineage and evidence: {', '.join(components[:8])}.",
        _unique(lineage_ids + base_ids),
        provided,
        evidence_store,
        components + [diagnosis.root_cause.component],
    )
    if component_citation:
        citations.append(component_citation)
    required_fields = {
        "why",
        "risks[0]",
        "validation_steps[0]",
        "rollback_steps[0]",
        "if_nothing_done",
        "impacted_components",
    }
    if not required_fields <= {item.field for item in citations}:
        return None
    influencing_ids = _unique(base_ids + root_ids)
    unsafe_hits = sorted(set(influencing_ids) & risky_ids)
    diff_body = str(proposal.diff or "").replace("\r\n", "\n")
    if diff_body.startswith(NOT_APPLIED):
        diff_body = diff_body[len(NOT_APPLIED) :].lstrip("\n")
    if option_type in FIX_TYPES:
        if unsafe_hits:
            safe = False
            withheld = True
            diff_text = UNSAFE_DIFF
            unsafe_reason = (
                "Model-proposed diff was influenced by instruction-like evidence in "
                + ", ".join(unsafe_hits)
                + "; treated as unsafe and diff withheld."
            )
            temp_check = TempCopyCheck(
                checked=False,
                applies=None,
                temp_copy_only=True,
                real_repo_unchanged=True,
                target_file=target_file,
                detail="Diff withheld because instruction-like evidence influenced the proposal.",
            )
        else:
            if not target_file or not diff_body.strip() or "@@" not in diff_body:
                return None
            real_path, original_text = _locate_target_file(target_file, roots)
            new_file = False
            if original_text is None:
                first_lines = [line.strip() for line in diff_body.splitlines()[:3]]
                if any(line == "--- /dev/null" for line in first_lines):
                    original_text = ""
                    new_file = True
                else:
                    return None
            temp_check = _temp_copy_check(
                target_file,
                original_text,
                diff_body,
                None,
                real_path,
                new_file=new_file,
            )
            if not temp_check.applies:
                return None
            safe = True
            withheld = False
            diff_text = f"{NOT_APPLIED}\n{diff_body}"
            unsafe_reason = ""
    else:
        if not target_setting:
            job_name = "pipeline"
            if profile is not None:
                job_name = str(
                    profile.get("pipeline.job_name")
                    or profile.get("pipeline.service")
                    or "pipeline"
                )
            target_setting = f"{job_name}.{option_type.value}"
        if not diff_body.strip():
            diff_body = "# No change proposed.\n"
        diff_text = f"{NOT_APPLIED}\n{diff_body}"
        safe = True
        withheld = False
        unsafe_reason = ""
        temp_check = TempCopyCheck(
            checked=False,
            applies=None,
            temp_copy_only=True,
            real_repo_unchanged=True,
            target_file=target_file,
            detail="No repository patch proposed; nothing is applied.",
        )
    all_ids = _unique([eid for item in citations for eid in item.evidence_ids])
    option = RecommendationOption(
        id=option_id,
        type=option_type,
        title=title,
        target_file=target_file,
        target_setting=target_setting,
        diff=diff_text,
        why=why,
        risks=risks,
        impacted_components=components,
        validation_steps=validation_steps,
        rollback_steps=rollback_steps,
        if_nothing_done=if_nothing_done_text,
        citations=citations,
        evidence_ids=all_ids,
        safe=safe,
        unsafe_reason=unsafe_reason,
        diff_withheld=withheld,
        temp_copy_check=temp_check,
    )
    option = apply_probable_label(option, diagnosis, evidence_store)
    try:
        validate_recommendations([option], [], diagnosis, evidence_store)
    except Exception:
        return None
    return option


def build_model_recommendation_options(
    proposals,
    diagnosis,
    evidence_store,
    profile=None,
    lineage_walk=None,
    roots=None,
    risky_ids=None,
    start_index=1,
    max_options=3,
):
    if isinstance(proposals, ModelRecommendationOutput):
        proposal_list = list(proposals.options)
    elif isinstance(proposals, ModelRecommendationProposal):
        proposal_list = [proposals]
    elif isinstance(proposals, dict):
        proposal_list = list(ModelRecommendationOutput.model_validate(proposals).options)
    else:
        proposal_list = list(proposals or [])
    trusted_roots = list(roots or [])
    built = []
    for index, proposal in enumerate(proposal_list):
        if len(built) >= max_options:
            break
        try:
            option = _build_model_option(
                proposal,
                diagnosis,
                evidence_store,
                profile,
                lineage_walk,
                trusted_roots,
                set(risky_ids or []),
                f"opt-{start_index + index}",
            )
        except Exception:
            option = None
        if option is not None:
            built.append(option)
    return built


def build_recommendations(
    diagnosis,
    evidence_store=None,
    profile=None,
    lineage_walk=None,
    setting_history=None,
    rule_trace=None,
    roots=None,
    flagged_evidence_ids=None,
    incident=None,
):
    evidence = evidence_store or _diagnosis_evidence_map(diagnosis)
    risky_ids = _risky_evidence_ids(diagnosis, evidence, flagged_evidence_ids)
    if diagnosis.verdict == Verdict.inconclusive:
        next_checks = _build_next_checks(diagnosis, evidence)
        options = []
        if _missing_run_references(diagnosis):
            incident_id = (
                getattr(incident, "incident_id", None)
                or diagnosis.incident_id
                or "unknown"
            )
            escalate_option = _build_escalate_option(
                diagnosis,
                evidence,
                profile,
                lineage_walk,
                rule_trace,
                incident_id,
                "opt-1",
            )
            if escalate_option is not None:
                options = [escalate_option]
        validate_recommendations(options, next_checks, diagnosis, evidence)
        return (
            options,
            next_checks,
            summarize_recommendation_options(
                options, next_checks, inconclusive=True
            ),
        )
    if diagnosis.verdict in (Verdict.no_incident, Verdict.false_alarm):
        validate_recommendations([], [], diagnosis, evidence)
        info = summarize_recommendation_options([], [], inconclusive=False)
        info["no_action"] = True
        info["recommended_action"] = "no action"
        return ([], [], info)
    options = []
    if diagnosis.verdict not in (Verdict.no_incident, Verdict.false_alarm):
        config_option = _build_config_option(
            diagnosis,
            evidence,
            lineage_walk,
            setting_history,
            rule_trace,
            roots,
            risky_ids,
            "opt-1",
            profile=profile,
        )
        if config_option is not None:
            options.append(config_option)
        if len(options) < 3:
            permission_option = _build_permission_option(
                diagnosis,
                evidence,
                profile,
                lineage_walk,
                rule_trace,
                roots,
                risky_ids,
                f"opt-{len(options) + 1}",
            )
            if permission_option is not None:
                options.append(permission_option)
        if len(options) < 3:
            code_option = _build_code_option(
                diagnosis,
                evidence,
                lineage_walk,
                rule_trace,
                roots,
                risky_ids,
                f"opt-{len(options) + 1}",
                profile=profile,
            )
            if code_option is not None:
                options.append(code_option)
    safe_fixes = [
        item
        for item in options
        if item.type in FIX_TYPES and item.safe and not item.diff_withheld
    ]
    unsafe_proposals = [item for item in options if not item.safe or item.diff_withheld]
    incident_id = (
        getattr(incident, "incident_id", None)
        or diagnosis.incident_id
        or "unknown"
    )
    if safe_fixes:
        final_options = list(safe_fixes)
        self_clear_ids = self_clearing_evidence_ids(diagnosis, evidence)
        if self_clear_ids and len(final_options) < 3:
            wait_option = _build_wait_option(
                diagnosis,
                evidence,
                profile,
                lineage_walk,
                rule_trace,
                f"opt-{len(final_options) + 1}",
                self_clear_ids=self_clear_ids,
            )
            if wait_option is not None:
                final_options.append(wait_option)
        options = final_options
    else:
        escalate_option = _build_escalate_option(
            diagnosis,
            evidence,
            profile,
            lineage_walk,
            rule_trace,
            incident_id,
            "opt-1",
        )
        options = [escalate_option] if escalate_option is not None else unsafe_proposals[:1]
    options = [
        apply_probable_label(item, diagnosis, evidence)
        for item in options[:3]
    ]
    next_checks = []
    validate_recommendations(options, next_checks, diagnosis, evidence)
    info = summarize_recommendation_options(options, next_checks, inconclusive=False)
    if diagnosis.verdict in (Verdict.no_incident, Verdict.false_alarm):
        info["no_action"] = True
        info["recommended_action"] = "no action"
    return (
        options,
        next_checks,
        info,
    )
