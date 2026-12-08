"""任务结果过期清理器。"""
from __future__ import annotations

import argparse
import contextlib
import logging
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Set, Union

from backend.core.config import (
    VBIO_MSA_CACHE_DIR,
    MSA_CACHE_RETENTION_DAYS,
    RESULTS_RETENTION_DAYS,
)
from backend.runtime.storage import ResultsArea, ScratchArea, StateArea, task_storage

LOGGER = logging.getLogger(__name__)

KEEP_GRACE_DAYS = 30
RUNTIME_TMP_EXTRA_DAYS = 14

_EXPORTS_DIR = "exports"


def _reserved_root_dirs(results_base: Path, scratch: Path) -> Set[str]:
    """结果根目录下不按 backend 容器目录扫描的保留名：exports 已有自身的文件 TTL
    清理，隔离上传区与临时根作为容器目录跳过（临时根的子目录仍会单独按 mtime 清理）。"""
    names = {_EXPORTS_DIR, ResultsArea.QUARANTINE_DIR}
    for area_dir in (scratch, Path(task_storage().state.root())):
        if area_dir.parent == results_base:
            names.add(area_dir.name)
    return names

_UUID_RE = uuid.UUID


_TASK_ID_FRAGMENT_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


def _is_uuid_text(name: str) -> bool:
    """目录名/zip 前缀是否为规范小写 UUID（4 个连字符、长度 36）。"""
    if len(name) != 36 or name.count("-") != 4:
        return False
    try:
        return str(_UUID_RE(name)) == name
    except ValueError:
        return False


def _looks_like_task_id(name: str) -> Optional[str]:
    """从名称中提取 UUID 片段（尽力而为），提取失败返回 None（不参与活动任务过滤）。"""
    match = _TASK_ID_FRAGMENT_RE.search(name)
    if not match:
        return None
    try:
        return str(_UUID_RE(match.group(0)))
    except ValueError:
        return None


def _task_id_from_result_zip(filename: str) -> Optional[str]:
    """结果 zip 的 task id：<task_id>_*.zip。"""
    if not filename.lower().endswith(".zip"):
        return None
    prefix = filename.split("_", 1)[0]
    return prefix if _is_uuid_text(prefix) else None


@dataclass
class CleanupStats:
    scanned_files: int = 0
    scanned_dirs: int = 0
    deleted_files: int = 0
    deleted_dirs: int = 0
    freed_bytes: int = 0


def _dir_size(path: Path) -> int:
    """目录内文件大小总和（递归，忽略不可读子项）。"""
    total = 0
    try:
        with os.scandir(path) as it:
            for entry in it:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        total += _dir_size(Path(entry.path))
                    elif entry.is_file(follow_symlinks=False):
                        total += entry.stat().st_size
                except OSError:
                    continue
    except OSError:
        return 0
    return total


