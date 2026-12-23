import json
import os
import re
import time

import requests
import streamlit as st


API_URL = os.environ.get("AGENT_API_URL", "http://localhost:8080").rstrip("/")
EVIDENCE_ID_RE = re.compile(r"ev:[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+")


st.set_page_config(page_title="Incident Agent", layout="wide")


def api_get(path, timeout=10):
    try:
        response = requests.get(f"{API_URL}{path}", timeout=timeout)
        response.raise_for_status()
        return response.json(), None
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"


def api_post(path, payload=None, raw_text=None, timeout=15):
    try:
        if raw_text is not None:
            response = requests.post(
                f"{API_URL}{path}",
                data=raw_text,
                headers={"Content-Type": "text/plain"},
                timeout=timeout,
            )
        else:
            response = requests.post(f"{API_URL}{path}", json=payload, timeout=timeout)
        response.raise_for_status()
        return response.json(), None
    except Exception as exc:
        detail = ""
        if hasattr(exc, "response") and exc.response is not None:
            detail = f" - {exc.response.text[:300]}"
        return None, f"{type(exc).__name__}: {exc}{detail}"


def dot_quote(value):
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def lineage_from_document(document, incident):
    if not isinstance(document, dict):
        return None
    nodes = []
    edges = []
    seen = set()
    for section, default_layer in (("sources", "source"), ("datasets", "dataset")):
        for item in document.get(section) or []:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            name = str(item["name"])
            if name in seen:
                continue
            seen.add(name)
            upstream = []
            raw_upstream = item.get("upstream") or item.get("upstreams") or []
            if isinstance(raw_upstream, str):
                raw_upstream = [raw_upstream]
            for entry in raw_upstream:
                if isinstance(entry, str):
                    upstream_name = entry
                elif isinstance(entry, dict):
                    upstream_name = entry.get("name") or entry.get("dataset") or entry.get("id")
                else:
                    upstream_name = None
                if upstream_name:
                    upstream.append(str(upstream_name))
                    edges.append({"from": name, "to": str(upstream_name)})
            nodes.append(
                {
                    "name": name,
                    "layer": item.get("layer") or default_layer,
                    "depth": 0,
                    "upstream": upstream,
                }
            )
    terms = []
    for key in ("assets", "services"):
        value = incident.get(key)
        if isinstance(value, list):
            terms.extend(str(entry) for entry in value if entry)
    seeds = []
    for node in nodes:
        name = node["name"]
        if any(term and (term == name or term in name or name in term) for term in terms):
            seeds.append(name)
    if not seeds:
        seeds = [node["name"] for node in nodes[:3]]
    return {
        "available": bool(nodes),
        "nodes": nodes,
        "edges": edges,
        "seeds": seeds,
        "upstream_order": [node["name"] for node in nodes],
    }


def lineage_dot(lineage):
    nodes = lineage.get("nodes") or []
    edges = lineage.get("edges") or []
    seeds = set(lineage.get("seeds") or [])
    if not nodes and not edges:
        return None
    lines = [
        "digraph lineage {",
        '  rankdir=LR;',
        '  graph [fontname="Helvetica", nodesep="0.35", ranksep="0.55"];',
        '  node [shape=box, style="rounded,filled", fontname="Helvetica", fontsize=10];',
        '  edge [color="#666666", arrowsize=0.7];',
    ]
    seen_nodes = set()
    for node in nodes:
        name = node.get("name")
        if not name or name in seen_nodes:
            continue
        seen_nodes.add(name)
        layer = node.get("layer") or "unknown"
        label = f"{name}\\n[{layer}]"
        color = "#e8f1fb"
        if layer in ("raw", "source"):
            color = "#e8f7ee"
        elif layer == "mart":
            color = "#fdf2e3"
        if name in seeds:
            color = "#fff4c2"
        lines.append(
            f"  {dot_quote(name)} [label={dot_quote(label)}, fillcolor={dot_quote(color)}];"
        )
    seen_edges = set()
    for edge in edges:
        source = edge.get("from")
        target = edge.get("to")
        if not source or not target:
            continue
        for name in (source, target):
            if name not in seen_nodes:
                seen_nodes.add(name)
                lines.append(
                    f"  {dot_quote(name)} [label={dot_quote(name)}, fillcolor=\"#f2f2f2\"];"
                )
        pair = (target, source)
        if pair in seen_edges:
            continue
        seen_edges.add(pair)
        lines.append(f"  {dot_quote(target)} -> {dot_quote(source)};")
    lines.append("}")
    return "\n".join(lines)


