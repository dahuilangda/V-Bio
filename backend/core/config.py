"""Central config shared by the API server and Celery workers."""
import os
import re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]


def _parse_gpu_device_ids(raw_value: str | None) -> list[int] | None:
    """Parse a comma/space separated GPU list from environment variables."""
    if not raw_value:
        return None

    tokens = [token.strip() for token in re.split(r"[\s,]+", raw_value) if token.strip()]
    if not tokens:
        return None

    devices: list[int] = []
    seen: set[int] = set()
    for token in tokens:
        try:
            device = int(token)
        except ValueError:
            continue

        if device not in seen:
            seen.add(device)
            devices.append(device)

    return devices or None


def _parse_int_env(name: str, default: int, minimum: int | None = None) -> int:
    raw_value = os.environ.get(name)
    if raw_value is None or str(raw_value).strip() == "":
        value = default
    else:
        try:
            value = int(str(raw_value).strip())
        except ValueError:
            value = default
    if minimum is not None and value < minimum:
        return minimum
    return value


def _env_bool(name: str, default: bool) -> bool:
    raw_value = os.environ.get(name)
    if raw_value is None or str(raw_value).strip() == "":
        return default
    return str(raw_value).strip().lower() in ("1", "true", "yes", "on")


# 1. 基础设施配置

# Redis & Celery
REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL

# 2. Worker & GPU 配置

# Worker 并发
# 结构上传（PDB/CIF/SDF/MOL2）的请求体硬上限；Flask 超限直接 413。
MAX_UPLOAD_BYTES = _parse_int_env("MAX_UPLOAD_BYTES", 64 * 1024 * 1024, minimum=1024*1024)
# Worker 结果归档上传（/upload_result）的请求体上限，按请求覆盖全局上限。
WORKER_RESULT_UPLOAD_MAX_BYTES = _parse_int_env(
    "WORKER_RESULT_UPLOAD_MAX_BYTES", 32 * 1024 * 1024 * 1024, minimum=MAX_UPLOAD_BYTES
)
# 是否向客户端回显内部异常详情（默认关闭，避免泄露内部路径/主机名）。
EXPOSE_ERROR_DETAILS = os.environ.get("EXPOSE_ERROR_DETAILS", "").strip().lower() in {"1", "true", "yes", "on"}

# boltz2score：GPU 等待上限 1h、推理上限 3h；soft 4.5h（优雅处理）
# 加 hard 5h 封顶 worker 槽位，不影响健康任务。
BOLTZ2SCORE_TASK_SOFT_TIME_LIMIT_SECONDS = _parse_int_env(
    "BOLTZ2SCORE_TASK_SOFT_TIME_LIMIT_SECONDS", 4 * 3600 + 1800, minimum=600
)
BOLTZ2SCORE_TASK_HARD_TIME_LIMIT_SECONDS = _parse_int_env(
    "BOLTZ2SCORE_TASK_HARD_TIME_LIMIT_SECONDS", 5 * 3600, minimum=1200
)
if BOLTZ2SCORE_TASK_HARD_TIME_LIMIT_SECONDS <= BOLTZ2SCORE_TASK_SOFT_TIME_LIMIT_SECONDS + 300:
    # 硬限触发在软限之内会在 SoftTimeLimitExceeded 清理（释放 GPU、拆容器）前 SIGKILL。
    raise RuntimeError(
        "BOLTZ2SCORE_TASK_HARD_TIME_LIMIT_SECONDS must exceed the soft limit by at least 300s "
        f"(soft={BOLTZ2SCORE_TASK_SOFT_TIME_LIMIT_SECONDS}, "
        f"hard={BOLTZ2SCORE_TASK_HARD_TIME_LIMIT_SECONDS})."
    )

# >0 限制并发占用的 GPU 数；<=0 自动使用全部可用 GPU。
MAX_CONCURRENT_TASKS = _parse_int_env("MAX_CONCURRENT_TASKS", -1)

# CPU worker 并发；0 = 自动使用全部 CPU 核心。
CPU_MAX_CONCURRENT_TASKS = _parse_int_env("CPU_MAX_CONCURRENT_TASKS", 0)

