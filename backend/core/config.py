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


REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL


MAX_UPLOAD_BYTES = _parse_int_env("MAX_UPLOAD_BYTES", 64 * 1024 * 1024, minimum=1024*1024)
WORKER_RESULT_UPLOAD_MAX_BYTES = _parse_int_env(
    "WORKER_RESULT_UPLOAD_MAX_BYTES", 32 * 1024 * 1024 * 1024, minimum=MAX_UPLOAD_BYTES
)
EXPOSE_ERROR_DETAILS = os.environ.get("EXPOSE_ERROR_DETAILS", "").strip().lower() in {"1", "true", "yes", "on"}

BOLTZ2SCORE_TASK_SOFT_TIME_LIMIT_SECONDS = _parse_int_env(
    "BOLTZ2SCORE_TASK_SOFT_TIME_LIMIT_SECONDS", 4 * 3600 + 1800, minimum=600
)
BOLTZ2SCORE_TASK_HARD_TIME_LIMIT_SECONDS = _parse_int_env(
    "BOLTZ2SCORE_TASK_HARD_TIME_LIMIT_SECONDS", 5 * 3600, minimum=1200
)
if BOLTZ2SCORE_TASK_HARD_TIME_LIMIT_SECONDS <= BOLTZ2SCORE_TASK_SOFT_TIME_LIMIT_SECONDS + 300:
    raise RuntimeError(
        "BOLTZ2SCORE_TASK_HARD_TIME_LIMIT_SECONDS must exceed the soft limit by at least 300s "
        f"(soft={BOLTZ2SCORE_TASK_SOFT_TIME_LIMIT_SECONDS}, "
        f"hard={BOLTZ2SCORE_TASK_HARD_TIME_LIMIT_SECONDS})."
    )

MAX_CONCURRENT_TASKS = _parse_int_env("MAX_CONCURRENT_TASKS", -1)

CPU_MAX_CONCURRENT_TASKS = _parse_int_env("CPU_MAX_CONCURRENT_TASKS", 0)

PREDICTION_SUBPROCESS_TIMEOUT_SECONDS = _parse_int_env(
    "PREDICTION_SUBPROCESS_TIMEOUT_SECONDS",
    3 * 60 * 60,
    minimum=60,
)
PEPTIDE_CANDIDATE_SUBPROCESS_TIMEOUT_SECONDS = _parse_int_env(
    "PEPTIDE_CANDIDATE_SUBPROCESS_TIMEOUT_SECONDS",
    0,
    minimum=0,
)
PEPTIDE_PARENT_SUBPROCESS_TIMEOUT_SECONDS = _parse_int_env(
    "PEPTIDE_PARENT_SUBPROCESS_TIMEOUT_SECONDS",
    0,
    minimum=0,
)
PEPTIDE_PARENT_TIMEOUT_PER_WAVE_SECONDS = _parse_int_env(
    "PEPTIDE_PARENT_TIMEOUT_PER_WAVE_SECONDS",
    30 * 60,
    minimum=60,
)
PEPTIDE_PARENT_TIMEOUT_BUFFER_SECONDS = _parse_int_env(
    "PEPTIDE_PARENT_TIMEOUT_BUFFER_SECONDS",
    30 * 60,
    minimum=0,
)
PEPTIDE_GPU_ACQUIRE_TIMEOUT_SECONDS = _parse_int_env(
    "PEPTIDE_GPU_ACQUIRE_TIMEOUT_SECONDS",
    0,
    minimum=0,
)

GPU_DEVICE_IDS = _parse_gpu_device_ids(os.environ.get("GPU_DEVICE_IDS"))


GPU_POOL_NAMESPACE = str(os.environ.get("GPU_POOL_NAMESPACE", "") or "").strip()


def _namespaced_gpu_pool_key(base_key: str) -> str:
    if not GPU_POOL_NAMESPACE:
        return base_key
    return f"{base_key}:{GPU_POOL_NAMESPACE}"