def evidence_buttons(evidence_ids, key_prefix, evidence_map):
    valid = []
    for evidence_id in evidence_ids or []:
        if evidence_id and evidence_id not in valid:
            valid.append(evidence_id)
    if not valid:
        st.caption("No evidence cited.")
        return
    columns = st.columns(min(max(len(valid), 1), 3))
    for index, evidence_id in enumerate(valid):
        column = columns[index % len(columns)]
        label = evidence_id
        if evidence_id not in evidence_map:
            label = f"{evidence_id} (pending)"
        if column.button(label, key=f"{key_prefix}:{evidence_id}", use_container_width=True):
            st.session_state.selected_evidence = evidence_id
            st.rerun()


def render_hypothesis_card(hypothesis, key_prefix, evidence_map):
    with st.container(border=True):
        status = str(hypothesis.get("status") or "active").upper()
        title = hypothesis.get("statement") or hypothesis.get("hypothesis_id") or "Hypothesis"
        st.markdown(f"**{title}**")
        st.caption(
            f"{status} | domain: {hypothesis.get('failure_domain')} | "
            f"component: {hypothesis.get('component')} | generator: {hypothesis.get('generator')}"
        )
        mechanism = hypothesis.get("mechanism")
        if mechanism:
            st.write(f"Mechanism: {mechanism}")
        trigger = hypothesis.get("trigger")
        if trigger:
            st.write(f"Trigger: {trigger}")
        score = hypothesis.get("score")
        prior = hypothesis.get("prior")
        if score is not None:
            try:
                value = max(0.0, min(1.0, float(score)))
            except (TypeError, ValueError):
                value = 0.0
            st.progress(value, text=f"score {value:.2f}" + (f" / prior {prior}" if prior is not None else ""))
        if hypothesis.get("rejection_reason"):
            st.error(f"Rejected: {hypothesis['rejection_reason']}")
        predictions = hypothesis.get("predictions") or hypothesis.get("predicted_observations") or []
        if predictions:
            with st.expander("Predictions / disproof"):
                for item in predictions:
                    st.write(f"- {item}")
                for item in hypothesis.get("disproof") or []:
                    st.write(f"- disproof: {item}")
        st.markdown("**Supporting evidence**")
        evidence_buttons(
            hypothesis.get("supporting_evidence_ids") or [],
            f"{key_prefix}:support",
            evidence_map,
        )
        st.markdown("**Contradicting evidence**")
        evidence_buttons(
            hypothesis.get("contradicting_evidence_ids") or [],
            f"{key_prefix}:contradict",
            evidence_map,
        )
        missing = hypothesis.get("missing_evidence") or []
        if missing:
            st.markdown("**Missing evidence**")
            for item in missing:
                st.write(f"- {item}")


def render_rejected_card(rejected, key_prefix, evidence_map):
    with st.container(border=True):
        st.markdown(f"**{rejected.get('statement') or rejected.get('hypothesis_id')}**")
        st.caption(
            f"REFUTED | domain: {rejected.get('failure_domain')} | "
            f"component: {rejected.get('component')} | "
            f"score at rejection: {rejected.get('score_at_rejection')}"
        )
        st.error(f"Reason: {rejected.get('reason_rejected')}")
        if rejected.get("evidence_quote"):
            st.code(str(rejected["evidence_quote"]), language="text")
        st.markdown("**Contradicting evidence**")
        evidence_buttons(
            rejected.get("contradicting_evidence_ids") or [],
            f"{key_prefix}:contradict",
            evidence_map,
        )


