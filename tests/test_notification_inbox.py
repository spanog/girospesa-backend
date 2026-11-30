"""Backend-only cache contract: unchanged polls, isolation, freshness and bounds."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock
import pytest
from services.notification_inbox import NotificationInboxReader
from services.repositories.notification_inbox_cache import MemoryNotificationInboxCache


@pytest.fixture
def setup():
    clock = Mock(return_value=0.0)
    cache = MemoryNotificationInboxCache(clock, 2, 4096, 300)
    repository = Mock()
    repository.notification_revision.return_value = 'revision-1'
    repository.list_notifications.return_value = [{'id': 'one', 'data': {'kind': 'flyer'}}]
    return repository, cache, clock, NotificationInboxReader(repository, cache)


def test_unchanged_polls_only_transfer_full_history_once(setup):
    repository, _, _, reader = setup
    first = reader.read('owner')
    for _ in range(10):
        assert reader.read('owner') == first
    assert repository.notification_revision.call_count == 11
    repository.list_notifications.assert_called_once_with('owner')


def test_revisions_detect_changes_and_do_not_reuse_old_payload(setup):
    repository, _, _, reader = setup
    reader.read('owner')
    repository.notification_revision.return_value = 'revision-2'
    repository.list_notifications.return_value = []
    assert reader.read('owner') == []
    assert reader.read('owner') == []
    assert repository.list_notifications.call_count == 2


def test_users_with_identical_revisions_never_share_data(setup):
    repository, _, _, reader = setup
    repository.list_notifications.side_effect = lambda user: [{'id': user}]
    assert reader.read('owner') == [{'id': 'owner'}]
    assert reader.read('other') == [{'id': 'other'}]
    assert reader.read('owner') == [{'id': 'owner'}]
    assert repository.list_notifications.call_count == 2


def test_cached_nested_data_is_not_mutated_by_callers(setup):
    _, _, _, reader = setup
    first = reader.read('owner')
    first[0]['data']['kind'] = 'changed'
    second = reader.read('owner')
    second[0]['data']['kind'] = 'also changed'
    assert reader.read('owner')[0]['data']['kind'] == 'flyer'


def test_expiration_refreshes_even_when_revision_is_unchanged(setup):
    repository, _, clock, reader = setup
    reader.read('owner')
    clock.return_value = 300
    reader.read('owner')
    assert repository.list_notifications.call_count == 2


def test_lru_entry_limit_evicts_least_recent_user(setup):
    repository, _, _, reader = setup
    for user in ('one', 'two', 'one', 'three', 'one', 'two'):
        reader.read(user)
    assert repository.list_notifications.call_count == 4


def test_payload_budget_evicts_and_oversized_inbox_is_returned_uncached():
    repository = Mock()
    repository.notification_revision.return_value = 'same'
    repository.list_notifications.side_effect = lambda user: [{'id': user, 'body': 'x' * 50}]
    cache = MemoryNotificationInboxCache(lambda: 0, 10, 100, 300)
    reader = NotificationInboxReader(repository, cache)
    for user in ('one', 'two', 'one'):
        assert reader.read(user)[0]['id'] == user
    assert repository.list_notifications.call_count == 3
    repository.list_notifications.side_effect = lambda _: [{'body': 'x' * 500}]
    assert len(reader.read('large')[0]['body']) == 500
    reader.read('large')
    assert repository.list_notifications.call_count == 5


def test_missing_revision_falls_back_without_serving_old_cache(setup):
    repository, _, _, reader = setup
    reader.read('owner')
    repository.notification_revision.return_value = None
    repository.list_notifications.return_value = [{'id': 'new'}]
    assert reader.read('owner') == [{'id': 'new'}]
    assert reader.read('owner') == [{'id': 'new'}]
    assert repository.list_notifications.call_count == 3


def test_database_revision_failure_never_serves_stale_cached_data(setup):
    repository, _, _, reader = setup
    reader.read('owner')
    repository.notification_revision.side_effect = ConnectionError('offline')
    with pytest.raises(ConnectionError):
        reader.read('owner')
    repository.list_notifications.assert_called_once()


def test_concurrent_first_requests_share_one_full_read(setup):
    repository, _, _, reader = setup
    entered, release = Event(), Event()
    def load(_):
        entered.set()
        assert release.wait(2)
        return [{'id': 'one'}]
    repository.list_notifications.side_effect = load
    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(reader.read, 'owner')
        assert entered.wait(2)
        second = executor.submit(reader.read, 'owner')
        release.set()
        assert first.result(timeout=2) == second.result(timeout=2) == [{'id': 'one'}]
    repository.list_notifications.assert_called_once()
