import json
import sys

from psycopg.types.json import Jsonb

from common.masking import redact_object, redact_text
from app.util import iso_z, utc_now


class JsonLogger:
    def __init__(self, service, run_id, secrets=None, stream=None, level="INFO"):
        self.service = service
        self.run_id = run_id
        self.secrets = secrets or []
        self.stream = stream or sys.stdout
        self.level = level.upper()
        self.records = []

    def _should_log(self, level):
        order = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40}
        return order.get(level.upper(), 20) >= order.get(self.level, 20)

    def log(self, level, event, message="", context=None):
        level = level.upper()
        if not self._should_log(level):
            return
        record = {
            "ts": iso_z(),
            "level": level,
            "service": self.service,
            "run_id": self.run_id,
            "event": event,
            "message": redact_text(message, self.secrets),
            "context": redact_object(context or {}, self.secrets),
        }
        self.records.append(record)
        self.stream.write(json.dumps(record, default=str, sort_keys=True) + "\n")
        self.stream.flush()

    def debug(self, event, message="", context=None):
        self.log("DEBUG", event, message, context)

    def info(self, event, message="", context=None):
        self.log("INFO", event, message, context)

    def warning(self, event, message="", context=None):
        self.log("WARNING", event, message, context)

    def error(self, event, message="", context=None):
        self.log("ERROR", event, message, context)

    def persist(self, conn):
        if not self.records:
            return
        rows = []
        for record in self.records:
            rows.append(
                (
                    self.run_id,
                    record["ts"],
                    record["level"],
                    record["service"],
                    record["event"],
                    record["message"],
                    Jsonb(record["context"]),
                )
            )
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO ops.pipeline_logs (run_id, ts, level, service, event, message, context)
                VALUES (%s, %s::timestamptz, %s, %s, %s, %s, %s)
                """,
                rows,
            )
        conn.commit()
