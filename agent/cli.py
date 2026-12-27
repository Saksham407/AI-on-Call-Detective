import argparse
import json
import os
import sys
from pathlib import Path

from agent.bundles import load_bundle_incident
from agent.config import AgentSettings
from agent.preflight import DatabasePreflightError
from agent.state_machine import AgentError, IncidentAgent
from safety.paths import PathAccessError, resolve_bundle_dir


def _bundle_root():
    workspace = os.environ.get("WORKSPACE_ROOT")
    return Path(workspace) if workspace else None


def _load_incident(args):
    if args.incident_file:
        return json.loads(Path(args.incident_file).read_text(encoding="utf-8"))
    if args.incident_json:
        return json.loads(args.incident_json)
    if getattr(args, "bundle_dir", None):
        bundle_dir = resolve_bundle_dir(args.bundle_dir, root=_bundle_root())
        return load_bundle_incident(bundle_dir)
    data = sys.stdin.read()
    if data.strip():
        return json.loads(data)
    raise SystemExit("an incident context is required via --incident-file, --incident-json, --bundle-dir, or stdin")


def build_parser():
    parser = argparse.ArgumentParser(description="Run the incident diagnosis state machine.")
    parser.add_argument("--incident-file")
    parser.add_argument("--incident-json")
    parser.add_argument("--bundle-dir")
    parser.add_argument("--trace-out")
    parser.add_argument("--diagnosis-out")
    parser.add_argument("--record-responses")
    parser.add_argument("--replay-from", "--replay", dest="replay_from")
    parser.add_argument("--prompt-version")
    parser.add_argument("--model")
    parser.add_argument("--base-url")
    parser.add_argument("--token-budget", type=int)
    parser.add_argument("--diagnosis-reserve-tokens", type=int)
    parser.add_argument("--max-tool-calls", type=int)
    parser.add_argument("--max-rounds", type=int)
    parser.add_argument("--max-wall-clock-seconds", type=int)
    parser.add_argument("--reasoning-effort")
    parser.add_argument("--seed", type=int)
    parser.add_argument("--temperature", type=float)
    parser.add_argument("--max-tokens", type=int)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        incident = _load_incident(args)
    except (PathAccessError, FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    overrides = {}
    for key in (
        "prompt_version",
        "model",
        "base_url",
        "token_budget",
        "diagnosis_reserve_tokens",
        "max_tool_calls",
        "max_rounds",
        "max_wall_clock_seconds",
        "reasoning_effort",
        "seed",
        "temperature",
        "max_tokens",
    ):
        value = getattr(args, key)
        if value is not None:
            overrides[key] = value
    settings = AgentSettings.from_env(**overrides)
    try:
        agent = IncidentAgent(
            settings=settings,
            trace_path=args.trace_out,
            replay_from=args.replay_from,
            record_responses_path=args.record_responses,
            bundle_dir=args.bundle_dir,
        )
    except (DatabasePreflightError, AgentError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    try:
        result = agent.run(incident)
    except DatabasePreflightError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    diagnosis_payload = result.diagnosis.model_dump(mode="json")
    if args.diagnosis_out:
        path = Path(args.diagnosis_out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(diagnosis_payload, indent=2, sort_keys=True), encoding="utf-8")
    else:
        print(json.dumps(diagnosis_payload, indent=2, sort_keys=True))
    metadata = diagnosis_payload.get("metadata") or {}
    error = metadata.get("error") if isinstance(metadata, dict) else None
    if error:
        message = error.get("message") if isinstance(error, dict) else str(error)
        error_type = str(error.get("type", "")).lower() if isinstance(error, dict) else ""
        if "quota" in error_type:
            print(f"ERROR: {message}", file=sys.stderr)
            return 3
        if "validation" in error_type:
            print(
                f"WARNING: invalid model output produced a labelled inconclusive diagnosis: {message}",
                file=sys.stderr,
            )
            return 0
        print(f"ERROR: {message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