GPU_POOL_KEY = _namespaced_gpu_pool_key("boltz_gpu_pool:available")
GPU_VALID_SET_KEY = _namespaced_gpu_pool_key("boltz_gpu_pool:valid_gpus")
GPU_IN_USE_HASH_KEY = _namespaced_gpu_pool_key("boltz_gpu_pool:in_use")
GPU_WAITING_ZSET_KEY = _namespaced_gpu_pool_key("boltz_gpu_pool:waiting")
GPU_META_HASH_KEY = _namespaced_gpu_pool_key("boltz_gpu_pool:meta")
GPU_MSA_WAITING_ZSET_KEY = _namespaced_gpu_pool_key("boltz_gpu_pool:msa_waiting")
GPU_MSA_RESERVE_ENABLED = _env_bool("GPU_MSA_RESERVE_ENABLED", True)
GPU_MSA_RESERVE_HOLDER_LIMIT = _parse_int_env("GPU_MSA_RESERVE_HOLDER_LIMIT", 3)
_WAITER_STALE_ENV = os.environ.get("GPU_WAITER_STALE_SECONDS") or os.environ.get("GPU_MSA_WAITER_STALE_SECONDS")
GPU_WAITER_STALE_SECONDS = int(_WAITER_STALE_ENV or "180")
GPU_WAITING_META_KEY = _namespaced_gpu_pool_key("boltz_gpu_pool:waiting_meta")
GPU_OWNER_SERVED_KEY = _namespaced_gpu_pool_key("boltz_gpu_pool:owner_served")
GPU_DESIGN_RUNS_KEY = _namespaced_gpu_pool_key("boltz_gpu_pool:design_runs")
GPU_MAINTENANCE_INTERVAL_SECONDS = _parse_int_env("GPU_MAINTENANCE_INTERVAL_SECONDS", 300)
GPU_ORPHAN_POLICY = str(os.environ.get("GPU_ORPHAN_POLICY", "report") or "report").strip().lower()
GPU_ORPHAN_MIN_AGE_SECONDS = _parse_int_env("GPU_ORPHAN_MIN_AGE_SECONDS", 1800)
DISK_WARN_PERCENT = _parse_int_env("DISK_WARN_PERCENT", 85)
DISK_CRITICAL_PERCENT = _parse_int_env("DISK_CRITICAL_PERCENT", 92)
PEPTIDE_SUBTASK_REGISTRY_KEY_PREFIX = "boltz_peptide_subtasks:"


RESULTS_BASE_DIR = os.environ.get("RESULTS_BASE_DIR", "/data/boltz_central_results")

EXPORTS_BASE_DIR = os.environ.get(
    "EXPORTS_BASE_DIR",
    os.path.join(RESULTS_BASE_DIR, "exports"),
)
EXPORT_JOB_TTL_SECONDS = _parse_int_env("EXPORT_JOB_TTL_SECONDS", 48 * 3600, minimum=3600)
EXPORT_FILE_TTL_SECONDS = _parse_int_env("EXPORT_FILE_TTL_SECONDS", 48 * 3600, minimum=3600)
EXPORT_MAX_TASK_ROWS = _parse_int_env("EXPORT_MAX_TASK_ROWS", 50000, minimum=1)
EXPORT_REQUEST_MAX_BYTES = _parse_int_env("EXPORT_REQUEST_MAX_BYTES", 64 * 1024 * 1024, minimum=1024 * 1024)

WORKER_SHARED_TMP_ROOT = os.environ.get("WORKER_SHARED_TMP_ROOT", "")
VBIO_ASSET_DIR = os.environ.get("VBIO_ASSET_DIR", "/data/vbio_assets")
VBIO_RUNS_DIR = os.environ.get("VBIO_RUNS_DIR", "/data/vbio_runs")
VBIO_STATE_DIR = os.environ.get("VBIO_STATE_DIR", "")

RESULTS_RETENTION_DAYS = _parse_int_env("RESULTS_RETENTION_DAYS", 90, minimum=1)
RESULTS_CLEANUP_ENABLED = _env_bool("RESULTS_CLEANUP_ENABLED", True)
RESULTS_CLEANUP_INTERVAL_SECONDS = _parse_int_env("RESULTS_CLEANUP_INTERVAL_SECONDS", 6 * 3600, minimum=300)

MSA_CACHE_RETENTION_DAYS = _parse_int_env("MSA_CACHE_RETENTION_DAYS", 90, minimum=1)

CENTRAL_API_URL = os.environ.get("CENTRAL_API_URL", "http://localhost:5000")

VBIO_GATEWAY_URL = os.environ.get(
    "VBIO_GATEWAY_URL",
    (os.environ.get("FRONTEND_URL", "") or "").rstrip("/") + "/vbio-api",
).rstrip("/")

MSA_SERVER_URL = os.environ.get("MSA_SERVER_URL", "http://localhost:8080")
MSA_SERVER_TIMEOUT_SECONDS = _parse_int_env("MSA_SERVER_TIMEOUT_SECONDS", 1800, minimum=60)

BOLTZ2SCORE_SCRIPT = "/workspace/vbio/capabilities/boltz2score/boltz2score.py"

COLABFOLD_JOBS_DIR = os.environ.get(
    "COLABFOLD_JOBS_DIR",
    "/data/colabfold/jobs",
)


VBIO_API_TOKEN = os.environ.get("VBIO_API_TOKEN", "development-api-token")


