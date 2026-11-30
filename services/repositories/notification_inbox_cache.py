"""Bounded, process-local cache; every reuse still requires a fresh DB revision."""
from collections import OrderedDict
from collections.abc import Callable
from threading import RLock
from domain.notification_inbox import NotificationInboxSnapshot, NotificationRows


class MemoryNotificationInboxCache:
    def __init__(self, clock: Callable[[], float], max_entries: int,
                 max_payload_bytes: int, ttl_seconds: float) -> None:
        self._clock, self._max_entries = clock, max_entries
        self._max_bytes, self._ttl = max_payload_bytes, ttl_seconds
        self._entries: OrderedDict[str, NotificationInboxSnapshot] = OrderedDict()
        self._bytes, self._lock = 0, RLock()

    def get(self, user_id: str, revision: str) -> NotificationRows | None:
        with self._lock:
            self._prune()
            snapshot = self._entries.get(user_id)
            if snapshot is None:
                return None
            if snapshot.revision != revision:
                self._remove(user_id)
                return None
            self._entries.move_to_end(user_id)
            return snapshot.copy_rows()

    def put(self, user_id: str, revision: str, rows: NotificationRows) -> None:
        snapshot = NotificationInboxSnapshot.capture(revision, rows, self._clock() + self._ttl)
        with self._lock:
            self._prune()
            self._remove(user_id)
            if snapshot.payload_bytes > self._max_bytes:
                return
            self._entries[user_id] = snapshot
            self._bytes += snapshot.payload_bytes
            while len(self._entries) > self._max_entries or self._bytes > self._max_bytes:
                self._remove(next(iter(self._entries)))

    def _remove(self, user_id: str) -> None:
        removed = self._entries.pop(user_id, None)
        if removed is not None:
            self._bytes -= removed.payload_bytes

    def _prune(self) -> None:
        now = self._clock()
        for user_id, snapshot in list(self._entries.items()):
            if snapshot.expired(now):
                self._remove(user_id)