def render_live_steps(snapshot, evidence_map):
    events = snapshot.get("trace_events") or []
    status = snapshot.get("status")
    state = snapshot.get("state")
    st.caption(
        f"status={status} state={state} events={len(events)} "
        f"tool_calls={snapshot.get('tool_calls', 0)} tokens={snapshot.get('tokens_used', 0)}"
    )
    if not events:
        st.info("Waiting for the first step to stream...")
        return
    for index, event in enumerate(events):
        event_status = str(event.get("status") or "ok")
        seq = event.get("seq")
        step = event.get("step") or event.get("state") or "step"
        summary = str(event.get("decision_summary") or "").strip()
        title = f"#{seq} {step} [{event_status}]"
        if summary:
            title += f" - {summary[:120]}"
        expanded = index == len(events) - 1 or event_status in ("error", "fallback", "skipped")
        with st.expander(title, expanded=expanded):
            columns = st.columns(4)
            columns[0].write(f"**time:** {event.get('timestamp')}")
            columns[1].write(f"**state:** {event.get('state')}")
            columns[2].write(f"**latency:** {event.get('latency_ms')} ms")
            columns[3].write(f"**model:** {event.get('model') or '-'}")
            if summary:
                st.write(summary)
            tool_call = event.get("tool_call")
            if isinstance(tool_call, dict):
                st.markdown(
                    f"**Tool:** {tool_call.get('tool')} | status={tool_call.get('status')}"
                )
                st.code(json.dumps(tool_call, indent=2, sort_keys=True, default=str), language="json")
            if event.get("error"):
                st.error(json.dumps(event["error"], indent=2, sort_keys=True, default=str))
            ids = []
            if event.get("evidence_id"):
                ids.append(event["evidence_id"])
            for evidence_id in event.get("evidence_ids") or []:
                if evidence_id and evidence_id not in ids:
                    ids.append(evidence_id)
            if ids:
                st.markdown("**Evidence**")
                evidence_buttons(ids, f"event:{seq}", evidence_map)
            attributes = event.get("attributes") or {}
            if attributes:
                with st.expander("Attributes"):
                    st.code(
                        json.dumps(attributes, indent=2, sort_keys=True, default=str)[:12000],
                        language="json",
                    )


def render_hypothesis_board(snapshot, evidence_map):
    hypotheses = snapshot.get("hypotheses") or []
    diagnosis = snapshot.get("diagnosis") or {}
    rejected = diagnosis.get("rejected_hypotheses") or []
    supported = []
    refuted = []
    active = []
    for hypothesis in hypotheses:
        status = str(hypothesis.get("status") or "active").lower()
        if status in ("supported", "selected"):
            supported.append(hypothesis)
        elif status in ("refuted", "rejected"):
            refuted.append(hypothesis)
        else:
            active.append(hypothesis)
    known_rejected = {str(item.get("hypothesis_id")) for item in refuted}
    extra_rejected = [
        item for item in rejected if str(item.get("hypothesis_id")) not in known_rejected
    ]
    if not hypotheses and not rejected:
        st.info("Hypotheses will appear after the HYPOTHESISE step.")
        return
    columns = st.columns(3)
    with columns[0]:
        st.subheader(f"Supported / selected ({len(supported)})")
        if not supported:
            st.caption("None yet.")
        for index, hypothesis in enumerate(supported):
            render_hypothesis_card(hypothesis, f"hyp-supported-{index}", evidence_map)
    with columns[1]:
        st.subheader(f"Refuted / rejected ({len(refuted) + len(extra_rejected)})")
        if not refuted and not extra_rejected:
            st.caption("None yet.")
        for index, hypothesis in enumerate(refuted):
            render_hypothesis_card(hypothesis, f"hyp-refuted-{index}", evidence_map)
        for index, item in enumerate(extra_rejected):
            render_rejected_card(item, f"hyp-extra-refuted-{index}", evidence_map)
    with columns[2]:
        st.subheader(f"Active ({len(active)})")
        if not active:
            st.caption("None.")
        for index, hypothesis in enumerate(active):
            render_hypothesis_card(hypothesis, f"hyp-active-{index}", evidence_map)


def render_timeline(diagnosis, evidence_map):
    entries = (diagnosis or {}).get("timeline") or []
    if not entries:
        st.info("Timeline entries appear after diagnosis synthesis.")
        return
    for index, entry in enumerate(entries):
        with st.container(border=True):
            columns = st.columns([2, 1, 5])
            columns[0].write(f"**{entry.get('timestamp')}**")
            columns[1].write(f"`{entry.get('phase')}`")
            columns[2].write(entry.get("description") or "")
            meta = []
            if entry.get("service"):
                meta.append(f"service={entry['service']}")
            if entry.get("asset"):
                meta.append(f"asset={entry['asset']}")
            if meta:
                st.caption(" | ".join(meta))
            if entry.get("evidence_quote"):
                st.code(str(entry["evidence_quote"]), language="text")
            evidence_buttons(entry.get("evidence_ids") or [], f"timeline-{index}", evidence_map)


