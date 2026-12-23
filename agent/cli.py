import argparse
import json
import sys
from pathlib import Path

from agent.config import AgentSettings
from agent.state_machine import IncidentAgent


def _load_incident(args):
    if args.incident_file:
        return json.loads(Path(args.incident_file).read_text(encoding="utf-8"))
    if args.incident_json:
        return json.loads(args.incident_json)
    data = sys.stdin.read()
    if data.strip():
        return json.loads(data)
    raise SystemExit("an incident context is required via --incident-file, --incident-json, or stdin")


def build_parser():
    parser = argparse.ArgumentParser(description="Run the incident diagnosis state machine.")
    parser.add_argument("--incident-file")
    parser.add_argument("--incident-json")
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
    parser.add_argument("--reasoning-effort")
    parser.add_argument("--seed", type=int)
    parser.add_argument("--temperature", type=float)
    parser.add_argument("--max-tokens", type=int)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    incident = _load_incident(args)
    overrides = {}
    for key in (
        "prompt_version",
        "model",
        "base_url",
        "token_budget",
        "diagnosis_reserve_tokens",
        "max_tool_calls",
        "max_rounds",
        "reasoning_effort",
        "seed",
        "temperature",
        "max_tokens",
    ):
        value = getattr(args, key)
        if value is not None:
            overrides[key] = value
    settings = AgentSettings.from_env(**overrides)
    agent = IncidentAgent(
        settings=settings,
        trace_path=args.trace_out,
        replay_from=args.replay_from,
        record_responses_path=args.record_responses,
    )
    result = agent.run(incident)
    diagnosis_payload = result.diagnosis.model_dump(mode="json")
    if args.diagnosis_out:
        path = Path(args.diagnosis_out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(diagnosis_payload, indent=2, sort_keys=True), encoding="utf-8")
    else:
        print(json.dumps(diagnosis_payload, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