# Worker 子进程超时
# 常规单次预测/评分任务默认允许 3 小时。
PREDICTION_SUBPROCESS_TIMEOUT_SECONDS = _parse_int_env(
    "PREDICTION_SUBPROCESS_TIMEOUT_SECONDS",
    3 * 60 * 60,
    minimum=60,
)
# 多肽候选子任务硬超时；<=0 禁用（默认禁用，多任务排队时避免误杀）。
PEPTIDE_CANDIDATE_SUBPROCESS_TIMEOUT_SECONDS = _parse_int_env(
    "PEPTIDE_CANDIDATE_SUBPROCESS_TIMEOUT_SECONDS",
    0,
    minimum=0,
)
# 多肽父任务总超时；<=0 禁用。
PEPTIDE_PARENT_SUBPROCESS_TIMEOUT_SECONDS = _parse_int_env(
    "PEPTIDE_PARENT_SUBPROCESS_TIMEOUT_SECONDS",
    0,
    minimum=0,
)
# 估算父任务超时预算时每轮并行 wave 预留的秒数。
PEPTIDE_PARENT_TIMEOUT_PER_WAVE_SECONDS = _parse_int_env(
    "PEPTIDE_PARENT_TIMEOUT_PER_WAVE_SECONDS",
    30 * 60,
    minimum=60,
)
# 多肽父任务总预算的固定缓冲时间（秒）。
PEPTIDE_PARENT_TIMEOUT_BUFFER_SECONDS = _parse_int_env(
    "PEPTIDE_PARENT_TIMEOUT_BUFFER_SECONDS",
    30 * 60,
    minimum=0,
)
# 多肽候选子任务等待 GPU 的最长时间；<=0 一直等待（多父任务排队时避免误杀）。
PEPTIDE_GPU_ACQUIRE_TIMEOUT_SECONDS = _parse_int_env(
    "PEPTIDE_GPU_ACQUIRE_TIMEOUT_SECONDS",
    0,
    minimum=0,
)

# GPU 设备选择
# 可用 GPU ID 列表（如 "0,1,3"）；未设置时初始化自动探测。
GPU_DEVICE_IDS = _parse_gpu_device_ids(os.environ.get("GPU_DEVICE_IDS"))


# GPU 资源池 Redis 键（由 gpu_manager.py 读写）
GPU_POOL_NAMESPACE = str(os.environ.get("GPU_POOL_NAMESPACE", "") or "").strip()


def _namespaced_gpu_pool_key(base_key: str) -> str:
    if not GPU_POOL_NAMESPACE:
        return base_key
    return f"{base_key}:{GPU_POOL_NAMESPACE}"