def render_causal_chain(diagnosis, evidence_map):
    if not diagnosis:
        st.info("Causal chain appears after diagnosis synthesis.")
        return
    root = diagnosis.get("root_cause") or {}
    with st.container(border=True):
        st.subheader("Root cause")
        st.write(root.get("summary") or "")
        columns = st.columns(3)
        columns[0].write(f"**component:** {root.get('component')}")
        columns[1].write(f"**mechanism:** {root.get('mechanism')}")
        columns[2].write(f"**trigger:** {root.get('trigger')}")
        if root.get("onset_at"):
            st.caption(f"onset_at: {root['onset_at']}")
        if root.get("evidence_quote"):
            st.code(str(root["evidence_quote"]), language="text")
        evidence_buttons(root.get("evidence_ids") or [], "root-cause", evidence_map)
    steps = diagnosis.get("causal_chain") or []
    if not steps:
        st.caption("No causal chain steps were emitted.")
    for step in steps:
        with st.container(border=True):
            st.markdown(f"**Step {step.get('step')}: {step.get('claim')}**")
            st.caption(
                f"component={step.get('component')} | mechanism={step.get('mechanism')} | "
                f"at={step.get('at')}"
            )
            if step.get("evidence_quote"):
                st.code(str(step["evidence_quote"]), language="text")
            evidence_buttons(
                step.get("evidence_ids") or [],
                f"causal-step-{step.get('step')}",
                evidence_map,
            )


def render_confidence(diagnosis, evidence_map):
    if not diagnosis:
        st.info("Confidence reasons and missing evidence appear after diagnosis synthesis.")
        return
    confidence = diagnosis.get("confidence") or {}
    columns = st.columns([1, 2])
    with columns[0]:
        st.metric("Confidence level", str(confidence.get("level") or "unknown"))
        try:
            score = float(confidence.get("score") or 0.0)
        except (TypeError, ValueError):
            score = 0.0
        st.progress(max(0.0, min(1.0, score)), text=f"score {score:.2f}")
    with columns[1]:
        st.subheader("Confidence reasons")
        reasons = confidence.get("reasons") or []
        if not reasons:
            st.caption("No confidence reasons provided.")
        for index, reason in enumerate(reasons):
            st.markdown(f"- {reason}")
            ids = []
            for match in EVIDENCE_ID_RE.findall(str(reason)):
                if match not in ids:
                    ids.append(match)
            if ids:
                evidence_buttons(ids, f"confidence-reason-{index}", evidence_map)
    st.subheader("Missing evidence")
    missing = diagnosis.get("missing_evidence") or []
    if not missing:
        st.caption("No missing evidence reported.")
    for index, item in enumerate(missing):
        with st.container(border=True):
            st.markdown(f"**{item.get('description')}**")
            st.caption(
                f"importance={item.get('importance')} | "
                f"would_change_verdict={item.get('would_change_verdict')}"
            )
            if item.get("attempted_sources"):
                st.write("Attempted sources: " + ", ".join(map(str, item["attempted_sources"])))
            if item.get("related_hypothesis_ids"):
                st.write("Related hypotheses: " + ", ".join(map(str, item["related_hypothesis_ids"])))
            if item.get("how_to_get"):
                st.info(f"How to get it: {item['how_to_get']}")
    impact = diagnosis.get("impact") or {}
    if impact.get("severity_reasons"):
        st.subheader("Severity reasons")
        for reason in impact["severity_reasons"]:
            st.write(f"- {reason}")


def render_lineage(snapshot):
    lineage = snapshot.get("lineage") or {}
    if not lineage.get("edges"):
        document_data, _ = api_get("/lineage", timeout=10)
        document = (document_data or {}).get("document")
        fallback = lineage_from_document(document, snapshot.get("incident") or {})
        if fallback and fallback.get("edges"):
            if lineage.get("seeds"):
                fallback["seeds"] = lineage["seeds"]
            lineage = fallback
    if not lineage.get("available", bool(lineage.get("nodes") or lineage.get("edges"))):
        st.info("Lineage is not available for this run.")
        return
    dot = lineage_dot(lineage)
    if dot:
        try:
            st.graphviz_chart(dot, use_container_width=True)
        except Exception as exc:
            st.warning(f"Graph rendering failed: {exc}")
    seeds = lineage.get("seeds") or []
    upstream = lineage.get("upstream_order") or []
    columns = st.columns(2)
    with columns[0]:
        st.markdown("**Seeds**")
        st.write(seeds or "none")
    with columns[1]:
        st.markdown("**Upstream order**")
        st.write(upstream or "none")
    nodes = lineage.get("nodes") or []
    if nodes:
        st.subheader("Nodes")
        st.dataframe(
            [
                {
                    "name": item.get("name"),
                    "depth": item.get("depth"),
                    "layer": item.get("layer"),
                    "upstream": ", ".join(map(str, item.get("upstream") or [])),
                }
                for item in nodes
            ],
            use_container_width=True,
            hide_index=True,
        )


