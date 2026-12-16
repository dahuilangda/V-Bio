from collections import deque
from unittest import mock

import psycopg2
import pytest

from backend.monitoring.monitor_collector import MonitorCollector
from backend.monitoring.monitor_store import MonitorStore


def _collector(store):
    collector = MonitorCollector.__new__(MonitorCollector)
    collector.store, collector.redis = store, mock.Mock()
    collector.stream_key, collector.group = "stream", "group"
    collector._retry = deque()
    return collector


def test_an_entry_that_fails_to_store_stays_queued_and_is_applied_later():
    store = mock.Mock()
    store.apply_event.side_effect = [psycopg2.OperationalError("server closed the connection"), None]
    collector = _collector(store)
    collector._retry.append(("1-0", {b"payload": b'{"event": "worker_heartbeat"}'}, 0))

    assert collector._drain_retries() is True
    assert [(entry[0], entry[2]) for entry in collector._retry] == [("1-0", 1)]
    assert collector._drain_retries() is False
    assert not collector._retry
    collector.redis.xack.assert_called_once_with("stream", "group", "1-0")


def test_an_undecodable_entry_is_dropped_and_acknowledged():
    store = mock.Mock()
    collector = _collector(store)
    collector._retry.append(("2-0", {b"payload": b"not json"}, 0))
    collector._retry.append(("3-0", {b"payload": b"[1, 2]"}, 0))

    assert collector._drain_retries() is False
    assert not collector._retry
    assert [call.args[2] for call in collector.redis.xack.call_args_list] == ["2-0", "3-0"]
    store.apply_event.assert_not_called()


class Pool:
    def __init__(self, connection):
        self.connection = connection
        self.returned = []

    def getconn(self):
        return self.connection

    def putconn(self, connection, close=False):
        self.returned.append(close)


def _store(connection, error):
    connection.cursor.return_value.__enter__.return_value.execute.side_effect = [None, None, error]
    store = MonitorStore.__new__(MonitorStore)
    store._pool = Pool(connection)
    return store


def test_a_broken_connection_is_closed_instead_of_returned_to_the_pool():
    connection = mock.MagicMock()
    connection.closed = 2
    store = _store(connection, psycopg2.OperationalError("server closed the connection unexpectedly"))
    with pytest.raises(psycopg2.OperationalError):
        with store._transaction() as cursor:
            cursor.execute("select 1")
    connection.rollback.assert_not_called()
    assert store._pool.returned == [True]


def test_a_failed_query_on_a_live_connection_rolls_back_and_reuses_it():
    connection = mock.MagicMock()
    connection.closed = 0
    store = _store(connection, psycopg2.errors.UniqueViolation("duplicate key"))
    with pytest.raises(psycopg2.errors.UniqueViolation):
        with store._transaction() as cursor:
            cursor.execute("insert 1")
    connection.rollback.assert_called_once()
    assert store._pool.returned == [False]


def test_a_successful_transaction_commits_and_returns_the_connection():
    connection = mock.MagicMock()
    connection.closed = 0
    connection.cursor.return_value.__enter__.return_value.execute.side_effect = [None, None, None]
    store = MonitorStore.__new__(MonitorStore)
    store._pool = Pool(connection)
    with store._transaction() as cursor:
        cursor.execute("select 1")
    connection.commit.assert_called_once()
    connection.rollback.assert_not_called()
    assert store._pool.returned == [False]
