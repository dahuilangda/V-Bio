from __future__ import annotations

import ast
import json
import threading
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import yaml
import math


def parse_bool(value: Optional[str], default: bool = False) -> bool:
    return coerce_bool(value, default)


def to_finite_float(value):
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if math.isfinite(parsed) else None


def normalize_peptide_design_mode(raw) -> str:
    token = str(raw or "").strip().lower()
    if token in {"linear"}:
        return "linear"
    if token in {"cyclic", "cycle", "ring"}:
        return "cyclic"
    if token in {"bicyclic", "bicycle", "bi-cyclic"}:
        return "bicyclic"
    return "linear"


def error_payload(message: str, details=None) -> dict:
    from backend.core import config
    if details is not None and config.EXPOSE_ERROR_DETAILS:
        return {'error': message, 'details': str(details)}
    return {'error': message}


TASK_COMPLETED_STATUS = "Task completed successfully."
TASK_COMPLETED_WITH_WARNINGS_STATUS = "Task completed with warnings."


def completed_task_status(warnings=None) -> str:
    return TASK_COMPLETED_WITH_WARNINGS_STATUS if warnings else TASK_COMPLETED_STATUS


def json_object_body(req) -> Optional[dict]:
    """JSON object body of a request: {} for an empty body, None when the body
    is not a JSON object."""
    if not req.get_data(as_text=True).strip():
        return {}
    parsed = req.get_json(silent=True)
    return parsed if isinstance(parsed, dict) else None