def _path_collector(results_base: Path, scratch: Path, min_mtime: float, active: Set[str]):
    """产出 (path, is_dir, task_id) 的过期候选。"""
    results_base = Path(results_base)
    reserved = _reserved_root_dirs(results_base, Path(scratch))
    if results_base.is_dir():
        try:
            with os.scandir(results_base) as it:
                for entry in it:
                    name = entry.name
                    if entry.is_file(follow_symlinks=False):
                        task_id = _task_id_from_result_zip(name)
                        if task_id is None:
                            continue
                        try:
                            if entry.stat().st_mtime <= min_mtime and task_id not in active:
                                yield Path(entry.path), False, task_id
                        except OSError:
                            continue
                        continue
                    if not entry.is_dir(follow_symlinks=False) or name in reserved:
                        continue
                    if _is_uuid_text(name):
                        try:
                            if entry.stat().st_mtime <= min_mtime and name not in active:
                                yield Path(entry.path), True, name
                        except OSError:
                            continue
                        continue
                    try:
                        with os.scandir(entry.path) as sub:
                            for sub_entry in sub:
                                if not sub_entry.is_dir(follow_symlinks=False) or not _is_uuid_text(sub_entry.name):
                                    continue
                                try:
                                    if sub_entry.stat().st_mtime <= min_mtime and sub_entry.name not in active:
                                        yield Path(sub_entry.path), True, sub_entry.name
                                except OSError:
                                    continue
                    except OSError:
                        continue
        except OSError:
            LOGGER.exception("扫描结果根目录失败: %s", results_base)

    scratch = Path(scratch)
    runtime_min_mtime = min_mtime - RUNTIME_TMP_EXTRA_DAYS * 86400.0
    keep_min_mtime = runtime_min_mtime - KEEP_GRACE_DAYS * 86400.0
    if scratch.is_dir():
        try:
            with os.scandir(scratch) as it:
                for entry in it:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    try:
                        mtime = entry.stat().st_mtime
                    except OSError:
                        continue
                    if '_keep_' in entry.name and mtime > keep_min_mtime:
                        continue
                    if mtime <= runtime_min_mtime:
                        task_id = _looks_like_task_id(entry.name)
                        if task_id is None or task_id not in active:
                            yield Path(entry.path), True, task_id
        except OSError:
            LOGGER.exception("扫描运行时临时目录失败: %s", scratch)


def active_task_ids_from_monitor(db_url: Optional[str] = None, *, timeout: float = 5.0) -> Set[str]:
    """查询 monitor 库中排队/运行中的任务集合，失败时返回空集合并告警。"""
    import psycopg2

    url = os.environ.get("VBIO_MONITOR_DATABASE_URL") if db_url is None else db_url
    if not url:
        LOGGER.warning("VBIO_MONITOR_DATABASE_URL 未配置，跳过活动任务保护（仅按 mtime 判定）")
        return set()
    try:
        with contextlib.closing(psycopg2.connect(url, connect_timeout=int(timeout))) as conn, conn:
            with conn.cursor() as cur:
                cur.execute("set local role service_role")
                cur.execute("set local statement_timeout = '10s'")
                cur.execute(
                    "select task_id from public.monitor_tasks_current "
                    "where state_bucket in ('queued', 'running')"
                )
                return {str(row[0]) for row in cur.fetchall()}
    except Exception:
        LOGGER.exception("查询活动任务失败，仅按 mtime 判定")
        return set()


def purge_stale_msa_cache(
    retention_days: Optional[int] = None,
    *,
    cache_dir: Union[str, Path, None] = None,
    dry_run: bool = False,
) -> CleanupStats:
    """清理 MSA(a3m) 序列缓存中超过保留期的文件。"""
    retention_days = MSA_CACHE_RETENTION_DAYS if retention_days is None else int(retention_days)
    cache = Path(cache_dir) if cache_dir is not None else Path(VBIO_MSA_CACHE_DIR)
    min_mtime = time.time() - retention_days * 86400.0
    stats = CleanupStats()
    if not cache.is_dir():
        return stats
    LOGGER.info("MSA 缓存清理开始（retention_days=%s, dry_run=%s）：%s", retention_days, dry_run, cache)
    try:
        with os.scandir(cache) as it:
            for entry in it:
                if not entry.is_file(follow_symlinks=False):
                    continue
                try:
                    if entry.stat().st_mtime > min_mtime:
                        continue
                    freed = entry.stat().st_size
                except OSError:
                    continue
                path = Path(entry.path)
                stats.scanned_files += 1
                if not dry_run:
                    try:
                        path.unlink()
                    except OSError:
                        LOGGER.warning("删除失败，已跳过: %s", path)
                        continue
                stats.deleted_files += 1
                stats.freed_bytes += freed
    except OSError:
        LOGGER.exception("扫描 MSA 缓存目录失败: %s", cache)
    action = "dry-run 统计" if dry_run else "清理完成"
    LOGGER.info(
        "%s：MSA 缓存文件 %d，%s %.2f GB（共扫描 %d 项）",
        action, stats.deleted_files,
        "将释放约" if dry_run else "实际释放约",
        stats.freed_bytes / (1024 ** 3),
        stats.scanned_files,
    )
    return stats


