import json
import redis
from backend.core import config
from backend.scheduling.capability_router import SCHEDULE_CLASSES, normalize_schedule_class
import logging
import math
import re
import threading
import time
import os
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from typing import Any

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

try:
    REDIS_CONNECTION_POOL = redis.ConnectionPool.from_url(
        config.REDIS_URL, decode_responses=True,
        retry_on_timeout=True, health_check_interval=30,
        socket_keepalive=True,
    )
except Exception as e:
    logger.critical(f"无法创建 Redis 连接池，请检查 Redis 服务及配置: {e}")
    raise

def get_redis_client():
    """从共享连接池返回一个 Redis 客户端。"""
    return redis.Redis(connection_pool=REDIS_CONNECTION_POOL)


_DOCKER_SMI_IMAGE_CANDIDATES = ("ubuntu:22.04", "ubuntu:24.04", "debian:bookworm-slim")
_DOCKER_SMI_PROBE_STATE: dict = {"image": None, "disabled": False}


def _nvidia_smi_query_via_docker(gpu_id: int, query: str) -> str | None:
    if _DOCKER_SMI_PROBE_STATE["disabled"] or not shutil.which("docker"):
        return None
    candidates = (
        [_DOCKER_SMI_PROBE_STATE["image"]]
        if _DOCKER_SMI_PROBE_STATE["image"]
        else list(_DOCKER_SMI_IMAGE_CANDIDATES)
    )
    for image in candidates:
        try:
            proc = subprocess.run(
                [
                    "docker", "run", "--rm", "--pull=never", "--network", "none",
                    f"--gpus=device={int(gpu_id)}",
                    "--entrypoint", "nvidia-smi", image,
                    query, "--format=csv,noheader,nounits",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
                check=False,
            )
        except Exception as exc:
            logger.warning("docker nvidia-smi 探针执行失败 (GPU %s, %s): %s", gpu_id, image, exc)
            continue
        if proc.returncode == 0:
            _DOCKER_SMI_PROBE_STATE["image"] = image
            return proc.stdout
        logger.debug(
            "docker nvidia-smi 探针未成功 (GPU %s, %s): %s",
            gpu_id, image, (proc.stderr or "").strip()[:200],
        )
    if _DOCKER_SMI_PROBE_STATE["image"] is None:
        _DOCKER_SMI_PROBE_STATE["disabled"] = True
    return None


def _nvidia_smi_query(gpu_id: int, query: str, *, docker_fallback: bool = False) -> str | None:
    """在目标 GPU 上执行 nvidia-smi 查询；NVML 盲区时可回退 docker 临时容器探针。"""
    argv = ["nvidia-smi", f"--id={int(gpu_id)}", query, "--format=csv,noheader,nounits"]
    stdout: str | None = None
    if shutil.which("nvidia-smi"):
        try:
            proc = subprocess.run(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=10,
                check=False,
            )
        except Exception as exc:
            logger.warning("查询 GPU %s 占用失败: %s", gpu_id, exc)
            proc = None
        if proc is not None and proc.returncode == 0:
            stdout = proc.stdout
        elif proc is not None:
            logger.warning(
                "查询 GPU %s 占用失败 (%s): %s%s",
                gpu_id, query, (proc.stderr or "").strip(),
                "，尝试 docker 探针回退。" if docker_fallback else "",
            )
    if stdout is None and docker_fallback:
        stdout = _nvidia_smi_query_via_docker(gpu_id, query)
    return stdout


def _read_gpu_pool_state(client: redis.Redis) -> tuple[set[int], list[int], dict[str, str]]:
    valid_raw = client.smembers(config.GPU_VALID_SET_KEY)
    available_raw = client.lrange(config.GPU_POOL_KEY, 0, -1)
    in_use_raw = client.hgetall(config.GPU_IN_USE_HASH_KEY)
    valid = {parsed for item in valid_raw if (parsed := _to_int(item)) is not None}
    available = [parsed for item in available_raw if (parsed := _to_int(item)) is not None]
    return valid, available, in_use_raw


def _to_int(value: Any) -> int | None:
    try:
        return int(str(value).strip())
    except Exception:
        return None


def _collect_live_celery_task_ids() -> set[str] | None:
    """Collect currently live Celery task ids from active/reserved/scheduled slots."""
    live: set[str] = set()
    try:
        from backend.core.celery_app import celery_app
    except Exception as exc:
        logger.warning("无法导入 celery_app 以检查活跃任务: %s", exc)
        return None

    try:
        inspector = celery_app.control.inspect(timeout=2)
        active = inspector.active()
        reserved = inspector.reserved()
        scheduled = inspector.scheduled()
        if active is None and reserved is None and scheduled is None:
            logger.warning("celery inspect 无应答（worker 全部离线或广播超时），活跃任务状态未知")
            return None
        active = active or {}
        reserved = reserved or {}
        scheduled = scheduled or {}
    except Exception as exc:
        logger.warning("检查 Celery 活跃任务失败: %s", exc)
        return None

    def _append_from_rows(rows: Any) -> None:
        if not isinstance(rows, list):
            return
        for row in rows:
            if not isinstance(row, dict):
                continue
            request = row.get("request")
            if isinstance(request, dict):
                task_id = str(request.get("id") or "").strip()
                if task_id:
                    live.add(task_id)
            task_id = str(row.get("id") or row.get("task_id") or "").strip()
            if task_id:
                live.add(task_id)

    for payload in (active, reserved, scheduled):
        if not isinstance(payload, dict):
            continue
        for rows in payload.values():
            _append_from_rows(rows)
    return live


def _read_task_state(task_id: str) -> str:
    normalized = str(task_id or "").strip()
    if not normalized:
        return ""
    try:
        from backend.core.celery_app import celery_app
        from celery.result import AsyncResult
        return str(AsyncResult(normalized, app=celery_app).state or "").strip().upper()
    except Exception:
        return ""


_MSA_OWNER_RE = re.compile(r"^colabfold_msa:\d+:(\d+)$")
GPU_LEASE_MIN_AGE_SECONDS = 120


def _msa_owner_lease_age_seconds(owner: str) -> float | None:
    """MSA owner 的租约年龄；非 MSA 格式返回 None。"""
    match = _MSA_OWNER_RE.match(str(owner or "").strip())
    if not match:
        return None
    try:
        return max(0.0, time.time() - int(match.group(1)))
    except ValueError:
        return None


def count_pool_gpus(client: Any) -> int:
    try:
        return int(client.scard(config.GPU_VALID_SET_KEY) or 0)
    except Exception:
        return 0


def count_long_task_lease_holders(client: Any) -> int:
    """in_use 中非 MSA owner 的租约数（celery 任务 / ESM3 服务等长任务持有者）。"""
    try:
        in_use = client.hgetall(config.GPU_IN_USE_HASH_KEY) or {}
    except Exception:
        return 0
    holders = 0
    for owner in in_use.values():
        owner_id = owner.decode() if isinstance(owner, bytes) else str(owner)
        if _MSA_OWNER_RE.match(owner_id.strip()):
            continue
        holders += 1
    return holders


def _prune_stale_waiters(client: Any, key: str) -> None:
    """物理清理停止刷新的死条目（只在维护周期执行，避免读路径写放大）。"""
    cutoff = time.time() - max(30, config.GPU_WAITER_STALE_SECONDS)
    client.zremrangebyscore(key, "-inf", cutoff)


def _prune_stale_waiter_meta(client: Any) -> None:
    """清理已不在等待集合中的等卡元数据。"""
    try:
        stale = [key for key in (client.hkeys(config.GPU_WAITING_META_KEY) or [])
                 if client.zscore(config.GPU_WAITING_ZSET_KEY, key) is None]
        if stale:
            client.hdel(config.GPU_WAITING_META_KEY, *stale)
    except Exception as exc:
        logger.warning("等卡元数据清理失败: %s", exc)


def count_live_msa_waiters(client: Any) -> int:
    """存活的 MSA 等待方数量（只读：score 晚于 staleness 阈值的成员数）。"""
    try:
        cutoff = time.time() - max(30, config.GPU_WAITER_STALE_SECONDS)
        return int(client.zcount(config.GPU_MSA_WAITING_ZSET_KEY, cutoff, "+inf") or 0)
    except Exception:
        return 0


def msa_reservation_blocks(client: Any, task_id: str) -> tuple[bool, str]:
    """MSA 软保留判定：有存活等待方且长任务持卡达上限时，新的长任务让位。"""
    if not config.GPU_MSA_RESERVE_ENABLED:
        return False, ""
    live_waiters = count_live_msa_waiters(client)
    if live_waiters <= 0:
        return False, ""
    holders = count_long_task_lease_holders(client)
    effective_limit = min(config.GPU_MSA_RESERVE_HOLDER_LIMIT,
                          max(1, count_pool_gpus(client) - 1))
    if holders < max(1, effective_limit):
        return False, ""
    return True, f"msa_waiters={live_waiters} long_holders={holders} (limit={effective_limit})"


@dataclass(frozen=True)
class GpuWaiter:
    """A task waiting for a lease: its scheduling class, the owner it serves and when it joined the line."""
    task_id: str
    schedule_class: str
    owner: str
    joined_at: float

    @property
    def rank(self) -> int:
        try:
            return SCHEDULE_CLASSES.index(self.schedule_class)
        except ValueError:
            return len(SCHEDULE_CLASSES) - 1


def _parse_waiter(task_id: str, raw: Any) -> GpuWaiter | None:
    try:
        record = json.loads(raw) if isinstance(raw, (str, bytes)) else dict(raw or {})
    except (TypeError, ValueError):
        return None
    if not isinstance(record, dict):
        return None
    return GpuWaiter(
        task_id=str(task_id),
        schedule_class=normalize_schedule_class(record.get("class")),
        owner=str(record.get("owner") or ""),
        joined_at=float(record.get("joined_at") or 0.0),
    )


def register_gpu_waiter(client: Any, waiter: GpuWaiter) -> None:
    """等卡任务登记并刷新存活时间；元数据记录调度类、归属用户与到队时刻。"""
    try:
        client.zadd(config.GPU_WAITING_ZSET_KEY, {waiter.task_id: time.time()})
        client.hset(config.GPU_WAITING_META_KEY, waiter.task_id, json.dumps({
            "class": waiter.schedule_class, "owner": waiter.owner, "joined_at": waiter.joined_at}))
    except Exception as exc:
        logger.warning("等卡登记失败 task=%s: %s（其他等待方将无法为它排序）", waiter.task_id, exc)


def unregister_gpu_waiter(client: Any, task_id: str) -> None:
    try:
        client.zrem(config.GPU_WAITING_ZSET_KEY, str(task_id))
        client.hdel(config.GPU_WAITING_META_KEY, str(task_id))
    except Exception as exc:
        logger.warning('等卡注销失败 task=%s: %s', task_id, exc)


def count_live_gpu_waiters(client: Any) -> int:
    """存活的等卡任务数量（只读，语义同 count_live_msa_waiters）。"""
    try:
        cutoff = time.time() - max(30, config.GPU_WAITER_STALE_SECONDS)
        return int(client.zcount(config.GPU_WAITING_ZSET_KEY, cutoff, "+inf") or 0)
    except Exception:
        return 0


def _served_times(client: Any) -> dict[str, float]:
    served: dict[str, float] = {}
    for owner, raw in (client.hgetall(config.GPU_OWNER_SERVED_KEY) or {}).items():
        try:
            served[str(owner)] = float(raw)
        except (TypeError, ValueError):
            continue
    return served


def _waiter_ahead(client: Any, waiter: GpuWaiter) -> str:
    """排在当前等待方之前、应先拿卡的任务 id；空串表示轮到当前任务。"""
    cutoff = time.time() - max(30, config.GPU_WAITER_STALE_SECONDS)
    live = [str(item) for item in client.zrangebyscore(config.GPU_WAITING_ZSET_KEY, cutoff, "+inf")]
    others = [task_id for task_id in live if task_id != waiter.task_id]
    if not others:
        return ""
    served = _served_times(client)
    mine = served.get(waiter.owner, 0.0)
    for task_id, raw in zip(others, client.hmget(config.GPU_WAITING_META_KEY, others)):
        other = _parse_waiter(task_id, raw)
        if other is None:
            continue
        if other.rank != waiter.rank:
            if other.rank < waiter.rank:
                return task_id
            continue
        theirs = served.get(other.owner, 0.0)
        if theirs != mine:
            if theirs < mine:
                return task_id
            continue
        if other.joined_at < waiter.joined_at or (
                other.joined_at == waiter.joined_at and other.task_id < waiter.task_id):
            return task_id
    return ""


def _yield_reason(client: Any, waiter: GpuWaiter, free_after_take: int) -> str:
    """acquire 让位判定：返回让位原因，空串表示可取卡；free_after_take 是取卡后池里还剩几张空卡。"""
    blocked, detail = msa_reservation_blocks(client, waiter.task_id)
    if blocked:
        return f"msa_reserve: {detail}"
    ahead = _waiter_ahead(client, waiter)
    if ahead:
        return f"served_after={ahead}"
    if _design_reserve_applies(client, waiter) and free_after_take < 1:
        return "design_reserve"
    return ""


def gpu_waiters_present(
    client: Any = None, *, schedule_class: str | None = None, exclude: str = "",
) -> bool:
    """是否有任务正在等卡；可限定调度类，exclude 指向的等待方不计入。"""
    client = client or get_redis_client()
    cutoff = time.time() - max(30, config.GPU_WAITER_STALE_SECONDS)
    live = [str(item) for item in client.zrangebyscore(config.GPU_WAITING_ZSET_KEY, cutoff, "+inf")]
    others = [task_id for task_id in live if task_id != exclude]
    if not others or schedule_class is None:
        return bool(others)
    wanted = normalize_schedule_class(schedule_class)
    for raw in client.hmget(config.GPU_WAITING_META_KEY, others):
        waiter = _parse_waiter("", raw)
        if waiter is not None and waiter.schedule_class == wanted:
            return True
    return False


def register_design_run(task_id: str) -> None:
    """登记一个在跑的设计父任务；期间结构预测不占用最后一张空闲卡。"""
    get_redis_client().sadd(config.GPU_DESIGN_RUNS_KEY, str(task_id))


def unregister_design_run(task_id: str) -> None:
    get_redis_client().srem(config.GPU_DESIGN_RUNS_KEY, str(task_id))


def design_demand_active(client: Any) -> bool:
    """是否有登记且心跳仍存活的设计父任务；心跳消失的登记随手清掉。"""
    try:
        for task_id in list(client.smembers(config.GPU_DESIGN_RUNS_KEY) or []):
            if client.exists(f"task_heartbeat:{task_id}"):
                return True
            client.srem(config.GPU_DESIGN_RUNS_KEY, task_id)
    except Exception as exc:
        logger.warning("设计任务登记读取失败: %s", exc)
    return False


def _design_reserve_applies(client: Any, waiter: GpuWaiter) -> bool:
    return (
        waiter.schedule_class == "prediction"
        and count_pool_gpus(client) > 1
        and design_demand_active(client)
    )


def _rebuild_available_gpu_queue(client: redis.Redis, valid: set[int], in_use_raw: dict[str, str]) -> tuple[list[int], list[int]]:
    in_use_ids: set[int] = set()
    for gpu_key in in_use_raw.keys():
        parsed = _to_int(gpu_key)
        if parsed is not None:
            in_use_ids.add(parsed)
    expected_available = sorted([gpu_id for gpu_id in valid if gpu_id not in in_use_ids])
    current_available_raw = client.lrange(config.GPU_POOL_KEY, 0, -1)
    current_available = []
    for item in current_available_raw:
        parsed = _to_int(item)
        if parsed is not None:
            current_available.append(parsed)

    if current_available == expected_available:
        return current_available, expected_available

    pipe = client.pipeline()
    pipe.delete(config.GPU_POOL_KEY)
    if expected_available:
        pipe.rpush(config.GPU_POOL_KEY, *expected_available)
    pipe.execute()
    return current_available, expected_available


def _reconcile_in_use_allocations(client: redis.Redis, valid: set[int]) -> dict[str, Any]:
    """Reconcile stale in-use leases: - Keep leases owned by live celery tasks."""
    in_use_raw = client.hgetall(config.GPU_IN_USE_HASH_KEY) or {}
    if not in_use_raw:
        return {"released": [], "kept": {}, "held_dirty": [], "live_tasks": 0}

    live_task_ids = _collect_live_celery_task_ids()
    if live_task_ids is None:
        return {"released": [], "kept": {}, "held_dirty": [], "live_tasks": 0,
                "skipped": "celery_unreachable"}
    released: list[tuple[int, str, str]] = []
    held_dirty: list[tuple[int, str, str]] = []
    kept: dict[str, str] = {}

    def _reclaim_if_memory_reclaimed(gpu_id: int, task_id: str, reason: str) -> None:
        if _wait_gpu_memory_reclaimed(gpu_id, task_id):
            script = (
                "if redis.call('hget', KEYS[1], ARGV[1]) == ARGV[2] "
                "then return redis.call('hdel', KEYS[1], ARGV[1]) else return 0 end"
            )
            removed = client.eval(script, 1, config.GPU_IN_USE_HASH_KEY, str(gpu_id), task_id)
            if int(removed or 0) > 0:
                released.append((gpu_id, task_id, reason))
            else:
                logger.debug("GPU %s lease 已被并发 release，跳过重复回收。", gpu_id)
        else:
            held_dirty.append((gpu_id, task_id, reason))
            kept[str(gpu_id)] = task_id

    for gpu_key, owner_task_id in in_use_raw.items():
        gpu_id = _to_int(gpu_key)
        task_id = str(owner_task_id or "").strip()
        if gpu_id is None:
            client.hdel(config.GPU_IN_USE_HASH_KEY, gpu_key)
            continue
        if gpu_id not in valid:
            client.hdel(config.GPU_IN_USE_HASH_KEY, gpu_key)
            continue
        if not task_id:
            _reclaim_if_memory_reclaimed(gpu_id, "", "empty_owner")
            continue
        if task_id in live_task_ids:
            kept[str(gpu_id)] = task_id
            continue

        has_heartbeat = bool(client.exists(f"task_heartbeat:{task_id}"))
        if has_heartbeat:
            kept[str(gpu_id)] = task_id
            continue

        msa_lease_age = _msa_owner_lease_age_seconds(task_id)
        if msa_lease_age is not None and msa_lease_age < GPU_LEASE_MIN_AGE_SECONDS:
            kept[str(gpu_id)] = task_id
            continue

        state = _read_task_state(task_id)
        if state in {"SUCCESS", "FAILURE", "REVOKED"}:
            _reclaim_if_memory_reclaimed(gpu_id, task_id, f"terminal_{state.lower()}")
            continue
        if state in {"PROGRESS", "STARTED", "RECEIVED", "RETRY"}:
            _reclaim_if_memory_reclaimed(gpu_id, task_id, f"{state.lower()}_without_live_or_heartbeat")
            continue
        if state == "PENDING":
            _reclaim_if_memory_reclaimed(gpu_id, task_id, "pending_without_live_or_heartbeat")
            continue

        kept[str(gpu_id)] = task_id

    return {"released": released, "kept": kept, "held_dirty": held_dirty, "live_tasks": len(live_task_ids)}


RECONCILE_LOCK_KEY = "boltz_gpu_pool:reconcile_lock"
RECONCILE_LOCK_TTL_SECONDS = 600
RECONCILE_MIN_INTERVAL_SECONDS = 300


def _try_acquire_reconcile_lock(client: Any, task_id: str) -> bool:
    """NX 单写者守卫；返回 True 时由本调用方执行 reconcile。"""
    try:
        return bool(client.set(RECONCILE_LOCK_KEY, task_id, nx=True, ex=RECONCILE_LOCK_TTL_SECONDS))
    except Exception as exc:
        logger.warning("对账锁获取失败 task=%s，本轮跳过对账: %s", task_id, exc)
        return False


def _release_reconcile_lock(client: Any, task_id: str) -> None:
    try:
        client.eval(
            "if redis.call('get',KEYS[1])==ARGV[1] then return redis.call('del',KEYS[1]) else return 0 end",
            1, RECONCILE_LOCK_KEY, task_id,
        )
    except Exception as exc:
        logger.warning('对账锁释放失败 task=%s: %s', task_id, exc)


def _run_throttled_reconcile(client: Any, task_id: str, last_reconcile: float) -> float:
    """按最小间隔 + NX 锁节流执行一次 reconcile，返回更新后的 last_reconcile 时间戳。"""
    if time.monotonic() - last_reconcile < RECONCILE_MIN_INTERVAL_SECONDS:
        return last_reconcile
    if not _try_acquire_reconcile_lock(client, task_id):
        return last_reconcile
    try:
        reconcile_gpu_pool(client)
        return time.monotonic()
    except Exception as exc:
        logger.warning(f"任务 {task_id}: reconcile 失败，继续 blpop: {exc}")
        return time.monotonic()
    finally:
        _release_reconcile_lock(client, task_id)


def reconcile_gpu_pool(client: Any = None) -> dict:
    """回收孤儿 lease 并重建 available = valid - in_use。"""
    client = client or get_redis_client()
    valid, _available, _in_use_raw = _read_gpu_pool_state(client)
    if not valid:
        return {"skipped": True, "valid": []}

    reconcile = _reconcile_in_use_allocations(client, valid)
    for key, prefix in (
        ("released", "回收陈旧 GPU 占用"),
        ("held_dirty", "陈旧占用显存未回收，保留 lease"),
    ):
        items = reconcile.get(key) or []
        if items:
            msg = "; ".join(f"gpu={g},task={t or '-'},reason={r}" for g, t, r in items)
            logger.warning("%s: %s", prefix, msg)

    _current_valid, _current_available, in_use_after = _read_gpu_pool_state(client)
    _rebuild_available_gpu_queue(client, valid, in_use_after)
    return {"skipped": False, "valid": sorted(valid), **reconcile}


def run_maintenance_cycle(client: Any = None) -> dict:
    """单轮池自愈：持全局 reconcile 锁执行，避免与 acquire 驱动的 reconcile 并发重建池。"""
    client = client or get_redis_client()
    if not _try_acquire_reconcile_lock(client, "maintenance"):
        return {"skipped": True}
    try:
        return reconcile_gpu_pool(client)
    finally:
        _release_reconcile_lock(client, "maintenance")


def sweep_orphan_task_containers(policy: str | None = None) -> list[dict[str, str]]:
    """上报与租约体系脱节的运行中任务容器（worker 容器死亡后的常见残留）。"""
    policy = (policy or config.GPU_ORPHAN_POLICY or "report").lower()
    if not shutil.which("docker"):
        return []
    try:
        listing = subprocess.run(
            ["docker", "ps", "--filter", "label=boltz.task_id", "-q"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30, check=False,
        )
    except Exception as exc:
        logger.warning("孤儿容器巡检：docker ps 失败: %s", exc)
        return []
    container_ids = listing.stdout.split()
    if not container_ids:
        return []

    try:
        inspect = subprocess.run(
            ["docker", "inspect", "-f",
             "{{.Id}} {{index .Config.Labels \"boltz.task_id\"}} {{.State.StartedAt}}",
             *container_ids],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30, check=False,
        )
    except Exception as exc:
        logger.warning("孤儿容器巡检：docker inspect 失败: %s", exc)
        return []

    live_task_ids = _collect_live_celery_task_ids()
    if live_task_ids is None and policy == "kill":
        logger.warning("孤儿容器巡检: celery 不可达,无法确认任务死活,本次跳过 kill")
        return []
    client = get_redis_client()
    now = time.time()
    orphans: list[dict[str, str]] = []
    for line in inspect.stdout.splitlines():
        parts = line.split(maxsplit=2)
        if len(parts) != 3:
            continue
        container_id, task_id, started_at = parts
        try:
            age = now - datetime.fromisoformat(started_at.replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        if age < max(60, config.GPU_ORPHAN_MIN_AGE_SECONDS):
            continue
        if live_task_ids is not None and task_id in live_task_ids:
            continue
        if client.exists(f"task_heartbeat:{task_id}"):
            continue
        orphans.append({"container": container_id[:12], "task_id": task_id, "age_seconds": int(age)})

    for orphan in orphans:
        logger.warning(
            "疑似孤儿任务容器: container=%s task=%s age=%ss（租约与活跃任务均无记录）",
            orphan["container"], orphan["task_id"], orphan["age_seconds"],
        )
    if policy == "kill" and orphans:
        for orphan in orphans:
            logger.warning("按 GPU_ORPHAN_POLICY=kill 移除孤儿容器 %s", orphan["container"])
            subprocess.run(
                ["docker", "rm", "-f", orphan["container"]],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, check=False,
            )
    return orphans


_MAINTENANCE_STOP = threading.Event()


def _check_disk_watermark() -> None:
    """结果盘水位守卫：85% 告警、92% 严重。"""
    target = str(getattr(config, "RESULTS_BASE_DIR", "") or "/data")
    try:
        usage = shutil.disk_usage(target)
    except Exception as exc:
        logger.warning("磁盘水位检查失败 (%s): %s", target, exc)
        return
    percent = usage.used / usage.total * 100 if usage.total else 0.0
    if percent >= config.DISK_CRITICAL_PERCENT:
        logger.critical(
            "磁盘水位严重: %s 已用 %.1f%% (%.0fGB/%.0fGB) — docker 写盘将失败, 请立即清理",
            target, percent, usage.used / 2**30, usage.total / 2**30,
        )
    elif percent >= config.DISK_WARN_PERCENT:
        logger.warning(
            "磁盘水位告警: %s 已用 %.1f%% (%.0fGB/%.0fGB)",
            target, percent, usage.used / 2**30, usage.total / 2**30,
        )


def run_maintenance_loop() -> None:
    """GPU worker 容器内的常驻自愈循环：周期 reconcile + 孤儿容器巡检。"""
    interval = max(30, config.GPU_MAINTENANCE_INTERVAL_SECONDS)
    client = get_redis_client()
    logger.info("GPU 池维护循环启动 (interval=%ss, orphan_policy=%s)", interval, config.GPU_ORPHAN_POLICY)
    while not _MAINTENANCE_STOP.is_set():
        try:
            _check_disk_watermark()
            _prune_stale_waiters(client, config.GPU_MSA_WAITING_ZSET_KEY)
            _prune_stale_waiters(client, config.GPU_WAITING_ZSET_KEY)
            _prune_stale_waiter_meta(client)
            result = run_maintenance_cycle(client)
            if not result.get("skipped"):
                logger.info(
                    "GPU 池周期 reconcile: released=%s held_dirty=%s",
                    len(result.get("released") or []), len(result.get("held_dirty") or []),
                )
            sweep_orphan_task_containers()
        except Exception:
            logger.exception("GPU 池维护循环异常，等待下一周期")
        _MAINTENANCE_STOP.wait(interval)


def initialize_gpu_pool(devices_to_use: list[int]):
    """根据给定的设备列表，初始化或重置 Redis 中的 GPU 池。"""
    client = get_redis_client()
    if config.GPU_POOL_NAMESPACE:
        logger.warning(
            "GPU_POOL_NAMESPACE='%s' 已启用: colabfold 侧 mmseqs_wrapper 的池键与"
            "等待登记键为独立默认值, 需同步设置 MSA_GPU_* 环境变量, 否则软保留"
            "与租约回收将静默失配。", config.GPU_POOL_NAMESPACE,
        )
    logger.info("--- GPU 池初始化 ---")
    
    pipe = client.pipeline()

    logger.info(
        "正在删除旧键: %s, %s, %s, %s, %s, %s, %s, %s",
        config.GPU_POOL_KEY,
        config.GPU_VALID_SET_KEY,
        config.GPU_IN_USE_HASH_KEY,
        config.GPU_WAITING_ZSET_KEY,
        config.GPU_WAITING_META_KEY,
        config.GPU_OWNER_SERVED_KEY,
        config.GPU_DESIGN_RUNS_KEY,
        config.GPU_META_HASH_KEY,
    )
    pipe.delete(
        config.GPU_POOL_KEY,
        config.GPU_VALID_SET_KEY,
        config.GPU_IN_USE_HASH_KEY,
        config.GPU_WAITING_ZSET_KEY,
        config.GPU_WAITING_META_KEY,
        config.GPU_OWNER_SERVED_KEY,
        config.GPU_DESIGN_RUNS_KEY,
        config.GPU_META_HASH_KEY,
    )
    
    if devices_to_use:
        logger.info(f"正在将 {devices_to_use} 添加到有效 GPU 集合 '{config.GPU_VALID_SET_KEY}'")
        pipe.sadd(config.GPU_VALID_SET_KEY, *devices_to_use)

        logger.info(f"正在将 {devices_to_use} 添加到可用池 '{config.GPU_POOL_KEY}'")
        pipe.rpush(config.GPU_POOL_KEY, *devices_to_use)
    else:
        logger.info("未提供任何设备，将创建一个空的 GPU 池。")

    pipe.execute()

    if devices_to_use:
        _write_gpu_meta(client, list(devices_to_use))

    logger.info("--- 验证 ---")
    valid_gpus = client.scard(config.GPU_VALID_SET_KEY)
    available_gpus = client.llen(config.GPU_POOL_KEY)
    logger.info(f"SET 中的有效 GPU 数量: {valid_gpus}")
    logger.info(f"LIST 中的可用 GPU 数量: {available_gpus}")

    if valid_gpus == len(devices_to_use) and available_gpus == len(devices_to_use):
        logger.info("✅ GPU 池已准备就绪并已通过验证。")
    else:
        logger.warning("⚠️ GPU 池初始化可能失败。")
    logger.info("-----------------------------")


def ensure_gpu_pool(devices_to_use: list[int]):
    """
    Ensure a shared GPU pool exists without clobbering active allocations.
    """
    client = get_redis_client()
    desired = {int(device) for device in devices_to_use}
    current_valid, _current_available, current_in_use = _read_gpu_pool_state(client)

    if not current_valid:
        logger.info("共享 GPU 池当前为空，执行初始化。")
        initialize_gpu_pool(devices_to_use)
        return

    reconcile = _reconcile_in_use_allocations(client, current_valid)
    if reconcile.get("released"):
        released_msgs = [
            f"gpu={gpu_id},task={task_id or '-'},reason={reason}"
            for gpu_id, task_id, reason in reconcile["released"]
        ]
        logger.warning("检测到并回收陈旧 GPU 占用: %s", "; ".join(released_msgs))
    if reconcile.get("held_dirty"):
        dirty_msgs = [
            f"gpu={gpu_id},task={task_id or '-'},reason={reason}"
            for gpu_id, task_id, reason in reconcile["held_dirty"]
        ]
        logger.warning(
            "陈旧 GPU 占用显存未回收，暂保留 lease 避免脏卡被重新分配: %s",
            "; ".join(dirty_msgs),
        )
    current_valid, current_available, current_in_use = _read_gpu_pool_state(client)
    old_available, expected_available = _rebuild_available_gpu_queue(client, current_valid, current_in_use)
    if old_available != expected_available:
        logger.info(
            "已重建 GPU 可用队列: old_available=%s -> new_available=%s",
            old_available,
            expected_available,
        )

    if current_valid == desired:
        logger.info(
            "共享 GPU 池已存在，跳过重置。valid=%s available=%s in_use=%s",
            sorted(current_valid),
            expected_available,
            current_in_use,
        )
        _write_gpu_meta(client, sorted(current_valid))
        return

    if current_in_use:
        logger.warning(
            "共享 GPU 池设备集合与期望值不一致，但当前存在占用，保留现有池避免错误重置。current=%s desired=%s in_use=%s",
            sorted(current_valid),
            sorted(desired),
            current_in_use,
        )
        _write_gpu_meta(client, sorted(current_valid))
        return

    logger.info(
        "共享 GPU 池设备集合与期望值不一致，且当前无占用，重建池。current=%s desired=%s",
        sorted(current_valid),
        sorted(desired),
    )
    initialize_gpu_pool(devices_to_use)


_CLAIM_LEASE_LUA = """
local in_use = KEYS[1]
local pool = KEYS[2]
local gpu_id = ARGV[1]
local task_id = ARGV[2]
if redis.call('HEXISTS', in_use, gpu_id) == 1 then
    return 0
end
redis.call('HSET', in_use, gpu_id, task_id)
return 1
"""

_RELEASE_LEASE_LUA = (
    "if redis.call('hget', KEYS[1], ARGV[1]) == ARGV[2] then "
    "redis.call('hdel', KEYS[1], ARGV[1]); "
    "redis.call('rpush', KEYS[2], ARGV[1]); "
    "return 1 else return 0 end"
)


def _return_claimed_gpu(client: redis.Redis, pool_key: str, gpu_id: int, task_id: str) -> bool:
    return bool(
        int(client.eval(_RELEASE_LEASE_LUA, 2, config.GPU_IN_USE_HASH_KEY, pool_key, str(gpu_id), task_id) or 0)
    )


def acquire_gpu(
    task_id: str, timeout: int = 0, schedule_class: str = "prediction", owner: str = "",
    cancel_check=None,
) -> int:
    """从池中获取一个 GPU：调度类靠前的任务先拿，同类里最久未被服务的用户先拿。"""
    client = get_redis_client()
    pool_key = config.GPU_POOL_KEY
    deadline = None if int(timeout) <= 0 else (time.monotonic() + int(timeout))
    blpop_slice = 30
    waiter = GpuWaiter(
        task_id=str(task_id), schedule_class=normalize_schedule_class(schedule_class),
        owner=str(owner or ""), joined_at=time.time())

    logger.info(
        f"任务 {task_id}: 正在尝试获取 GPU (等待上限 {'无限' if deadline is None else f'{int(timeout)}s'}, "
        f"class={waiter.schedule_class}, owner={waiter.owner or '-'})...")

    last_reconcile = 0.0
    rejected_gpu_ids: set[int] = set()
    last_yield_log = 0.0
    try:
        while True:
            register_gpu_waiter(client, waiter)
            if cancel_check is not None:
                cancel_check()
            last_reconcile = _run_throttled_reconcile(client, task_id, last_reconcile)
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                hint = ""
                if rejected_gpu_ids:
                    hint = (
                        f"（其中 GPU {sorted(rejected_gpu_ids)} 存在池外计算型占用，"
                        "已被跳过——请清理外部进程或释放对应 GPU）"
                    )
                raise TimeoutError(f"任务 {task_id}: 在 {int(timeout)}s 内未能获取 GPU。{hint}")
            yield_reason = _yield_reason(client, waiter, int(client.llen(pool_key)) - 1)
            if yield_reason:
                now_mono = time.monotonic()
                if now_mono - last_yield_log >= 60.0:
                    logger.info("任务 %s: 让位等待 (%s)。", task_id, yield_reason)
                    last_yield_log = now_mono
                time.sleep(min(1.0, max(0.2, remaining if remaining is not None else 1.0)))
                continue
            wait_slice = blpop_slice if remaining is None else min(blpop_slice, remaining)
            try:
                result = client.blpop(pool_key, timeout=int(max(1, math.ceil(wait_slice))))
            except (redis.exceptions.TimeoutError, redis.exceptions.ConnectionError) as exc:
                logger.warning(
                    "任务 %s: GPU 池 redis 读取失败（%s），在 deadline 内重试。", task_id, exc)
                time.sleep(1.0)
                continue
            if result is not None:
                gpu_id = int(result[1])
                claimed = client.eval(
                    _CLAIM_LEASE_LUA, 2,
                    config.GPU_IN_USE_HASH_KEY, pool_key,
                    str(gpu_id), task_id)
                if not claimed:
                    continue
                still_blocked = _yield_reason(client, waiter, int(client.llen(pool_key)))
                if still_blocked:
                    _return_claimed_gpu(client, pool_key, gpu_id, task_id)
                    time.sleep(0.5)
                    continue
                admitted, detail = _gpu_admission_check(gpu_id, task_id)
                if not admitted:
                    rejected_gpu_ids.add(gpu_id)
                    _return_claimed_gpu(client, pool_key, gpu_id, task_id)
                    time.sleep(0.5)
                    continue
                if waiter.owner:
                    client.hset(config.GPU_OWNER_SERVED_KEY, waiter.owner, time.time())
                logger.info(f"✅ 任务 {task_id}: 已获取 GPU {gpu_id}。")
                return gpu_id
    finally:
        unregister_gpu_waiter(client, task_id)


def _query_gpu_used_memory_mib(gpu_id: int, *, docker_fallback: bool = False) -> int | None:
    result = _nvidia_smi_query(
        gpu_id, "--query-gpu=memory.used", docker_fallback=docker_fallback)
    if result is None:
        return None
    for line in result.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            return int(float(line))
        except ValueError:
            continue
    return None


GPU_ADMISSION_COMPUTE_THRESHOLD_MIB = 200
GPU_ADMISSION_DESKTOP_FALLBACK_MIB = 2048
GPU_ADMISSION_FALLBACK_TOTAL_RATIO = 0.20


def _query_gpu_compute_memory_mib(gpu_id: int) -> int | None:
    """Sum of CUDA compute processes' memory on a GPU; None when undetectable."""
    result = _nvidia_smi_query(
        gpu_id, "--query-compute-apps=used_memory", docker_fallback=True)
    if result is None:
        return None
    total = 0
    for line in result.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            total += int(float(line))
        except ValueError:
            continue
    return total


def _gpu_admission_check(gpu_id: int, task_id: str) -> tuple[bool, str]:
    """Acquire 准入检查：拒绝被池外计算进程占用的 GPU。"""
    compute_mem = _query_gpu_compute_memory_mib(gpu_id)
    if compute_mem is not None:
        if compute_mem <= GPU_ADMISSION_COMPUTE_THRESHOLD_MIB:
            return True, f"无池外计算占用 (compute={compute_mem}MiB)"
        logger.warning(
            "任务 %s: GPU %s 被池外计算进程占用 (compute=%sMiB > %sMiB)，跳过该卡。",
            task_id,
            gpu_id,
            compute_mem,
            GPU_ADMISSION_COMPUTE_THRESHOLD_MIB,
        )
        return False, f"compute={compute_mem}MiB"

    used = _query_gpu_used_memory_mib(gpu_id, docker_fallback=True)
    if used is None:
        logger.warning(
            "任务 %s: GPU %s 占用状态不可探测（NVML 盲区），按既有策略乐观放行。",
            task_id,
            gpu_id,
        )
        return True, "unknown"
    total = get_gpu_total_memory_mib(gpu_id)
    heavy = used > GPU_ADMISSION_DESKTOP_FALLBACK_MIB and (
        total is None or used >= GPU_ADMISSION_FALLBACK_TOTAL_RATIO * total
    )
    if not heavy:
        return True, f"轻量占用 (used={used}MiB)"
    logger.warning(
        "任务 %s: GPU %s 疑似被池外任务占用 (used=%sMiB, total=%s)，跳过该卡。",
        task_id,
        gpu_id,
        used,
        total,
    )
    return False, f"used={used}MiB"


def _probe_gpu_total_memory_mib(gpu_id: int) -> int | None:
    """Total physical VRAM of a GPU via nvidia-smi; None when undetectable."""
    if not shutil.which("nvidia-smi"):
        return None
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                f"--id={int(gpu_id)}",
                "--query-gpu=memory.total",
                "--format=csv,noheader,nounits",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10,
            check=False,
        )
    except Exception as exc:
        logger.warning("查询 GPU %s 总显存失败: %s", gpu_id, exc)
        return None
    if proc.returncode != 0:
        logger.warning("查询 GPU %s 总显存失败: %s", gpu_id, (proc.stderr or "").strip())
        return None
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            return int(float(line))
        except ValueError:
            continue
    return None


def _write_gpu_meta(client: Any, devices: list[int]) -> None:
    """Upsert total-VRAM metadata for the given devices (skips already-recorded ones)."""
    devices = sorted({int(d) for d in devices})
    if not devices:
        return
    existing = {int(k) for k in (client.hkeys(config.GPU_META_HASH_KEY) or {})}
    for gpu_id in devices:
        if gpu_id in existing:
            continue
        total_mib = _probe_gpu_total_memory_mib(gpu_id)
        if total_mib is None:
            logger.warning(
                "GPU %s 总显存探测失败，元数据缺项（依赖它的判定将显式报错）。",
                gpu_id,
            )
            continue
        client.hset(config.GPU_META_HASH_KEY, gpu_id, total_mib)


def get_gpu_total_memory_mib(gpu_id: int) -> int | None:
    """Recorded total VRAM of a pool GPU; None when the pool metadata lacks it."""
    client = get_redis_client()
    raw = client.hget(config.GPU_META_HASH_KEY, int(gpu_id))
    if raw is None:
        return None
    try:
        return int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return None


def _wait_gpu_memory_reclaimed(
    gpu_id: int,
    task_id: str,
    *,
    threshold_mib: int = 200,
    timeout_seconds: float = 90.0,
    poll_seconds: float = 1.0,
    nvml_grace_seconds: float = 5.0,
) -> bool:
    deadline = time.monotonic() + max(0.0, float(timeout_seconds))
    nvml_grace_deadline = time.monotonic() + max(0.0, float(nvml_grace_seconds))
    nvml_unavailable = False
    last_used: int | None = None
    while True:
        used = _query_gpu_used_memory_mib(gpu_id)
        if used is None:
            if not nvml_unavailable:
                nvml_unavailable = True
                logger.warning("任务 %s: NVML 不可用，无法查询 GPU %s 显存，短暂等待后乐观释放。", task_id, gpu_id)
            if time.monotonic() >= nvml_grace_deadline:
                logger.warning("任务 %s: NVML 持续不可用，乐观释放 GPU %s。", task_id, gpu_id)
                return True
            time.sleep(min(max(0.2, float(poll_seconds)), 0.5))
            continue
        nvml_unavailable = False
        last_used = used
        if used <= int(threshold_mib):
            logger.info(
                "✅ 任务 %s: GPU %s 显存已确认回收 (used=%sMiB)。",
                task_id,
                gpu_id,
                used,
            )
            return True
        if time.monotonic() >= deadline:
            logger.critical(
                "严重: 任务 %s 释放 GPU %s 时显存在超时内未回收 "
                "(used=%sMiB > threshold=%sMiB)，保留 in-use lease，避免脏 GPU 被重新分配。",
                task_id,
                gpu_id,
                last_used,
                threshold_mib,
            )
            return False
        time.sleep(max(0.2, float(poll_seconds)))


def release_gpu(gpu_id: int, task_id: str):
    """
    原子化且安全地将一个 GPU ID 返回到池中。
    """
    client = get_redis_client()
    
    if not client.sismember(config.GPU_VALID_SET_KEY, gpu_id):
        logger.critical(f"严重错误: 任务 {task_id} 尝试释放无效的 GPU ID: {gpu_id}。已忽略。")
        return

    current_owner = client.hget(config.GPU_IN_USE_HASH_KEY, gpu_id)
    if current_owner != task_id:
        logger.error(
            f"错误: 任务 {task_id} 尝试释放 GPU {gpu_id}，但其当前所有者是 "
            f"'{current_owner}'。已忽略以防重复释放或错误释放。"
        )
        return

    if not _wait_gpu_memory_reclaimed(gpu_id, task_id):
        return

    removed = _return_claimed_gpu(client, config.GPU_POOL_KEY, gpu_id, task_id)
    if not removed:
        logger.warning(
            "任务 %s: GPU %s 租约已被并发回收/转移,跳过释放以防误还。", task_id, gpu_id,
        )
        return

    logger.info(f"✅ 任务 {task_id}: 已将 GPU {gpu_id} 释放回池中。")

def get_gpu_status() -> dict:
    client = get_redis_client()
    valid_raw = client.smembers(config.GPU_VALID_SET_KEY)
    valid = sorted(parsed for item in valid_raw if (parsed := _to_int(item)) is not None)
    in_use = client.hgetall(config.GPU_IN_USE_HASH_KEY)
    available = client.lrange(config.GPU_POOL_KEY, 0, -1)
    return {
        "valid": valid,
        "valid_count": len(valid),
        "in_use": in_use,
        "available": available,
        "available_count": len(available),
        "in_use_count": len(in_use),
        "waiting_live": count_live_gpu_waiters(client),
        "msa_waiting_live": count_live_msa_waiters(client),
        "long_task_holders": count_long_task_lease_holders(client),
        "msa_reserve_enabled": bool(config.GPU_MSA_RESERVE_ENABLED),
    }

if __name__ == '__main__':
    import sys
    
    if len(sys.argv) < 2:
        print("请提供一个命令: 'init', 'maintain' 或 'status'")
        sys.exit(1)

    command = sys.argv[1]

    if command == 'maintain':
        import signal
        signal.signal(signal.SIGTERM, lambda *_: _MAINTENANCE_STOP.set())
        signal.signal(signal.SIGINT, lambda *_: _MAINTENANCE_STOP.set())
        run_maintenance_loop()
        sys.exit(0)
    
    if command == 'init':
        max_concurrent = config.MAX_CONCURRENT_TASKS
        configured_gpus = config.GPU_DEVICE_IDS or []
        detected_gpus: list[int] = []
        torch_detected_count: int | None = None

        try:
            if shutil.which("nvidia-smi"):
                probe = subprocess.run(
                    ["nvidia-smi", "--query-gpu=index", "--format=csv,noheader,nounits"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=10,
                    check=False,
                )
                if probe.returncode == 0:
                    lines = [line.strip() for line in (probe.stdout or "").splitlines() if line.strip()]
                    parsed = []
                    for line in lines:
                        try:
                            parsed.append(int(line))
                        except ValueError:
                            continue
                    if parsed:
                        detected_gpus = sorted(set(parsed))
                        logger.info(f"通过 nvidia-smi 检测到可用 GPU: {detected_gpus}")
                else:
                    logger.warning(f"nvidia-smi 探测 GPU 失败: {probe.stderr.strip()}")
        except Exception as exc:
            logger.warning(f"使用 nvidia-smi 自动探测 GPU 失败: {exc}")

        if not detected_gpus:
            try:
                import torch  # type: ignore

                if torch.cuda.is_available():
                    torch_detected_count = torch.cuda.device_count()
                    detected_gpus = list(range(torch_detected_count))
                    logger.info(f"通过 torch.cuda 检测到可用 GPU: {detected_gpus}")
                else:
                    logger.info("torch.cuda 未检测到可用 GPU。")
            except Exception as exc:  # pragma: no cover - 安装环境相关
                logger.info(f"torch 不可用，跳过 torch GPU 探测: {exc}")

        if not detected_gpus:
            raw_visible = str(os.environ.get("NVIDIA_VISIBLE_DEVICES", "") or "").strip()
            if raw_visible and raw_visible.lower() not in {"all", "none", "void"}:
                parsed_visible = []
                for token in raw_visible.split(","):
                    token = token.strip()
                    if not token:
                        continue
                    try:
                        parsed_visible.append(int(token))
                    except ValueError:
                        continue
                if parsed_visible:
                    detected_gpus = sorted(set(parsed_visible))
                    logger.info(f"通过 NVIDIA_VISIBLE_DEVICES 推断可用 GPU: {detected_gpus}")

        if not detected_gpus:
            try:
                proc_gpus_dir = "/proc/driver/nvidia/gpus"
                if os.path.isdir(proc_gpus_dir):
                    gpu_entries = [item for item in os.listdir(proc_gpus_dir) if item.strip()]
                    if gpu_entries:
                        detected_gpus = list(range(len(gpu_entries)))
                        logger.info(f"通过 {proc_gpus_dir} 检测到可用 GPU: {detected_gpus}")
            except Exception as exc:
                logger.warning(f"通过 /proc 路径探测 GPU 失败: {exc}")

        available_gpus = []

        if configured_gpus:
            available_gpus = configured_gpus.copy()
            logger.info(f"使用环境变量 GPU_DEVICE_IDS 指定的 GPU 列表: {available_gpus}")

            if detected_gpus:
                detected_set = set(detected_gpus)
                invalid_gpus = [gpu for gpu in available_gpus if gpu not in detected_set]
                if invalid_gpus:
                    logger.warning(f"GPU_DEVICE_IDS 包含无效的 GPU ID，将忽略: {invalid_gpus}")
                available_gpus = [gpu for gpu in available_gpus if gpu in detected_set]
                if not available_gpus:
                    logger.warning("GPU_DEVICE_IDS 中无有效 GPU，将回退到自动检测结果。")
                    available_gpus = detected_gpus.copy()
        else:
            available_gpus = detected_gpus.copy()

        if not available_gpus:
            logger.warning("未检测到可用 GPU，初始化空 GPU 池。")
            final_concurrency = 0
            devices_to_use = []
        else:
            if max_concurrent <= 0:
                final_concurrency = len(available_gpus)
                logger.info(
                    "MAX_CONCURRENT_TASKS<=0，自动使用全部探测到的 GPU: %s",
                    final_concurrency,
                )
            else:
                final_concurrency = min(max_concurrent, len(available_gpus))
                if final_concurrency < len(available_gpus):
                    logger.info(
                        f"MAX_CONCURRENT_TASKS={max_concurrent} 限制并发，实际使用 {final_concurrency} 块 GPU"
                    )
            devices_to_use = available_gpus[:final_concurrency]

        logger.info(f"将使用以下设备确保 GPU 池就绪: {devices_to_use}")
        ensure_gpu_pool(devices_to_use)

    elif command == 'status':
        status = get_gpu_status()
        print("\n--- GPU Pool Status ---")
        print(f"Valid ({status.get('valid_count', 0)}): {status.get('valid', [])}")
        print(f"Available ({status['available_count']}): {status['available']}")
        print(f"In Use ({status['in_use_count']}):")
        print(f"Waiting for a GPU: {status.get('waiting_live', 0)}")
        print(
            f"MSA waiting (live): {status.get('msa_waiting_live', 0)} | "
            f"long holders: {status.get('long_task_holders', 0)} | "
            f"reserve: {'on' if status.get('msa_reserve_enabled') else 'off'}"
        )
        if status['in_use']:
            for gpu, task in status['in_use'].items():
                print(f"  - GPU {gpu}: Task {task}")
        else:
            print("  (None)")
        print("-----------------------")
        
    else:
        print(f"未知命令: {command}。可用命令: 'init', 'maintain', 'status'")
