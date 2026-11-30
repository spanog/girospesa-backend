"""Read current inboxes without repeatedly transferring unchanged history."""
from threading import Lock
from typing import Protocol
from domain.notification_inbox import NotificationRows

_LOCK_STRIPES = 16


class NotificationInboxRepository(Protocol):
    def notification_revision(self, user_id: str) -> str | None: ...
    def list_notifications(self, user_id: str) -> NotificationRows: ...


class NotificationInboxCache(Protocol):
    def get(self, user_id: str, revision: str) -> NotificationRows | None: ...
    def put(self, user_id: str, revision: str, rows: NotificationRows) -> None: ...


class NotificationInboxReader:
    def __init__(self, repository: NotificationInboxRepository, cache: NotificationInboxCache) -> None:
        self._repository, self._cache = repository, cache
        self._locks = [Lock() for _ in range(_LOCK_STRIPES)]

    def read(self, user_id: str) -> NotificationRows:
        # Coalesce concurrent polls without an unbounded dictionary of user locks.
        with self._locks[hash(user_id) % _LOCK_STRIPES]:
            revision = self._repository.notification_revision(user_id)
            if revision is None:
                return self._repository.list_notifications(user_id)
            cached = self._cache.get(user_id, revision)
            if cached is not None:
                return cached
            rows = self._repository.list_notifications(user_id)
            self._cache.put(user_id, revision, rows)
            return rows