# 可用 GPU ID 列表
GPU_POOL_KEY = _namespaced_gpu_pool_key("boltz_gpu_pool:available")
# 有效 GPU ID 集合（防止无效 ID 被释放）
GPU_VALID_SET_KEY = _namespaced_gpu_pool_key("boltz_gpu_pool:valid_gpus")
# 任务 -> GPU 占用哈希
GPU_IN_USE_HASH_KEY = _namespaced_gpu_pool_key("boltz_gpu_pool:in_use")
# 等待 GPU 的非多肽子任务集合（公平调度：普通任务优先于多肽子任务续跑）
GPU_WAITING_NON_PEPTIDE_SET_KEY = _namespaced_gpu_pool_key("boltz_gpu_pool:waiting_non_peptide")
# GPU 设备元数据（gpu_id -> total MiB）；池初始化时写入，运行期只读
GPU_META_HASH_KEY = _namespaced_gpu_pool_key("boltz_gpu_pool:meta")
# 等待 GPU 租约的 MSA search 登记（ZSET：member=owner，score=最近刷新 epoch），
# 与 mmseqs_wrapper 的 WAITING_KEY 一致；软保留判定见 gpu_manager.msa_reservation_blocks。
GPU_MSA_WAITING_ZSET_KEY = _namespaced_gpu_pool_key("boltz_gpu_pool:msa_waiting")
# MSA 软保留：存在存活 MSA 等待方时，长任务持卡达到上限后新的 acquire 让位等待，
# 保证等待中的 MSA search（CPU 回退已禁用）总能拿到下一张空卡。
GPU_MSA_RESERVE_ENABLED = _env_bool("GPU_MSA_RESERVE_ENABLED", True)
GPU_MSA_RESERVE_HOLDER_LIMIT = _parse_int_env("GPU_MSA_RESERVE_HOLDER_LIMIT", 3)
# 等待条目超过该秒数未刷新即视为死条目（wrapper 刷新周期 ≤30s）。
_WAITER_STALE_ENV = os.environ.get("GPU_WAITER_STALE_SECONDS") or os.environ.get("GPU_MSA_WAITER_STALE_SECONDS")
GPU_WAITER_STALE_SECONDS = int(_WAITER_STALE_ENV or "180")
# 高优先级任务等待登记（ZSET：member=task_id，score=最近刷新 epoch）。存在存活
# 高优等待方时，default 任务让出下一张空卡——GPU 等待阶段的插队机制（broker 层
# 的队列优先只解决 dequeue，真正的排队点在共享池 BLPOP）。
GPU_PRIORITY_WAITING_ZSET_KEY = _namespaced_gpu_pool_key("boltz_gpu_pool:priority_waiting")
GPU_PRIORITY_RESERVE_ENABLED = _env_bool("GPU_PRIORITY_RESERVE_ENABLED", True)
# GPU 池常驻自愈（gpu_manager maintain）：周期 reconcile 与孤儿任务容器巡检。
GPU_MAINTENANCE_INTERVAL_SECONDS = _parse_int_env("GPU_MAINTENANCE_INTERVAL_SECONDS", 300)
# 孤儿容器处置策略：report 仅告警；kill 追加 docker rm -f。
GPU_ORPHAN_POLICY = str(os.environ.get("GPU_ORPHAN_POLICY", "report") or "report").strip().lower()
# 容器运行超过该秒数才参与孤儿判定，避免误伤刚启动的任务。
GPU_ORPHAN_MIN_AGE_SECONDS = _parse_int_env("GPU_ORPHAN_MIN_AGE_SECONDS", 1800)
# 磁盘水位守卫（维护循环巡检结果盘）：仅告警，不阻断任务。
DISK_WARN_PERCENT = _parse_int_env("DISK_WARN_PERCENT", 85)
DISK_CRITICAL_PERCENT = _parse_int_env("DISK_CRITICAL_PERCENT", 92)
# 多肽父任务 -> 子任务 Celery ID 注册表前缀
PEPTIDE_SUBTASK_REGISTRY_KEY_PREFIX = "boltz_peptide_subtasks:"


# 3. 应用及 API 设置

# 结果存储
RESULTS_BASE_DIR = os.environ.get("RESULTS_BASE_DIR", "/data/boltz_central_results")

# 任务列表 Excel 异步导出（Celery 队列执行，产物落盘、状态存 Redis）
EXPORTS_BASE_DIR = os.environ.get(
    "EXPORTS_BASE_DIR",
    os.path.join(RESULTS_BASE_DIR, "exports"),
)
# 导出作业记录 TTL（秒）；到期后状态查询 404。
EXPORT_JOB_TTL_SECONDS = _parse_int_env("EXPORT_JOB_TTL_SECONDS", 48 * 3600, minimum=3600)
# 导出产物保留期（秒）；新导出启动时顺带清理过期文件。
EXPORT_FILE_TTL_SECONDS = _parse_int_env("EXPORT_FILE_TTL_SECONDS", 48 * 3600, minimum=3600)
# 单次导出最大任务行数；生产实测可达 1.3 万行。
EXPORT_MAX_TASK_ROWS = _parse_int_env("EXPORT_MAX_TASK_ROWS", 50000, minimum=1)
# 导出请求 JSON body 上限；与 MAX_UPLOAD_BYTES 对齐（1.3 万行导出约 40-52MB）。
EXPORT_REQUEST_MAX_BYTES = _parse_int_env("EXPORT_REQUEST_MAX_BYTES", 64 * 1024 * 1024, minimum=1024 * 1024)