def coerce_bool(value: Any, default: bool = False) -> bool:
    """Type-rich bool parser for task/payload values (bool, int, float, str).

    Single source of truth shared by the Celery worker and the prediction subprocess so
    flags like low_vram resolve identically in both. Unknown strings fall back to ``default``.
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "on"}:
        return True
    if text in {"0", "false", "no", "n", "off"}:
        return False
    return default


def is_msa_disabled(value: Any) -> bool:
    """Return whether a YAML MSA value explicitly requests no MSA generation."""
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)):
        return value == 0
    if isinstance(value, str):
        return value.strip().lower() in {"0", "empty", "none", "null"}
    return False


def parse_int(value: Optional[str], default: Optional[int] = None) -> Optional[int]:
    if value is None or value == '':
        return default
    try:
        return int(value)
    except ValueError:
        return default


def sanitize_label(label: Optional[str], fallback: str) -> str:
    text = (label or "").strip() or fallback
    safe = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in text)
    return safe or fallback


def normalize_chain_id_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [text for text in (str(item).strip() for item in value if item is not None) if text]
    normalized = str(value).strip()
    return [normalized] if normalized else []


def template_chain_id_list(value: Any) -> list[str]:
    if isinstance(value, str) and value.strip().startswith("["):
        try:
            value = ast.literal_eval(value.strip())
        except (SyntaxError, ValueError):
            pass
    return normalize_chain_id_list(value)


class ProteinMsaMode(str, Enum):
    EXTERNAL = "external"
    DISABLED = "disabled"
    PROVIDED = "provided"


@dataclass(frozen=True)
class ProteinMsaPolicy:
    chain_ids: Tuple[str, ...]
    sequence: str
    mode: ProteinMsaMode
    value: Any = None


def classify_protein_msa(value: Any) -> ProteinMsaMode:
    if is_msa_disabled(value):
        return ProteinMsaMode.DISABLED
    if isinstance(value, (bool, int, float)):
        return ProteinMsaMode.EXTERNAL
    if value is None or (isinstance(value, str) and not value.strip()):
        return ProteinMsaMode.EXTERNAL
    return ProteinMsaMode.PROVIDED


def extract_protein_msa_policies(yaml_content: str) -> list[ProteinMsaPolicy]:
    if not yaml_content.strip():
        return []
    yaml_data = yaml.safe_load(yaml_content) or {}
    if not isinstance(yaml_data, dict):
        return []
    sequences = yaml_data.get('sequences')
    if not isinstance(sequences, list):
        return []

    policies: list[ProteinMsaPolicy] = []
    for item in sequences:
        if not isinstance(item, dict):
            continue
        protein = item.get('protein')
        if not isinstance(protein, dict):
            continue
        value = protein.get('msa')
        policies.append(
            ProteinMsaPolicy(
                chain_ids=tuple(normalize_chain_id_list(protein.get('id'))),
                sequence=str(protein.get('sequence') or '').strip(),
                mode=classify_protein_msa(value),
                value=value,
            )
        )
    return policies


def infer_use_msa_server_from_yaml_text(yaml_content: str) -> bool:
    return any(
        policy.mode is ProteinMsaMode.EXTERNAL
        for policy in extract_protein_msa_policies(yaml_content)
    )


def extract_template_meta_from_yaml(yaml_content: str) -> Dict[str, Dict]:
    yaml_data = yaml.safe_load(yaml_content) or {}
    if not isinstance(yaml_data, dict):
        return {}

    template_entries = yaml_data.get('templates')
    if not isinstance(template_entries, list):
        return {}

    metadata_by_file: Dict[str, Dict] = {}
    for entry in template_entries:
        if not isinstance(entry, dict):
            continue
        path_ref = entry.get('cif') or entry.get('mmcif') or entry.get('pdb')
        if not path_ref:
            continue
        file_name = Path(str(path_ref)).name
        if not file_name:
            continue

        fmt = 'pdb' if 'pdb' in entry else 'cif'
        template_chain_id = entry.get('template_id') or entry.get('template_chain_id')
        target_chain_ids = normalize_chain_id_list(
            entry.get('chain_id') or entry.get('target_chain_ids') or entry.get('chain_ids')
        )
        metadata_by_file[file_name] = {
            'format': fmt,
            'template_chain_id': template_chain_id_list(template_chain_id) or None,
            'target_chain_ids': target_chain_ids,
        }
    return metadata_by_file


def load_progress(redis_key: str, *, get_redis_client_fn, logger) -> Optional[Dict]:
    try:
        redis_client = get_redis_client_fn()
        raw = redis_client.get(redis_key)
        if not raw:
            return None
        return json.loads(raw)
    except Exception as exc:
        logger.warning('Failed to read progress from redis: %s', exc)
        return None


# The Celery inspect broadcast costs ~1s round-trip; on the submit path that was a fixed
# latency tax on every /predict and /api/boltz2score. Cache probe results briefly — queue
# topology changes on the scale of minutes, not seconds.
_WORKER_QUEUE_CACHE_SECONDS = 5.0
_worker_queue_probe_cache: Dict[str, Tuple[float, bool]] = {}
_worker_queue_cache_lock = threading.Lock()


def has_worker_for_queue(queue_name: str, *, celery_app, logger) -> bool:
    with _worker_queue_cache_lock:
        cached = _worker_queue_probe_cache.get(queue_name)
    if cached and (time.monotonic() - cached[0]) < _WORKER_QUEUE_CACHE_SECONDS:
        return cached[1]
    try:
        inspector = celery_app.control.inspect(timeout=1.0)
        active_queues = inspector.active_queues() or {}
        for queues in active_queues.values():
            if not isinstance(queues, list):
                continue
            for queue in queues:
                queue_token = str((queue or {}).get('name') or '').strip()
                if queue_token == queue_name:
                    result = True
                    with _worker_queue_cache_lock:
                        _worker_queue_probe_cache[queue_name] = (time.monotonic(), result)
                    return result
        if active_queues:
            # Workers answered; none of them serves this queue — a confirmed absence.
            result = False
            with _worker_queue_cache_lock:
                _worker_queue_probe_cache[queue_name] = (time.monotonic(), result)
            return result
        # No worker answered at all: confirmed empty cluster, keep the honest False.
        with _worker_queue_cache_lock:
            _worker_queue_probe_cache[queue_name] = (time.monotonic(), False)
        return False
    except Exception as exc:
        # A probe FAILURE (broker/Celery blip) is not evidence of "no worker" — returning
        # False here misreported healthy clusters as offline and 503-rejected legitimate
        # submits. Be permissive: the task queues in Redis and runs when a worker picks
        # it up. Not cached, so the next submit re-probes.
        logger.warning('Failed to inspect Celery worker queues (allowing enqueue): %s', exc)
        return True