def render_evidence_browser(snapshot, evidence_map):
    evidence = snapshot.get("evidence") or []
    if not evidence:
        st.info("No evidence collected yet.")
        return
    query = st.text_input("Filter evidence", key="evidence_filter")
    filtered = []
    for item in evidence:
        text = json.dumps(item, default=str).lower()
        if query and query.lower() not in text:
            continue
        filtered.append(item)
    st.caption(f"{len(filtered)} of {len(evidence)} evidence item(s)")
    for item in filtered:
        evidence_id = item.get("id")
        if st.button(
            f"{evidence_id} | {item.get('source')} | {item.get('timestamp')}",
            key=f"evidence-browser:{evidence_id}",
            use_container_width=True,
        ):
            st.session_state.selected_evidence = evidence_id
            st.rerun()


def render_sidebar_evidence(snapshot, evidence_map):
    selected = st.session_state.get("selected_evidence")
    if not selected:
        return
    st.divider()
    st.markdown("### Evidence inspector")
    st.code(selected, language="text")
    item = evidence_map.get(selected)
    if item is None:
        st.caption("Evidence is not available yet.")
        return
    st.caption(
        f"source={item.get('source')} timestamp={item.get('timestamp')} "
        f"sha256={str(item.get('sha256') or '')[:16]}"
    )
    if item.get("arguments"):
        st.markdown("**Arguments**")
        st.code(json.dumps(item["arguments"], indent=2, sort_keys=True, default=str)[:8000], language="json")
    st.markdown("**Masked content**")
    st.code(
        json.dumps(item.get("masked_content"), indent=2, sort_keys=True, default=str)[:20000],
        language="json",
    )