# 任务存储根（backend/runtime/storage 统一解析；临时目录默认 <RESULTS_BASE_DIR>/_runtime_tmp）
WORKER_SHARED_TMP_ROOT = os.environ.get("WORKER_SHARED_TMP_ROOT", "")
VBIO_ASSET_DIR = os.environ.get("VBIO_ASSET_DIR", "/data/vbio_assets")
VBIO_RUNS_DIR = os.environ.get("VBIO_RUNS_DIR", "/data/vbio_runs")
VBIO_STATE_DIR = os.environ.get("VBIO_STATE_DIR", "")

# 任务结果保留与定期清理
# 超期结果按 mtime 判定删除；运行/排队中的任务不受影响。
RESULTS_RETENTION_DAYS = _parse_int_env("RESULTS_RETENTION_DAYS", 90, minimum=1)
# 由 monitor 按下方间隔周期执行文件系统 GC。
RESULTS_CLEANUP_ENABLED = _env_bool("RESULTS_CLEANUP_ENABLED", True)
# 清理间隔（秒）；monitor 启动即先跑一轮。
RESULTS_CLEANUP_INTERVAL_SECONDS = _parse_int_env("RESULTS_CLEANUP_INTERVAL_SECONDS", 6 * 3600, minimum=300)

# MSA 缓存保留期（缓存可整体重建，超期由 monitor 周期删除）
MSA_CACHE_RETENTION_DAYS = _parse_int_env("MSA_CACHE_RETENTION_DAYS", 90, minimum=1)

# 中心 API 地址（Worker 用它上传结果、更新状态）
CENTRAL_API_URL = os.environ.get("CENTRAL_API_URL", "http://localhost:5000")

# 前端网关地址（Worker 侧编排任务用它提交带项目归属的子任务；
# 默认由 FRONTEND_URL 推导，与 verify_designs.py 的 VBIO_GATEWAY_URL 同约定）
VBIO_GATEWAY_URL = os.environ.get(
    "VBIO_GATEWAY_URL",
    (os.environ.get("FRONTEND_URL", "") or "").rstrip("/") + "/vbio-api",
).rstrip("/")

# ColabFold MSA 服务地址；默认值仅本机联调，生产需显式配置。
MSA_SERVER_URL = os.environ.get("MSA_SERVER_URL", "http://localhost:8080")
MSA_SERVER_TIMEOUT_SECONDS = _parse_int_env("MSA_SERVER_TIMEOUT_SECONDS", 1800, minimum=60)

BOLTZ2SCORE_SCRIPT = "/workspace/vbio/capabilities/boltz2score/boltz2score.py"

# ColabFold 服务器缓存目录（用于清理历史任务）
COLABFOLD_JOBS_DIR = os.environ.get(
    "COLABFOLD_JOBS_DIR",
    "/data/colabfold/jobs",
)


# 4. 安全性配置

# 生产环境必须通过环境变量显式设置。
VBIO_API_TOKEN = os.environ.get("VBIO_API_TOKEN", "development-api-token")

# 5. Boltz2 Docker 集成

BOLTZ2_DOCKER_IMAGE = os.environ.get("BOLTZ2_DOCKER_IMAGE", "vbio-boltz2-runtime")  # Shared by boltz2/boltz2score/affinity runtime
VBIO_MSA_CACHE_DIR = os.environ.get("VBIO_MSA_CACHE_DIR", "/data/boltz_msa_cache")  # MSA sequence cache on the /data partition
BOLTZ2_DOCKER_EXTRA_ARGS = os.environ.get("BOLTZ2_DOCKER_EXTRA_ARGS", "")
BOLTZ2_DOCKER_SHM_SIZE = os.environ.get("BOLTZ2_DOCKER_SHM_SIZE", "16g")
BOLTZ2_HOST_CACHE_DIR = os.environ.get("BOLTZ2_HOST_CACHE_DIR", "")
BOLTZ2_CONTAINER_CACHE_DIR = os.environ.get("BOLTZ2_CONTAINER_CACHE_DIR", "/root/.boltz")

# 6. AlphaFold3 Docker 集成

