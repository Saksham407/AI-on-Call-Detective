import json
import os
import subprocess
import sys
from pathlib import Path

import streamlit as st


ROOT = Path(os.environ.get("WORKSPACE_ROOT") or Path(__file__).resolve().parents[1]).resolve()
FAULTS_CLI = ROOT / "faults" / "cli.py"


st.set_page_config(page_title="Fault Injection Demo Panel", layout="wide")
st.title("Fault Injection Demo Panel")
st.warning(
    "This panel is separate from the incident agent and its API. The agent has no "
    "connector or route that can call these fault controls."
)


def fault_env():
    env = dict(os.environ)
    if "FAULT_COMPOSE_DIR" not in env and (ROOT / "docker-compose.yml").is_file():
        env["FAULT_COMPOSE_DIR"] = str(ROOT)
    if "FAULT_UP_SERVICES" not in env and env.get("FAULT_COMPOSE_DIR") == str(ROOT):
        env["FAULT_UP_SERVICES"] = "postgres carrier-api pipeline runtime-init agent-api ui"
    return env


def run_fault_cli(*args, timeout=900):
    command = [sys.executable, str(FAULTS_CLI), *args]
    try:
        result = subprocess.run(
            command,
            cwd=str(ROOT),
            env=fault_env(),
            text=True,
            capture_output=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
        return result.returncode, ((result.stdout or "") + (result.stderr or "")).strip()
    except Exception as exc:
        return 1, f"{type(exc).__name__}: {exc}"


def list_faults():
    code, output = run_fault_cli("list", timeout=60)
    if code != 0:
        return [], output
    return [line.strip() for line in output.splitlines() if line.strip()], ""


faults, error = list_faults()
if error:
    st.error(f"Could not list faults: {error}")

status_path = ROOT / "platform" / "artifacts" / "pipeline_status.json"
if status_path.is_file():
    try:
        status = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        status = None
    if isinstance(status, dict):
        columns = st.columns(4)
        columns[0].metric("Pipeline status", str(status.get("status")))
        columns[1].metric("Updated at", str(status.get("updated_at")))
        monitor = status.get("monitor") or {}
        columns[2].metric("Signals emitted", str(monitor.get("signals_emitted", 0)))
        ingestion = status.get("ingestion") or {}
        columns[3].metric("Run", str(ingestion.get("run_id") or "-"))

st.divider()
st.subheader("Inject a fault")
if faults:
    selected = st.selectbox("Fault", options=faults)
    if st.button("Inject selected fault", type="primary"):
        with st.spinner(f"Injecting {selected}..."):
            code, output = run_fault_cli("inject", selected)
        if code == 0:
            st.success(output or "Injection complete.")
        else:
            st.error(output or "Injection failed.")
        st.code(output, language="text")
else:
    st.caption("No faults available.")

st.divider()
st.subheader("Reset to clean baseline")
if st.button("Reset baseline"):
    with st.spinner("Resetting platform baseline..."):
        code, output = run_fault_cli("reset")
    if code == 0:
        st.success(output or "Baseline ready.")
    else:
        st.error(output or "Reset failed.")
    st.code(output, language="text")

st.divider()
st.caption(
    "Commands run `python faults/cli.py ...` with the workspace mounted. "
    "The agent API/UI runs separately and never exposes these actions."
)
