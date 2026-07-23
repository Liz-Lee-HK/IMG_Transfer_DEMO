"""Bounded metadata-only audit log."""

from __future__ import annotations

from collections import deque
from dataclasses import asdict
from datetime import UTC, datetime
from threading import Lock
from typing import Any

from .types import AuditEntry


class AuditLog:
    def __init__(self, max_entries: int = 500) -> None:
        self._entries: deque[AuditEntry] = deque(maxlen=max_entries)
        self._lock = Lock()

    def record(
        self,
        *,
        phase: str,
        action: str,
        server_name: str | None = None,
        tool_name: str | None = None,
        refs: list[str] | tuple[str, ...] = (),
        bytes_count: int = 0,
        error_code: str | None = None,
    ) -> None:
        entry = AuditEntry(
            timestamp=datetime.now(UTC).isoformat(),
            phase=phase,
            action=action,
            server_name=server_name,
            tool_name=tool_name,
            refs=tuple(refs),
            bytes_count=bytes_count,
            error_code=error_code,
        )
        with self._lock:
            self._entries.append(entry)

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return [asdict(entry) for entry in self._entries]