def main():
    st.title("Incident Agent")
    st.caption(f"API: {API_URL}")

    if "signals_cache" not in st.session_state:
        st.session_state.signals_cache = None

    with st.sidebar:
        st.header("Signal inbox")
        refresh = st.button("Refresh signals", use_container_width=True)
        if refresh or st.session_state.signals_cache is None:
            data, error = api_get("/signals", timeout=15)
            st.session_state.signals_cache = data
            if error:
                st.error(f"Could not load signals: {error}")
        data = st.session_state.signals_cache or {"signals": [], "samples": []}
        options = []
        for item in data.get("signals") or []:
            signal = item.get("signal") or {}
            options.append((f"[{item.get('source')}] {signal.get('name')} @ {signal.get('timestamp')}", signal))
        for item in data.get("samples") or []:
            signal = item.get("signal") or {}
            options.append((f"[sample:{item.get('name')}] {signal.get('name')} @ {signal.get('timestamp')}", signal))
        if options:
            selected_index = st.selectbox(
                "Pick a signal",
                options=list(range(len(options))),
                format_func=lambda index: options[index][0],
                key="signal_pick_index",
            )
            picked = options[selected_index][1]
            with st.expander("Selected signal JSON"):
                st.code(json.dumps(picked, indent=2, sort_keys=True, default=str), language="json")
            if st.button("Run picked signal", type="primary", use_container_width=True):
                result, error = api_post("/signals", payload=picked)
                if error:
                    st.error(error)
                else:
                    st.session_state.job_id = result["job_id"]
                    st.session_state.selected_evidence = None
                    st.rerun()
        else:
            st.caption("No live or sample signals found.")

        st.divider()
        st.header("Paste or upload Signal JSON")
        pasted = st.text_area(
            "Signal JSON (object, list, or JSONL)",
            height=160,
            key="pasted_signal",
        )
        uploaded = st.file_uploader("Upload Signal JSON", type=["json", "jsonl", "txt"])
        if st.button("Run pasted / uploaded Signal JSON", use_container_width=True):
            raw_text = None
            if uploaded is not None:
                raw_text = uploaded.getvalue().decode("utf-8", errors="replace")
            elif pasted.strip():
                raw_text = pasted
            if not raw_text:
                st.warning("Paste or upload a Signal JSON document first.")
            else:
                try:
                    payload = json.loads(raw_text)
                except ValueError:
                    payload = None
                if payload is not None:
                    result, error = api_post("/signals", payload=payload)
                else:
                    result, error = api_post("/signals", raw_text=raw_text)
                if error:
                    st.error(error)
                else:
                    st.session_state.job_id = result["job_id"]
                    st.session_state.selected_evidence = None
                    st.rerun()

        st.divider()
        st.header("Jobs")
        jobs_data, jobs_error = api_get("/jobs", timeout=10)
        if jobs_error:
            st.caption(f"Could not list jobs: {jobs_error}")
        else:
            jobs = (jobs_data or {}).get("jobs") or []
            if jobs:
                job_ids = [item["job_id"] for item in jobs]
                labels = {
                    item["job_id"]: f"{item['job_id']} | {item.get('status')} | {item.get('symptom') or ''}"
                    for item in jobs
                }
                current = st.session_state.get("job_id")
                default_index = job_ids.index(current) if current in job_ids else 0
                chosen = st.selectbox(
                    "Recent jobs",
                    options=job_ids,
                    index=default_index,
                    format_func=lambda job_id: labels.get(job_id, job_id),
                    key="recent_job",
                )
                if st.button("Open selected job", use_container_width=True):
                    st.session_state.job_id = chosen
                    st.session_state.selected_evidence = None
                    st.rerun()
        auto_refresh = st.toggle("Auto-refresh while running", value=True)

    job_id = st.session_state.get("job_id")
    if not job_id:
        st.info(
            "Pick a signal from the inbox, paste any Signal JSON, or POST a Signal JSON to "
            f"`{API_URL}/signals` to start a diagnosis."
        )
        with st.expander("HTTP API quickstart"):
            st.code(
                "curl -X POST http://localhost:8080/signals "
                "-H 'Content-Type: application/json' --data @signal.json\n"
                "curl http://localhost:8080/jobs/<job_id>\n"
                "curl http://localhost:8080/jobs/<job_id>/events",
                language="bash",
            )
        return

    snapshot, error = api_get(f"/jobs/{job_id}", timeout=15)
    if error:
        st.error(f"Could not load job {job_id}: {error}")
        return
    evidence_map = {
        item.get("id"): item
        for item in (snapshot.get("evidence") or [])
        if isinstance(item, dict) and item.get("id")
    }
    diagnosis = snapshot.get("diagnosis") or {}
    incident = snapshot.get("incident") or {}

    header_cols = st.columns([2, 1, 1, 1, 1])
    header_cols[0].subheader(job_id)
    header_cols[1].metric("Status", str(snapshot.get("status") or "unknown"))
    if diagnosis:
        header_cols[2].metric("Verdict", str(diagnosis.get("verdict") or "-"))
        header_cols[3].metric("Domain", str(diagnosis.get("failure_domain") or "-"))
        header_cols[4].metric("Severity", str(diagnosis.get("severity") or "-"))
    else:
        header_cols[2].metric("Verdict", "-")
        header_cols[3].metric("Domain", "-")
        header_cols[4].metric("Severity", "-")

    st.write(
        f"**Incident:** `{incident.get('incident_id')}` | "
        f"**Symptom:** {incident.get('symptom')} | "
        f"**Services:** {', '.join(incident.get('services') or []) or '-'} | "
        f"**Assets:** {', '.join(incident.get('assets') or []) or '-'}"
    )
    window = incident.get("window") or {}
    st.caption(f"Window: {window.get('start')} -> {window.get('end')}")
    if snapshot.get("error"):
        st.error(json.dumps(snapshot["error"], indent=2, sort_keys=True))
    if snapshot.get("status") == "failed":
        st.stop()

    tabs = st.tabs(
        [
            "Live Steps",
            "Hypothesis Board",
            "Timeline",
            "Lineage",
            "Causal Chain",
            "Confidence & Gaps",
            "Evidence",
        ]
    )
    with tabs[0]:
        render_live_steps(snapshot, evidence_map)
    with tabs[1]:
        render_hypothesis_board(snapshot, evidence_map)
    with tabs[2]:
        render_timeline(diagnosis, evidence_map)
    with tabs[3]:
        render_lineage(snapshot)
    with tabs[4]:
        render_causal_chain(diagnosis, evidence_map)
    with tabs[5]:
        render_confidence(diagnosis, evidence_map)
    with tabs[6]:
        render_evidence_browser(snapshot, evidence_map)

    with st.sidebar:
        render_sidebar_evidence(snapshot, evidence_map)

    if snapshot.get("status") in ("queued", "running") and auto_refresh:
        time.sleep(0.75)
        st.rerun()


if __name__ == "__main__":
    main()
