import time
from typing import Any

from app.db import db_session, insert_audit_run


class AuditRecorder:
    """Writes exactly one audit_runs row per service command."""

    def __init__(self, action: str, input_data: Any) -> None:
        self.action = action
        self.input_data = input_data
        self.started = time.perf_counter()
        self.done = False

    def write(self, status: str, output: Any = None, error: str | None = None) -> None:
        if self.done:
            return
        self.done = True
        with db_session() as conn:
            insert_audit_run(
                conn,
                action=self.action,
                input_data=self.input_data,
                output_data=output,
                status=status,
                error=error,
                duration_ms=int((time.perf_counter() - self.started) * 1000),
            )