ALPHAFOLD3_DOCKER_IMAGE = os.environ.get("ALPHAFOLD3_DOCKER_IMAGE", "jurgjn/alphafold3:v3.0.2")
ALPHAFOLD3_MODEL_DIR = os.environ.get("ALPHAFOLD3_MODEL_DIR")
ALPHAFOLD3_DATABASE_DIR = os.environ.get("ALPHAFOLD3_DATABASE_DIR")
ALPHAFOLD3_JAX_CACHE_DIR = os.environ.get("ALPHAFOLD3_JAX_CACHE_DIR", "/data/alphafold3/jax_cache")
ALPHAFOLD3_DOCKER_EXTRA_ARGS = os.environ.get("ALPHAFOLD3_DOCKER_EXTRA_ARGS", "")

# 7. Protenix Docker 集成

PROTENIX_DOCKER_IMAGE = os.environ.get(
    "PROTENIX_DOCKER_IMAGE",
    "vbio-protenix-v2-runtime:2.0.0"
)
PROTENIX_MODEL_DIR = os.environ.get("PROTENIX_MODEL_DIR")
# Affinity-head checkpoint (read-only mount; empty = head disabled).
PROTENIX2DOCK_AFFINITY_CKPT = os.environ.get("PROTENIX2DOCK_AFFINITY_CKPT", "")
# Root of the affinity-head training data; the only directory /api/affinity_train accepts paths from.
AFFINITY_TRAINING_DATA_ROOT = os.environ.get("AFFINITY_TRAINING_DATA_ROOT", "/data/affinity_training")
# Form field through which the management gateway names the signed-in user of a forwarded submit.
SUBMITTED_BY_FIELD = "submitted_by"
# Daily /predict submissions per user; <= 0 disables the gate. Requests the gateway forwards count
# against the signed-in user, direct callers against a hash of their token.
TENANT_MAX_DAILY = _parse_int_env("TENANT_MAX_DAILY", 50)

# Task-completion email notifications (optional notify_email at submit).
FRONTEND_URL = os.environ.get("FRONTEND_URL", "")
SMTP_HOST = os.environ.get("SMTP_HOST", "")
SMTP_PORT = _parse_int_env("SMTP_PORT", 465)
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASS = os.environ.get("SMTP_PASS", "")
SMTP_SENDER_NAME = os.environ.get("SMTP_SENDER_NAME", "V-Bio")
# Task-email batching window in seconds; 0 = one immediate email per task.
NOTIFY_DIGEST_WINDOW_SECONDS = _parse_int_env("NOTIFY_DIGEST_WINDOW_SECONDS", 900)
ESMFOLD2_DOCKER_IMAGE = os.environ.get(
    "ESMFOLD2_DOCKER_IMAGE", "vbio-esmfold2-runtime:latest")
ESMFOLD2_HF_CACHE_DIR = os.environ.get("ESMFOLD2_HF_CACHE_DIR", "/data/esmfold2/hf_cache")
MOL1_DOCKER_IMAGE = os.environ.get(
    "MOL1_DOCKER_IMAGE", "vbio-mol1-runtime:1.0.4"
)
MOL1_DATA_DIR = os.environ.get("MOL1_DATA_DIR", "/data/mol1")
MOL1_COMMON_DIR = os.environ.get(
    "MOL1_COMMON_DIR", os.path.join(MOL1_DATA_DIR, "common", "common"))