def purge_stale_task_results(
    retention_days: Optional[int] = None,
    *,
    results_base_dir: Union[str, Path, None] = None,
    scratch_dir: Union[str, Path, None] = None,
    active_task_ids: Optional[Set[str]] = None,
    dry_run: bool = False,
) -> CleanupStats:
    """清理超过保留期的任务结果文件。"""
    retention_days = RESULTS_RETENTION_DAYS if retention_days is None else int(retention_days)
    active = set(active_task_ids) if active_task_ids is not None else active_task_ids_from_monitor()
    if results_base_dir is None and scratch_dir is None:
        storage = task_storage()
        results_base, scratch = storage.results.root(), storage.scratch.root()
    else:
        results_base = (
            Path(results_base_dir) if results_base_dir is not None
            else task_storage().results.root())
        scratch = (
            Path(scratch_dir) if scratch_dir is not None
            else results_base / ScratchArea.DEFAULT_DIRNAME)

    min_mtime = time.time() - retention_days * 86400.0
    stats = CleanupStats()
    LOGGER.info(
        "任务结果清理开始（retention_days=%s, dry_run=%s, 活动任务=%d）：%s、%s",
        retention_days, dry_run, len(active), results_base, scratch,
    )

    seen: Set[Path] = set()
    candidates = []
    for path, is_dir, task_id in _path_collector(results_base, scratch, min_mtime, active):
        resolved = path.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        candidates.append((path, is_dir, task_id))
    for path, is_dir, _task_id in candidates:
        if is_dir:
            stats.scanned_dirs += 1
            freed = _dir_size(path)
        else:
            stats.scanned_files += 1
            try:
                freed = path.stat().st_size
            except OSError:
                freed = 0
        if not dry_run:
            try:
                if is_dir:
                    shutil.rmtree(path)
                else:
                    path.unlink()
            except OSError:
                LOGGER.warning("删除失败，已跳过: %s", path)
                continue
        if is_dir:
            stats.deleted_dirs += 1
        else:
            stats.deleted_files += 1
        stats.freed_bytes += freed
        LOGGER.debug(
            "%s %s（约 %.1f MB）",
            "将删除" if dry_run else "已删除",
            path,
            freed / (1024 * 1024),
        )

    action = "dry-run 统计" if dry_run else "清理完成"
    LOGGER.info(
        "%s：zip %d、目录 %d，%s %.2f GB（共扫描 %d 项候选）",
        action, stats.deleted_files, stats.deleted_dirs,
        "将释放约" if dry_run else "实际释放约",
        stats.freed_bytes / (1024 ** 3),
        stats.scanned_files + stats.scanned_dirs,
    )
    return stats


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.monitoring.result_cleanup",
        description="清理超过保留期的 V-Bio 任务结果文件（zip / 中间树 / 泄漏临时目录）。",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dry-run", action="store_true", help="只统计可删除项与预计释放空间，不删除")
    group.add_argument("--run", action="store_true", help="实际执行清理")
    parser.add_argument(
        "--retention-days", type=int, default=None,
        help=f"保留天数（默认取环境变量 RESULTS_RETENTION_DAYS，当前为 {RESULTS_RETENTION_DAYS}）",
    )
    parser.add_argument("--verbose", action="store_true", help="逐条打印每个被扫描/删除的路径")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    task_stats = purge_stale_task_results(args.retention_days, dry_run=args.dry_run)
    msa_stats = purge_stale_msa_cache(dry_run=args.dry_run)
    LOGGER.info(
        "%s 汇总：任务结果 zip %d/目录 %d + MSA 缓存 %d，共 %s %.2f GB",
        "dry-run 统计" if args.dry_run else "清理完成",
        task_stats.deleted_files, task_stats.deleted_dirs, msa_stats.deleted_files,
        "将释放约" if args.dry_run else "实际释放约",
        (task_stats.freed_bytes + msa_stats.freed_bytes) / (1024 ** 3),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())