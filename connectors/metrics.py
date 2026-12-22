import json

from connectors.base import Connector, ConnectorUnavailable
from connectors.db import db_is_available, execute_readonly_query, placeholder_for_context
from safety.paths import read_text_readonly


class MetricsConnector(Connector):
    name = "metrics"
    description = "Inspect monitor signals and delivery summary metrics."
    argument_schema = {
        "type": "object",
        "properties": {
            "metric": {"type": "string"},
            "signal_name": {"type": "string"},
            "carrier": {"type": "string"},
            "service_level": {"type": "string"},
            "summary_date": {"type": "string"},
            "since": {"type": "string"},
            "until": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            "source": {
                "type": "string",
                "enum": ["auto", "signals", "summary", "file"],
            },
            "path": {"type": "string"},
        },
        "additionalProperties": False,
    }

    def normalize_arguments(self, arguments):
        if "metric" in arguments and "signal_name" not in arguments:
            arguments["signal_name"] = arguments.pop("metric")
        return arguments

    def _run(self, arguments):
        source = arguments.get("source", "auto")
        limit = int(arguments.get("limit", 100))
        if arguments.get("path"):
            return self._read_file(arguments, limit)
        if source in ("auto", "signals") and db_is_available(self.context):
            try:
                return self._read_signals_db(arguments, limit)
            except ConnectorUnavailable as exc:
                if source == "signals":
                    return {"source": "signals", "available": False, "reason": str(exc), "records": []}
            except Exception as exc:
                if source == "signals":
                    return {
                        "source": "signals",
                        "available": False,
                        "reason": type(exc).__name__,
                        "records": [],
                    }
        if source == "summary" and db_is_available(self.context):
            try:
                return self._read_summary_db(arguments, limit)
            except ConnectorUnavailable as exc:
                return {"source": "summary", "available": False, "reason": str(exc), "records": []}
            except Exception as exc:
                return {
                    "source": "summary",
                    "available": False,
                    "reason": type(exc).__name__,
                    "records": [],
                }
        return self._read_file(arguments, limit)

    def _read_signals_db(self, arguments, limit):
        ph = placeholder_for_context(self.context)
        clauses = []
        params = []
        if arguments.get("signal_name") is not None:
            clauses.append(f"metric_name = {ph}")
            params.append(arguments["signal_name"])
        for column in ("carrier", "service_level", "summary_date"):
            if arguments.get(column) is not None:
                clauses.append(f"{column} = {ph}")
                params.append(arguments[column])
        if arguments.get("since") is not None:
            clauses.append(f"emitted_at >= {ph}")
            params.append(arguments["since"])
        if arguments.get("until") is not None:
            clauses.append(f"emitted_at <= {ph}")
            params.append(arguments["until"])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            "SELECT signal_id, run_id, emitted_at, metric_name, service, summary_date, "
            "carrier, service_level, value, baseline_median, z_score, threshold, severity, signal "
            f"FROM ops.monitor_signals {where} ORDER BY emitted_at DESC, signal_id DESC"
        )
        result = execute_readonly_query(
            self.context, sql, params=params, max_rows=limit
        )
        records = [dict(zip(result["columns"], row)) for row in result["rows"]]
        return {
            "source": "signals",
            "available": True,
            "records": records,
            "row_count": result["row_count"],
            "truncated": result["truncated"],
        }

    def _read_summary_db(self, arguments, limit):
        ph = placeholder_for_context(self.context)
        clauses = []
        params = []
        for column in ("carrier", "service_level", "summary_date"):
            if arguments.get(column) is not None:
                clauses.append(f"{column} = {ph}")
                params.append(arguments[column])
        if arguments.get("since") is not None:
            clauses.append(f"summary_date >= {ph}")
            params.append(arguments["since"])
        if arguments.get("until") is not None:
            clauses.append(f"summary_date <= {ph}")
            params.append(arguments["until"])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            "SELECT summary_date, carrier, service_level, total_shipments, delivered_count, "
            "on_time_count, delayed_count, exception_count, exception_rate, on_time_rate, "
            "avg_delivery_hours, p90_delivery_hours "
            f"FROM marts.daily_delivery_summary {where} "
            "ORDER BY summary_date DESC, carrier, service_level"
        )
        result = execute_readonly_query(
            self.context, sql, params=params, max_rows=limit
        )
        records = [dict(zip(result["columns"], row)) for row in result["rows"]]
        return {
            "source": "summary",
            "available": True,
            "records": records,
            "row_count": result["row_count"],
            "truncated": result["truncated"],
        }

    def _read_file(self, arguments, limit):
        if arguments.get("path"):
            target = self._artifacts_path(arguments["path"])
        else:
            target = self._artifacts_path("signals.jsonl", allow_missing=True)
        if not target.is_file():
            return {"source": "file", "available": False, "records": []}
        text, truncated = read_text_readonly(target, max_bytes=262144)
        records = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                record = {"raw": line}
            if arguments.get("signal_name") and record.get("name") != arguments["signal_name"]:
                continue
            labels = record.get("labels") or {}
            if arguments.get("carrier") and labels.get("carrier") != arguments["carrier"]:
                continue
            if (
                arguments.get("service_level")
                and labels.get("service_level") != arguments["service_level"]
            ):
                continue
            if (
                arguments.get("summary_date")
                and labels.get("summary_date") != arguments["summary_date"]
            ):
                continue
            records.append(record)
            if len(records) >= limit:
                break
        return {
            "source": "file",
            "available": True,
            "records": records,
            "row_count": len(records),
            "truncated": truncated or len(records) >= limit,
        }
