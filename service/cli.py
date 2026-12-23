import argparse
import json
import sys
import tempfile
from pathlib import Path

from agent.cli import main as agent_main
from service.signals import parse_signal_payload


SIGNAL_FLAGS = ("--signal-file", "--signal-json", "--print-incident")


def _has_signal_flag(argv):
    for arg in argv:
        if arg in SIGNAL_FLAGS or any(arg.startswith(flag + "=") for flag in SIGNAL_FLAGS):
            return True
    return False


def _read_payload(args):
    if args.signal_file:
        return Path(args.signal_file).read_text(encoding="utf-8")
    if args.signal_json is not None:
        return args.signal_json
    data = sys.stdin.read()
    if data.strip():
        return data
    raise SystemExit(
        "a Signal JSON payload is required via --signal-file, --signal-json, or stdin"
    )


def build_parser():
    parser = argparse.ArgumentParser(
        description=(
            "Run the incident agent from any Signal JSON (single object, list, or JSONL). "
            "Additional agent CLI options such as --bundle-dir, --diagnosis-out, --trace-out, "
            "--replay-from and --model are passed through."
        )
    )
    parser.add_argument("--signal-file", help="Path to a Signal JSON or JSONL file.")
    parser.add_argument("--signal-json", help="Signal JSON passed inline.")
    parser.add_argument("--window-start", help="Optional incident window start (UTC).")
    parser.add_argument("--window-end", help="Optional incident window end (UTC).")
    parser.add_argument(
        "--print-incident",
        action="store_true",
        help="Print the derived incident context and exit without running the agent.",
    )
    return parser


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and not _has_signal_flag(argv):
        if any(
            arg in ("--incident-file", "--bundle-dir", "--help", "-h")
            or arg.startswith(("--incident-file=", "--bundle-dir="))
            for arg in argv
        ):
            return agent_main(argv)
    if not argv and sys.stdin.isatty():
        build_parser().print_help()
        return 0
    parser = build_parser()
    args, passthrough = parser.parse_known_args(argv)
    payload = _read_payload(args)
    window = None
    if args.window_start or args.window_end:
        window = {"start": args.window_start, "end": args.window_end}
    try:
        incident = parse_signal_payload(payload, window=window)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.print_incident:
        print(json.dumps(incident, indent=2, sort_keys=True, default=str))
        return 0
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", suffix=".json", encoding="utf-8", delete=False, prefix="signal-incident-"
        ) as handle:
            json.dump(incident, handle, indent=2, sort_keys=True, default=str)
            tmp_path = handle.name
        return agent_main(["--incident-file", tmp_path, *passthrough])
    finally:
        if tmp_path:
            try:
                Path(tmp_path).unlink()
            except OSError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
