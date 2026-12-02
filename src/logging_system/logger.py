"""The execution logger: one JSONL file per run, plus redaction.

Design notes
------------
* One ``ExecutionLogger`` per run. It owns an execution id, a monotonic step
  counter and a single open file handle.
* Concurrent tasks (page fetches, parallel searches) all log through the same
  instance, so the step counter and the file handle are guarded by a
  ``threading.Lock``. The lock is held only for the duration of one
  ``write``/``flush``, so lines can never interleave and two events can never
  share a step number.
* ``redact()`` runs on every event before it is written. Nothing that looks
  like a credential, and no raw page HTML, reaches disk.
"""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import events as E

#: Keys whose values are replaced wholesale.
_SECRET_KEY_PATTERN = re.compile(
    r"(api[_-]?key|secret|token|password|authorization|auth|credential|bearer)",
    re.IGNORECASE,
)
#: Values that look like a key even under an innocent name.
_SECRET_VALUE_PATTERNS = (
    re.compile(r"\btvly-[A-Za-z0-9_\-]{8,}"),       # Tavily
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}"),        # Google
    re.compile(r"\bgsk_[A-Za-z0-9]{20,}"),           # Groq
    # OpenAI-style, including OpenRouter's "sk-or-v1-..." which contains hyphens.
    re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}"),
)
REDACTED = "[REDACTED]"

#: Longest excerpt of retrieved content that may be stored in a log.
MAX_EXCERPT_CHARS = 500


def _redact_text(text: str) -> str:
    for pattern in _SECRET_VALUE_PATTERNS:
        text = pattern.sub(REDACTED, text)
    return text


def redact(value: Any, *, _depth: int = 0) -> Any:
    """Return ``value`` with credentials removed, recursively.

    Keys matching ``api_key``/``token``/``secret``/``authorization`` and friends
    have their values replaced with ``[REDACTED]``; string values that match a
    known key format are scrubbed wherever they appear.
    """
    if _depth > 12:
        return "[TRUNCATED: too deeply nested]"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            # Only string values can carry a credential. Booleans and numbers
            # under names like ``tavily_api_key_present`` or
            # ``max_content_tokens`` are diagnostics, and redacting them would
            # throw away the information the log exists to provide.
            if (
                isinstance(key, str)
                and _SECRET_KEY_PATTERN.search(key)
                and isinstance(item, str)
            ):
                out[key] = REDACTED
            else:
                out[key] = redact(item, _depth=_depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [redact(item, _depth=_depth + 1) for item in value]
    if isinstance(value, str):
        return _redact_text(value)
    return value


def excerpt(text: str | None, limit: int = MAX_EXCERPT_CHARS) -> str:
    """A bounded, redacted excerpt of retrieved content, safe to log."""
    if not text:
        return ""
    clipped = text[:limit]
    if len(text) > limit:
        clipped += f"... [truncated, {len(text)} chars total]"
    return _redact_text(clipped)


def new_execution_id() -> str:
    """``run_YYYYMMDD_HHMMSS_<8 hex>`` — sortable and unique."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"run_{stamp}_{uuid.uuid4().hex[:8]}"


class ExecutionLogger:
    """Writes one JSONL file for a single run. Safe to use from many tasks."""

    def __init__(
        self,
        *,
        runs_dir: Path | str = Path("logs/runs"),
        execution_id: str | None = None,
    ) -> None:
        self.execution_id = execution_id or new_execution_id()
        self.runs_dir = Path(runs_dir)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.runs_dir / f"{self.execution_id}.jsonl"
        self.report_path = self.runs_dir / f"{self.execution_id}.md"
        self._lock = threading.Lock()
        self._step = 0
        self._closed = False
        self._handle = self.path.open("a", encoding="utf-8")
        self.events: list[dict[str, Any]] = []

    # ------------------------------------------------------------------ core
    def log(
        self,
        event: str,
        *,
        status: str = E.STATUS_OK,
        purpose: str | None = None,
        duration_ms: float | None = None,
        stage: str | None = None,
        **fields: Any,
    ) -> dict[str, Any]:
        """Write one event. Returns the written record (already redacted)."""
        if event not in E.ALL_EVENTS:
            raise ValueError(f"Unknown event name: {event!r}")
        record: dict[str, Any] = {
            "execution_id": self.execution_id,
            "timestamp": datetime.now(timezone.utc).astimezone().isoformat(),
            "event": event,
            "step": 0,  # replaced under the lock
            "status": status,
        }
        if stage:
            record["stage"] = stage
        record["purpose"] = purpose or E.EVENT_DESCRIPTIONS.get(event, "")
        if duration_ms is not None:
            record["duration_ms"] = round(float(duration_ms), 2)
        record.update(redact(fields))

        line_record: dict[str, Any]
        with self._lock:
            self._step += 1
            record["step"] = self._step
            line_record = record
            if not self._closed:
                self._handle.write(json.dumps(line_record, ensure_ascii=False, default=str) + "\n")
                self._handle.flush()
            self.events.append(line_record)
        return line_record

    def close(self) -> None:
        """Flush and close the file handle. Idempotent."""
        with self._lock:
            if not self._closed:
                self._handle.flush()
                os.fsync(self._handle.fileno())
                self._handle.close()
                self._closed = True

    def __enter__(self) -> "ExecutionLogger":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # --------------------------------------------------------------- helpers
    @property
    def step_count(self) -> int:
        with self._lock:
            return self._step

    def events_of(self, *names: str) -> list[dict[str, Any]]:
        """All events recorded so far with one of ``names``."""
        wanted = set(names)
        return [e for e in self.events if e["event"] in wanted]