RFD4_DOCKER_IMAGE = os.environ.get(
    "RFD4_DOCKER_IMAGE", "rfd4-proteina-engine:cu13"
)
RFD4_DATA_DIR = os.environ.get("RFD4_DATA_DIR", "/data/rfd4-proteina")
RFD4_NUM_DESIGNS = _parse_int_env("RFD4_NUM_DESIGNS", 2)
# 覆盖默认 binder contig（默认 "12-22, /0, A1-<靶标长度>"）
RFD4_CONTIG = os.environ.get("RFD4_CONTIG", "")
PROTENIX_MODEL_NAME = os.environ.get("PROTENIX_MODEL_NAME", "protenix-v2")
PROTENIX_SOURCE_DIR = os.environ.get(
    "PROTENIX_SOURCE_DIR",
    str(Path(__file__).resolve().parents[2] / "vendor" / "protenix-source")
)
PROTENIX_DOCKER_EXTRA_ARGS = os.environ.get("PROTENIX_DOCKER_EXTRA_ARGS", "--entrypoint=")
PROTENIX_INFER_EXTRA_ARGS = os.environ.get("PROTENIX_INFER_EXTRA_ARGS", "")
PROTENIX_PYTHON_BIN = os.environ.get("PROTENIX_PYTHON_BIN", "/usr/local/micromamba/envs/protenix/bin/python")
PROTENIX_USE_HOST_USER = os.environ.get("PROTENIX_USE_HOST_USER", "false")
PROTENIX_CONTAINER_APP_DIR = os.environ.get("PROTENIX_CONTAINER_APP_DIR", "/app")
PROTENIX_CONTAINER_MODEL_DIR = os.environ.get("PROTENIX_CONTAINER_MODEL_DIR", "/workspace/model")
PROTENIX_CONTAINER_CHECKPOINT_PATH = os.environ.get("PROTENIX_CONTAINER_CHECKPOINT_PATH", "")
PROTENIX_COMMON_CACHE_DIR = os.environ.get(
    "PROTENIX_COMMON_CACHE_DIR",
    "/data/protenix/common_cache",
)
# Whole-module pickle cache dir (model construction ~80 s without it); empty disables.
PROTENIX_MODULE_CACHE_DIR = os.environ.get(
    "PROTENIX_MODULE_CACHE_DIR",
    "/data/protenix/module_cache",
)

# 8. Nesso Docker 集成

NESSO_DOCKER_IMAGE = os.environ.get("NESSO_DOCKER_IMAGE", "vbio-nesso-runtime:1.0.0")
NESSO_DOCKER_EXTRA_ARGS = os.environ.get("NESSO_DOCKER_EXTRA_ARGS", "")
NESSO_DOCKER_SHM_SIZE = os.environ.get("NESSO_DOCKER_SHM_SIZE", "16g")
NESSO_HOST_CACHE_DIR = os.environ.get("NESSO_HOST_CACHE_DIR", "/data/nesso_cache")
# Boltz2Score 的 Python 环境（离线 oracle 与 D 肽打分库的 site-packages），位于源码树之外
BOLTZ2SCORE_VENV_DIR = os.environ.get("BOLTZ2SCORE_VENV_DIR", "/data/Boltz2Score/.venv")
NESSO_CONTAINER_CACHE_DIR = os.environ.get("NESSO_CONTAINER_CACHE_DIR", "/workspace/nesso-cache")
NESSO_MODEL_REVISION = os.environ.get("NESSO_MODEL_REVISION", "v1.0.0")
NESSO_NO_KERNELS = os.environ.get("NESSO_NO_KERNELS", "true")
NESSO_RECYCLING_STEPS = _parse_int_env("NESSO_RECYCLING_STEPS", 5, minimum=0)
NESSO_NUM_WORKERS = _parse_int_env("NESSO_NUM_WORKERS", 2, minimum=1)
NESSO_PRECISION = os.environ.get("NESSO_PRECISION", "bf16-mixed")


# 9. ESM3 集成 (peptide design proposal engine)
ESM3_SERVER_URL = os.environ.get(
    "ESM3_SERVER_URL", "http://localhost:9333")
ESM3_TIMEOUT_SECONDS = _parse_int_env("ESM3_TIMEOUT_SECONDS", 600, minimum=60)
ESM3_GPU_ID = os.environ.get("ESM3_GPU_ID", "0")
# 二级结构条件 (DSSP: G/H/I/T/E/B/S/C)，按肽长循环平铺；空串关闭条件
ESM3_SS_PROFILE = os.environ.get("ESM3_SS_PROFILE", "H")
# 肽块置于上下文首部（N 端先验）而非尾部（C 端无序先验）
ESM3_PEPTIDE_FIRST = os.environ.get("ESM3_PEPTIDE_FIRST", "false").lower() in (
    "1", "true", "yes", "on")
