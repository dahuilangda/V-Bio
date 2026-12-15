"""One-shot: refresh ipSAE and PAE from the archive and record the seed and MSA mode a finished task ran with."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import re
import threading
from typing import NamedTuple, Optional
import zipfile

import psycopg2
import yaml

from backend.core.config import RESULTS_BASE_DIR
from backend.monitoring.database_url import monitor_database_url
from backend.runtime.backends import structure_backend
from backend.services.result_archive import ResultArchiveService

APPLICATION_NAME = 'vbio-run-settings-backfill'
WORKERS = 4
ARCHIVE_KEYS = ('pae_matrix', 'pae_chain_bounds')
METRIC_KEYS = ('pae', 'complex_pae', 'complex_pde', 'pair_ipsae', 'ipsae_protein_to_ligand',
               'ipsae_ligand_to_protein', 'ipsae_official_max', 'protein_to_ligand_ipsae',
               'ligand_to_protein_ipsae', 'ligand_ipsae_max', 'ipsae_dom', 'chain_ids', 'chain_pair_iptm')
ENGINE_IDS = ('boltz', 'alphafold3', 'protenix', 'mol1', 'esmfold2')
SEED_DIR = re.compile(r'seed[-_](\d+)')
logger = logging.getLogger(__name__)


class TaskRow(NamedTuple):
    task_id: str
    backend: str
    confidence: dict
    seed: Optional[int]
    has_msa_mode: bool


def connect(application_name):
    conn = psycopg2.connect(monitor_database_url(), application_name=application_name)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SET ROLE service_role")
    return conn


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


class RunSettingsBackfill:
    def __init__(self, targets):
        self.targets = targets
        self.service = ResultArchiveService.standalone()
        self.updated = []
        self.lock = threading.Lock()
        self.local = threading.local()

    def db(self):
        if not hasattr(self.local, 'conn'):
            self.local.conn = connect(APPLICATION_NAME)
        return self.local.conn

    def select_rows(self):
        scope = "backend = ANY(%s::text[]) AND task_state = 'SUCCESS' AND "
        params = [list(ENGINE_IDS)]
        if self.targets:
            scope += "(project_id::text = ANY(%s::text[]) OR task_id = ANY(%s::text[]))"
            params += [self.targets, self.targets]
        else:
            scope += ("(NOT confidence ? 'pair_ipsae' OR seed IS NULL "
                      "OR NOT properties->'__vbio_input_options_v1' ? 'msaMode')")
        conn = connect(f'{APPLICATION_NAME}-plan')
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT task_id, backend, confidence, seed, properties->'__vbio_input_options_v1' ? 'msaMode' "
                    f"FROM project_tasks WHERE {scope} ORDER BY created_at",
                    params)
                return [TaskRow(row[0], row[1], row[2] or {}, row[3], row[4]) for row in cur.fetchall()]
        finally:
            conn.close()

    def refresh(self, row):
        zip_path = Path(RESULTS_BASE_DIR) / f'{row.task_id}_results.zip'
        if not zip_path.is_file():
            return 'missing'
        try:
            compact = self.service._extract_compact_prediction_metrics_from_zip(str(zip_path))
            if not compact:
                return 'empty'
            with zipfile.ZipFile(zip_path) as archive:
                seed, msa_mode = archive_settings(row, archive)
            payload = {key: value for key, value in compact.items() if key not in ARCHIVE_KEYS}
            with self.db().cursor() as cur:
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
            with self.lock:
                self.updated.append(row.task_id)
            return 'updated'
        except Exception as exc:
            logger.error('%s: %s', row.task_id, exc)
            return 'fail'

    def sync_project_snapshots(self):
        with self.db().cursor() as cur:
            cur.execute(
                "UPDATE projects p SET confidence = (COALESCE(p.confidence, '{}'::jsonb) - %s::text[]) || COALESCE(("
                "SELECT jsonb_object_agg(key, value) FROM jsonb_each(t.confidence) WHERE key = ANY(%s::text[])), '{}'::jsonb) "
                "FROM project_tasks t WHERE t.task_id = p.task_id AND t.task_id = ANY(%s::text[])",
                (list(METRIC_KEYS), list(METRIC_KEYS), self.updated))
            print(f'project snapshots synced: {cur.rowcount}', flush=True)

    def run(self):
        rows = self.select_rows()
        print(f'{len(rows)} rows', flush=True)
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            print(dict(Counter(pool.map(self.refresh, rows))), flush=True)
        self.sync_project_snapshots()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('targets', nargs='*', help='project ids or task ids; every eligible task when omitted')
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    RunSettingsBackfill(parser.parse_args().targets).run()


if __name__ == '__main__':
    main()