BOLTZ2_DOCKER_IMAGE = os.environ.get("BOLTZ2_DOCKER_IMAGE", "vbio-boltz2-runtime")
VBIO_MSA_CACHE_DIR = os.environ.get("VBIO_MSA_CACHE_DIR", "/data/boltz_msa_cache")
BOLTZ2_DOCKER_EXTRA_ARGS = os.environ.get("BOLTZ2_DOCKER_EXTRA_ARGS", "")
BOLTZ2_DOCKER_SHM_SIZE = os.environ.get("BOLTZ2_DOCKER_SHM_SIZE", "16g")
BOLTZ2_HOST_CACHE_DIR = os.environ.get("BOLTZ2_HOST_CACHE_DIR", "")
BOLTZ2_CONTAINER_CACHE_DIR = os.environ.get("BOLTZ2_CONTAINER_CACHE_DIR", "/root/.boltz")


ALPHAFOLD3_DOCKER_IMAGE = os.environ.get("ALPHAFOLD3_DOCKER_IMAGE", "jurgjn/alphafold3:v3.0.2")
ALPHAFOLD3_MODEL_DIR = os.environ.get("ALPHAFOLD3_MODEL_DIR")
ALPHAFOLD3_DATABASE_DIR = os.environ.get("ALPHAFOLD3_DATABASE_DIR")
ALPHAFOLD3_JAX_CACHE_DIR = os.environ.get("ALPHAFOLD3_JAX_CACHE_DIR", "/data/alphafold3/jax_cache")
ALPHAFOLD3_DOCKER_EXTRA_ARGS = os.environ.get("ALPHAFOLD3_DOCKER_EXTRA_ARGS", "")


PROTENIX_DOCKER_IMAGE = os.environ.get(
    "PROTENIX_DOCKER_IMAGE",
    "vbio-protenix-v2-runtime:2.0.0"
)
PROTENIX_MODEL_DIR = os.environ.get("PROTENIX_MODEL_DIR")
PROTENIX2DOCK_AFFINITY_CKPT = os.environ.get("PROTENIX2DOCK_AFFINITY_CKPT", "")
AFFINITY_TRAINING_DATA_ROOT = os.environ.get("AFFINITY_TRAINING_DATA_ROOT", "/data/affinity_training")
TENANT_MAX_DAILY = _parse_int_env("TENANT_MAX_DAILY", 50)

FRONTEND_URL = os.environ.get("FRONTEND_URL", "")
SMTP_HOST = os.environ.get("SMTP_HOST", "")
SMTP_PORT = _parse_int_env("SMTP_PORT", 465)
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASS = os.environ.get("SMTP_PASS", "")
SMTP_SENDER_NAME = os.environ.get("SMTP_SENDER_NAME", "V-Bio")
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
RFD4_CONTIG = os.environ.get("RFD4_CONTIG", "")
RFD4_HF_ENDPOINT = os.environ.get("RFD4_HF_ENDPOINT", "")
RFD4_DOCKER_NETWORK = os.environ.get("RFD4_DOCKER_NETWORK", "none")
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
PROTENIX_MODULE_CACHE_DIR = os.environ.get(
    "PROTENIX_MODULE_CACHE_DIR",
    "/data/protenix/module_cache",
)


NESSO_DOCKER_IMAGE = os.environ.get("NESSO_DOCKER_IMAGE", "vbio-nesso-runtime:1.0.0")
NESSO_DOCKER_EXTRA_ARGS = os.environ.get("NESSO_DOCKER_EXTRA_ARGS", "")
NESSO_DOCKER_SHM_SIZE = os.environ.get("NESSO_DOCKER_SHM_SIZE", "16g")
NESSO_HOST_CACHE_DIR = os.environ.get("NESSO_HOST_CACHE_DIR", "/data/nesso_cache")
NESSO_CONTAINER_CACHE_DIR = os.environ.get("NESSO_CONTAINER_CACHE_DIR", "/workspace/nesso-cache")
NESSO_MODEL_REVISION = os.environ.get("NESSO_MODEL_REVISION", "v1.0.0")
NESSO_NO_KERNELS = os.environ.get("NESSO_NO_KERNELS", "true")
NESSO_RECYCLING_STEPS = _parse_int_env("NESSO_RECYCLING_STEPS", 5, minimum=0)
NESSO_NUM_WORKERS = _parse_int_env("NESSO_NUM_WORKERS", 2, minimum=1)
NESSO_PRECISION = os.environ.get("NESSO_PRECISION", "bf16-mixed")


ESM3_TASK_TIMEOUT_SECONDS = _parse_int_env("ESM3_TASK_TIMEOUT_SECONDS", 600, minimum=60)
ESM3_IDLE_RELEASE_SECONDS = _parse_int_env("ESM3_IDLE_RELEASE_SECONDS", 600, minimum=5)
ESM3_SS_PROFILE = os.environ.get("ESM3_SS_PROFILE", "H")
ESM3_PEPTIDE_FIRST = os.environ.get("ESM3_PEPTIDE_FIRST", "false").lower() in (
    "1", "true", "yes", "on")
