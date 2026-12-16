from collections import deque
from unittest import mock

import psycopg2

from backend.monitoring.monitor_collector import MonitorCollector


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

