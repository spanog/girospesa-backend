"""Application-owned composition; no mutable module cache or external service."""
from time import monotonic
from services.notification_inbox import NotificationInboxReader
from services.repositories import notifications_repository
from services.repositories.notification_inbox_cache import MemoryNotificationInboxCache

MAX_INBOX_ENTRIES = 64
MAX_INBOX_PAYLOAD_BYTES = 4 * 1024 * 1024
INBOX_TTL_SECONDS = 300


def build_notification_inbox() -> NotificationInboxReader:
    cache = MemoryNotificationInboxCache(monotonic, MAX_INBOX_ENTRIES,
                                         MAX_INBOX_PAYLOAD_BYTES, INBOX_TTL_SECONDS)
    return NotificationInboxReader(notifications_repository, cache)
