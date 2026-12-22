import re


TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


def _unwrap(data):
    if isinstance(data, dict) and "data" in data and isinstance(data["data"], dict):
        inner = data["data"]
        if "datasets" in inner or "sources" in inner:
            return inner
    return data if isinstance(data, dict) else {}


def _name_of(item):
    if isinstance(item, str):
        return item.strip()
    if isinstance(item, dict):
        for key in ("name", "dataset", "table", "source", "id"):
            if item.get(key):
                return str(item[key]).strip()
    return ""


def _node_entry(name, raw, layer=None):
    upstream = []
    if isinstance(raw, dict):
        raw_upstream = raw.get("upstream") or raw.get("upstreams") or []
        if isinstance(raw_upstream, str):
            raw_upstream = [raw_upstream]
        for item in raw_upstream:
            upstream_name = _name_of(item)
            if upstream_name:
                upstream.append(upstream_name)
    return {
        "name": name,
        "layer": (raw.get("layer") if isinstance(raw, dict) else None) or layer or "unknown",
        "upstream": upstream,
        "raw": raw if isinstance(raw, dict) else {},
    }


def _tokens(value):
    return {token.lower() for token in TOKEN_RE.findall(str(value or "")) if len(token) >= 3}


def _matches(node_name, node_tokens, term, term_tokens):
    lowered_node = node_name.lower()
    lowered_term = term.lower()
    if not lowered_term:
        return False
    if lowered_node == lowered_term or lowered_node in lowered_term or lowered_term in lowered_node:
        return True
    overlap = node_tokens & term_tokens
    if any(len(token) >= 4 for token in overlap):
        return True
    return bool(overlap) and len(lowered_term.split()) > 1


def walk_lineage(lineage_data, seed_terms):
    data = _unwrap(lineage_data)
    nodes = {}
    for dataset in data.get("datasets") or []:
        name = _name_of(dataset)
        if name:
            nodes[name] = _node_entry(name, dataset, layer="dataset")
    for source in data.get("sources") or []:
        name = _name_of(source)
        if name and name not in nodes:
            nodes[name] = _node_entry(name, source, layer="source")
    terms = [str(term).strip() for term in (seed_terms or []) if str(term or "").strip()]
    seeds = []
    for name, entry in nodes.items():
        node_tokens = _tokens(name)
        if any(_matches(name, node_tokens, term, _tokens(term)) for term in terms):
            seeds.append(name)
    fallback = False
    if not seeds and nodes:
        fallback = True
        seeds = sorted(nodes.keys())
    seeds = sorted(dict.fromkeys(seeds))
    visited = []
    seen = set()
    edges = []

    def visit(name, depth, path):
        if name in seen:
            return
        seen.add(name)
        entry = nodes.get(name) or _node_entry(name, {}, layer="unknown")
        visited.append(
            {
                "name": name,
                "depth": depth,
                "layer": entry["layer"],
                "upstream": list(entry["upstream"]),
                "path": list(path),
            }
        )
        for upstream in entry["upstream"]:
            edges.append({"from": name, "to": upstream})
            if upstream in nodes:
                visit(upstream, depth + 1, path + [upstream])

    for seed in seeds:
        visit(seed, 0, [seed])
    return {
        "available": bool(nodes),
        "seeds": seeds,
        "fallback": fallback,
        "nodes": visited,
        "edges": edges,
        "upstream_order": [item["name"] for item in sorted(visited, key=lambda item: (item["depth"], item["name"]))],
    }


def _collect_strings(value, key_hint="", depth=0):
    if depth > 6:
        return
    if isinstance(value, dict):
        for key, item in value.items():
            lowered = str(key).lower()
            if lowered in {
                "service",
                "services",
                "asset",
                "assets",
                "table",
                "dataset",
                "name",
                "path",
                "locator",
                "source",
                "component",
                "producer",
                "schema_file",
                "transform_file",
                "upstream",
                "columns",
                "derived_columns",
            }:
                yield from _collect_strings(item, lowered, depth + 1)
            else:
                yield from _collect_strings(item, key_hint, depth + 1)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _collect_strings(item, key_hint, depth + 1)
    elif isinstance(value, str):
        text = value.strip()
        if text and len(text) <= 300:
            yield text


def extract_lineage_terms(incident, triage=None, hypotheses=None, evidence_list=None):
    terms = []
    if incident is not None:
        for attr in ("services", "assets"):
            terms.extend(getattr(incident, attr, []) or [])
        symptom = getattr(incident, "symptom", None)
        if symptom:
            terms.append(symptom)
    if triage is not None:
        terms.extend(getattr(triage, "affected_components", []) or [])
        terms.extend(getattr(triage, "initial_hypothesis_areas", []) or [])
    for hypothesis in hypotheses or []:
        if getattr(hypothesis, "component", None):
            terms.append(hypothesis.component)
    for evidence in evidence_list or []:
        content = evidence.get("masked_content") if isinstance(evidence, dict) else None
        if content is None and isinstance(evidence, dict):
            content = evidence.get("content")
        terms.extend(_collect_strings(content))
        arguments = evidence.get("arguments") if isinstance(evidence, dict) else None
        if isinstance(arguments, dict):
            terms.extend(_collect_strings(arguments))
    cleaned = []
    for term in terms:
        text = str(term or "").strip()
        if text and text not in cleaned:
            cleaned.append(text)
    return cleaned
