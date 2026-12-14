"""One-shot: refresh ipSAE and PAE from the archive and record the seed and MSA mode a finished task ran with."""
import json
import logging
import re
import sys
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple, Optional

import psycopg2
import yaml

from backend.core.config import RESULTS_BASE_DIR
from backend.monitoring.database_url import monitor_database_url
from backend.runtime.backends import structure_backend
from backend.services.result_archive import ResultArchiveService

ARCHIVE_KEYS = ('pae_matrix', 'pae_chain_bounds')
METRIC_KEYS = ('pae', 'complex_pae', 'complex_pde', 'pair_ipsae', 'ipsae_protein_to_ligand',
               'ipsae_ligand_to_protein', 'ipsae_official_max', 'protein_to_ligand_ipsae',
               'ligand_to_protein_ipsae', 'ligand_ipsae_max', 'ipsae_dom', 'chain_ids', 'chain_pair_iptm')
ENGINE_IDS = ('boltz', 'alphafold3', 'protenix', 'mol1', 'esmfold2')
SEED_DIR = re.compile(r'seed[-_](\d+)')

svc = ResultArchiveService.__new__(ResultArchiveService)
svc._compact_metrics_cache = {}
svc._compact_metrics_lock = threading.Lock()
svc.logger = logging.getLogger('backfill')
lock = threading.Lock()
updated = []
local = threading.local()


class TaskRow(NamedTuple):
    task_id: str
    backend: str
    confidence: dict
    seed: Optional[int]
    has_msa_mode: bool


def db():
    if not hasattr(local, 'conn'):
        local.conn = psycopg2.connect(monitor_database_url(), application_name='vbio-run-settings-backfill')
        local.conn.autocommit = True
    return local.conn


def select_rows(requested):
    scope = "backend = ANY(%s::text[]) AND task_state = 'SUCCESS' AND "
    params = [list(ENGINE_IDS)]
    if requested:
        scope += "(project_id::text = ANY(%s::text[]) OR task_id = ANY(%s::text[]))"
        params += [requested, requested]
    else:
        scope += ("(NOT confidence ? 'pair_ipsae' OR seed IS NULL "
                  "OR NOT properties->'__vbio_input_options_v1' ? 'msaMode')")
    conn = psycopg2.connect(monitor_database_url(), application_name='vbio-run-settings-backfill-plan')
    try:
        with conn.cursor() as cur:
            cur.execute("SET ROLE service_role")
            cur.execute(
                "SELECT task_id, backend, confidence, seed, properties->'__vbio_input_options_v1' ? 'msaMode' "
                f"FROM project_tasks WHERE {scope} ORDER BY created_at",
                params)
            return [TaskRow(row[0], row[1], row[2] or {}, row[3], row[4]) for row in cur.fetchall()]
    finally:
        conn.close()


def archive_seed(names):
    seeds = {int(match.group(1)) for name in names if (match := SEED_DIR.search(name))}
    return min(seeds) if seeds else None


def archive_msa_mode(task_id, backend, archive):
    records = sorted(name for name in archive.namelist() if name.count('/') == 1 and name.endswith('/input.yaml'))
    if not records:
        return None
    document = yaml.safe_load(archive.read(records[0])) or {}
    for entity in document.get('sequences') or []:
        protein = entity.get('protein') if isinstance(entity, dict) else None
        if isinstance(protein, dict) and task_id in str(protein.get('msa') or ''):
            del protein['msa']
    return structure_backend(backend).msa_mode_label(yaml.safe_dump(document), 'auto')


def archive_settings(row, archive):
    seed = archive_seed(archive.namelist()) if row.seed is None else None
    msa_mode = None if row.has_msa_mode else archive_msa_mode(row.task_id, row.backend, archive)
    return seed, msa_mode


def stale_keys(confidence):
    keys = [key for key in ARCHIVE_KEYS if key in confidence]
    if confidence.get('complex_pde') is not None and confidence.get('complex_pde') == confidence.get('pair_pae'):
        keys.append('complex_pde')
    return keys


def refresh(row):
    zip_path = Path(RESULTS_BASE_DIR) / f'{row.task_id}_results.zip'
    if not zip_path.exists():
        return 'missing'
    try:
        compact = svc._extract_compact_prediction_metrics_from_zip(str(zip_path))
        if not compact:
            return 'empty'
        with zipfile.ZipFile(zip_path) as archive:
            seed, msa_mode = archive_settings(row, archive)
        payload = {key: value for key, value in compact.items() if key not in ARCHIVE_KEYS}
        with db().cursor() as cur:
            cur.execute("SET ROLE service_role")
            cur.execute(
                "UPDATE project_tasks SET "
                "confidence = (COALESCE(confidence, '{}'::jsonb) - %s::text[]) || %s::jsonb, "
                "seed = COALESCE(seed, %s), "
                "properties = CASE WHEN %s::text IS NULL THEN properties ELSE "
                "COALESCE(properties, '{}'::jsonb) || jsonb_build_object('__vbio_input_options_v1', "
                "COALESCE(properties->'__vbio_input_options_v1', '{}'::jsonb) || jsonb_build_object('msaMode', %s::text)) END "
                "WHERE task_id = %s AND task_state = 'SUCCESS'",
                (stale_keys(row.confidence), json.dumps(payload, ensure_ascii=False),
                 seed, msa_mode, msa_mode, row.task_id))
        with lock:
            updated.append(row.task_id)
        return 'updated'
    except Exception as exc:
        print('fail:', row.task_id, str(exc)[:120], flush=True)
        return 'fail'


def sync_project_snapshots():
    with db().cursor() as cur:
        cur.execute("SET ROLE service_role")
        cur.execute(
            "UPDATE projects p SET confidence = (COALESCE(p.confidence, '{}'::jsonb) - %s::text[]) || COALESCE(("
            "SELECT jsonb_object_agg(key, value) FROM jsonb_each(t.confidence) WHERE key = ANY(%s::text[])), '{}'::jsonb) "
            "FROM project_tasks t WHERE t.task_id = p.task_id AND t.task_id = ANY(%s::text[])",
            (list(METRIC_KEYS), list(METRIC_KEYS), updated))
        print(f'project snapshots synced: {cur.rowcount}', flush=True)


def main():
    rows = select_rows([arg for arg in sys.argv[1:] if not arg.startswith('-')])
    print(f'{len(rows)} rows', flush=True)
    counts = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for status in pool.map(refresh, rows):
            counts[status] = counts.get(status, 0) + 1
    print(counts, flush=True)
    sync_project_snapshots()


if __name__ == '__main__':
    main()
