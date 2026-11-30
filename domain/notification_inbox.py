"""A reusable inbox snapshot; revisions are opaque repository values."""
from copy import deepcopy
from dataclasses import dataclass
import json
from typing import Any, Self

type NotificationRows = list[dict[str, Any]]


@dataclass(frozen=True)
class NotificationInboxSnapshot:
    revision: str
    _rows: NotificationRows
    expires_at: float
    payload_bytes: int

    @classmethod
    def capture(cls, revision: str, rows: NotificationRows, expires_at: float) -> Self:
        size = len(json.dumps(rows, default=str, ensure_ascii=False).encode())
        return cls(revision, deepcopy(rows), expires_at, size)

    def expired(self, now: float) -> bool:
        return now >= self.expires_at

    def copy_rows(self) -> NotificationRows:
        return deepcopy(self._rows)
