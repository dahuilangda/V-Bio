"""GPU 池调度：调度类先后、同类的用户轮转、设计保留卡。"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import gpu_manager  # noqa: E402
from backend.tests.fake_redis import FakeRedis  # noqa: E402
from backend.worker import task_support  # noqa: E402

POOL = gpu_manager.config.GPU_POOL_KEY
IN_USE = gpu_manager.config.GPU_IN_USE_HASH_KEY
WAITING = gpu_manager.config.GPU_WAITING_ZSET_KEY
WAITING_META = gpu_manager.config.GPU_WAITING_META_KEY
SERVED = gpu_manager.config.GPU_OWNER_SERVED_KEY
DESIGN_RUNS = gpu_manager.config.GPU_DESIGN_RUNS_KEY


@pytest.fixture()
def pool(monkeypatch) -> FakeRedis:
    fake = FakeRedis()
    fake.sadd(gpu_manager.config.GPU_VALID_SET_KEY, 0, 1, 2, 3)
    fake.rpush(POOL, 0, 1, 2, 3)
    monkeypatch.setattr(gpu_manager, "get_redis_client", lambda: fake)
    monkeypatch.setattr(gpu_manager, "_run_throttled_reconcile", lambda client, task_id, last: last)
    monkeypatch.setattr(gpu_manager.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(gpu_manager, "_gpu_admission_check", lambda gpu_id, task_id: (True, "stub"))
    return fake


def _waiter(task_id: str, schedule_class: str = "prediction", owner: str = "", joined_at: float | None = None):
    return gpu_manager.GpuWaiter(task_id=task_id, schedule_class=schedule_class, owner=owner,
                                 joined_at=time.time() if joined_at is None else joined_at)


def _serving(fake: FakeRedis, *owners: str) -> None:
    for owner in owners:
        fake.hset(SERVED, owner, time.time())


def _design_run_active(fake: FakeRedis, parent_id: str = "parent-1") -> None:
    fake.sadd(DESIGN_RUNS, parent_id)
    fake.setex(f"task_heartbeat:{parent_id}", 120, "alive")


def test_waiters_are_ranked_by_class_then_by_least_recently_served_owner(pool):
    _serving(pool, "user-a")
    early = _waiter("pred-a", owner="user-a", joined_at=time.time() - 60)
    late = _waiter("pred-b", owner="user-b", joined_at=time.time() - 5)
    for waiter in (early, late):
        gpu_manager.register_gpu_waiter(pool, waiter)

    assert gpu_manager._waiter_ahead(pool, early) == "pred-b"
    assert gpu_manager._waiter_ahead(pool, late) == ""

    design = _waiter("design-c", "design", "user-c", joined_at=time.time())
    gpu_manager.register_gpu_waiter(pool, design)
    assert gpu_manager._waiter_ahead(pool, late) == "design-c"
    assert gpu_manager._waiter_ahead(pool, design) == ""

    urgent = _waiter("high-d", "high", "user-d", joined_at=time.time() + 1)
    gpu_manager.register_gpu_waiter(pool, urgent)
    assert gpu_manager._waiter_ahead(pool, design) == "high-d"
    assert gpu_manager._waiter_ahead(pool, urgent) == ""


def test_one_owner_waits_in_arrival_order_and_unserved_owners_in_arrival_order(pool):
    first = _waiter("a-1", owner="user-a", joined_at=time.time() - 30)
    second = _waiter("a-2", owner="user-a", joined_at=time.time() - 20)
    other = _waiter("b-1", owner="user-b", joined_at=time.time() - 10)
    for waiter in (second, other, first):
        gpu_manager.register_gpu_waiter(pool, waiter)

    assert gpu_manager._waiter_ahead(pool, second) == "a-1"
    assert gpu_manager._waiter_ahead(pool, first) == ""
    assert gpu_manager._waiter_ahead(pool, other) in {"a-1", "a-2"}


def test_taking_a_gpu_makes_the_owner_the_most_recently_served(pool):
    pool.hset(SERVED, "user-b", 50.0)
    assert gpu_manager.acquire_gpu("t-1", schedule_class="prediction", owner="user-a") == 3
    assert float(pool.hget(SERVED, "user-a")) > 50.0

    a = _waiter("t-2", owner="user-a", joined_at=time.time() - 30)
    b = _waiter("t-3", owner="user-b", joined_at=time.time())
    gpu_manager.register_gpu_waiter(pool, a)
    gpu_manager.register_gpu_waiter(pool, b)
    assert gpu_manager._waiter_ahead(pool, a) == "t-3"
    assert gpu_manager._waiter_ahead(pool, b) == ""


def test_prediction_waiter_yields_until_the_design_waiter_is_gone(pool, monkeypatch):
    gpu_manager.register_gpu_waiter(pool, _waiter("design-1", "design", "user-b"))
    ahead_calls = []
    real_ahead = gpu_manager._waiter_ahead

    def _ahead_then_clear(client, waiter):
        ahead = real_ahead(client, waiter)
        ahead_calls.append(ahead)
        gpu_manager.unregister_gpu_waiter(client, "design-1")
        return ahead

    monkeypatch.setattr(gpu_manager, "_waiter_ahead", _ahead_then_clear)
    assert gpu_manager.acquire_gpu("pred-1", timeout=5, owner="user-a") == 3
    assert ahead_calls == ["design-1", "", ""]
    assert pool.hgetall(IN_USE) == {"3": "pred-1"}
    assert pool.zcard(WAITING) == 0 and pool.hkeys(WAITING_META) == []


def test_design_waiter_takes_the_gpu_ahead_of_a_registered_prediction_waiter(pool):
    gpu_manager.register_gpu_waiter(pool, _waiter("pred-1", "prediction", "user-b"))
    assert gpu_manager.acquire_gpu("cand-1", timeout=5, schedule_class="design", owner="user-a") == 3


def test_prediction_leaves_the_last_gpu_to_design(pool):
    pool.delete(POOL)
    pool.rpush(POOL, 3)
    _design_run_active(pool)

    with pytest.raises(TimeoutError):
        gpu_manager.acquire_gpu("pred-1", timeout=1, schedule_class="prediction", owner="user-a")
    assert pool.lrange(POOL, 0, -1) == ["3"]
    assert pool.hgetall(IN_USE) == {}

    assert gpu_manager.acquire_gpu("cand-1", timeout=5, schedule_class="design", owner="user-b") == 3


def test_predictions_fill_every_gpu_but_the_last_while_a_design_run_is_active(pool):
    _design_run_active(pool)
    assert gpu_manager.acquire_gpu("pred-1", timeout=5, owner="user-a") == 3
    assert gpu_manager.acquire_gpu("pred-2", timeout=5, owner="user-b") == 2
    assert gpu_manager.acquire_gpu("pred-3", timeout=5, owner="user-c") == 1
    with pytest.raises(TimeoutError):
        gpu_manager.acquire_gpu("pred-9", timeout=1, owner="user-d")
    assert pool.lrange(POOL, 0, -1) == ["0"]


def test_a_high_class_task_may_take_the_last_gpu(pool):
    pool.delete(POOL)
    pool.rpush(POOL, 3)
    _design_run_active(pool)
    assert gpu_manager.acquire_gpu("urgent-1", timeout=5, schedule_class="high", owner="user-a") == 3


def test_the_gpu_is_given_back_when_the_pool_empties_while_it_was_being_taken(pool, monkeypatch):
    pool.delete(POOL)
    pool.rpush(POOL, 3)
    _design_run_active(pool)
    reasons = iter([""])

    def _reason(client, waiter, free_after_take):
        return next(reasons, "design_reserve")

    monkeypatch.setattr(gpu_manager, "_yield_reason", _reason)

    with pytest.raises(TimeoutError):
        gpu_manager.acquire_gpu("pred-1", timeout=1, schedule_class="prediction", owner="user-a")
    assert pool.lrange(POOL, 0, -1) == ["3"]
    assert pool.hgetall(IN_USE) == {}


def test_the_reserve_ends_with_the_design_run(pool):
    pool.delete(POOL)
    pool.rpush(POOL, 3)
    pool.sadd(DESIGN_RUNS, "parent-1")
    assert gpu_manager.design_demand_active(pool) is False
    assert pool.smembers(DESIGN_RUNS) == set()
    assert gpu_manager.acquire_gpu("pred-1", timeout=5, owner="user-a") == 3


def test_a_single_gpu_pool_is_never_reserved(pool):
    pool.delete(POOL)
    pool.sadd(gpu_manager.config.GPU_VALID_SET_KEY, 0)
    for gpu in (1, 2, 3):
        pool.srem(gpu_manager.config.GPU_VALID_SET_KEY, gpu)
    pool.delete(POOL)
    pool.rpush(POOL, 0)
    _design_run_active(pool)
    assert gpu_manager.acquire_gpu("pred-1", timeout=5, owner="user-a") == 0


def test_gpu_waiters_present_filters_by_class_and_exclusion(pool):
    for task_id, schedule_class in (("a", "design"), ("b", "prediction")):
        gpu_manager.register_gpu_waiter(pool, _waiter(task_id, schedule_class))
    assert gpu_manager.gpu_waiters_present(pool) is True
    assert gpu_manager.gpu_waiters_present(pool, schedule_class="design") is True
    assert gpu_manager.gpu_waiters_present(pool, schedule_class="high") is False
    assert gpu_manager.gpu_waiters_present(pool, schedule_class="design", exclude="a") is False
    pool.zrem(WAITING, "a", "b")
    assert gpu_manager.gpu_waiters_present(pool) is False


def test_stale_waiter_metadata_is_pruned(pool):
    pool.zadd(WAITING, {"live": time.time(), "dead": time.time() - 3600})
    pool.hset(WAITING_META, "live", "{}")
    pool.hset(WAITING_META, "dead", "{}")
    pool.hset(WAITING_META, "orphan", "{}")
    gpu_manager._prune_stale_waiters(pool, WAITING)
    gpu_manager._prune_stale_waiter_meta(pool)
    assert pool.zcard(WAITING) == 1 and pool.hkeys(WAITING_META) == ["live"]


def test_cancel_check_aborts_the_wait(pool):
    calls = {"n": 0}

    def _cancel_after_two() -> None:
        calls["n"] += 1
        if calls["n"] >= 2:
            raise RuntimeError("任务已取消 (task_cancelled:abcd1234), 中止 GPU 等待")

    pool.delete(POOL)
    with pytest.raises(RuntimeError, match="中止 GPU 等待"):
        gpu_manager.acquire_gpu("cand-1", cancel_check=_cancel_after_two)
    assert calls["n"] == 2
    assert pool.zcard(WAITING) == 0 and pool.hkeys(WAITING_META) == []


def test_cancel_check_runs_before_taking_a_gpu(pool):
    def _cancel() -> None:
        raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        gpu_manager.acquire_gpu("cand-2", cancel_check=_cancel)
    assert pool.hgetall(IN_USE) == {}


def _running_task(routing_key: str, headers: dict | None):
    return SimpleNamespace(request=SimpleNamespace(
        id="task-1", delivery_info={"routing_key": routing_key}, headers=headers or {}))


def test_task_schedule_reads_the_class_and_the_owner_from_the_message():
    schedule = task_support.task_schedule(
        _running_task("cap.protenix.default", {"vbio_class": "design", "vbio_owner": "user-a"}))
    assert (schedule.capability, schedule.priority, schedule.schedule_class, schedule.owner) == (
        "protenix", "default", "design", "user-a")


def test_task_schedule_derives_the_class_from_the_queue_when_the_message_carries_none():
    assert task_support.task_schedule(_running_task("cap.rfd4.high", None)).schedule_class == "high"
    assert task_support.task_schedule(_running_task("cap.rfd4.default", None)).schedule_class == "design"
    assert task_support.task_schedule(_running_task("cap.boltz2.default", None)).schedule_class == "prediction"
    assert task_support.task_schedule(_running_task("", None)).schedule_class == "prediction"


def test_lease_for_a_task_carries_its_class_and_owner(monkeypatch):
    leased = {}
    monkeypatch.setattr(task_support, "acquire_gpu", lambda **kwargs: leased.update(kwargs) or 1)
    task = _running_task("cap.protenix.default", {"vbio_class": "design", "vbio_owner": "user-a"})
    assert task_support.acquire_gpu_for_task(task, task_id="task-1", timeout=30) == 1
    assert (leased["task_id"], leased["schedule_class"], leased["owner"], leased["timeout"]) == (
        "task-1", "design", "user-a", 30)
