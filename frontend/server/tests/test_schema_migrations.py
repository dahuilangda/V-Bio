"""The migrations run.sh applies automatically, in file order, on every start."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))

from backend.monitoring.migration_runner import DEFAULT_MIGRATIONS_DIR, _migration_files

SCHEMA_DIR = REPO_ROOT / "frontend" / "supabase-lite"


class MigrationDirectoryTests(unittest.TestCase):
    def test_the_runner_reads_the_schema_migrations_of_this_repository(self) -> None:
        self.assertEqual(DEFAULT_MIGRATIONS_DIR.resolve(), (SCHEMA_DIR / "init" / "migrations").resolve())

    def test_rollback_scripts_stay_out_of_the_applied_directory(self) -> None:
        applied = [path.name for path in _migration_files(DEFAULT_MIGRATIONS_DIR)]
        self.assertEqual([name for name in applied if "rollback" in name.lower()], [])
        rollbacks = sorted(path.name for path in (SCHEMA_DIR / "rollbacks").glob("*.sql"))
        self.assertEqual(rollbacks, ["20261204_revoke_anon.sql"])

    def test_every_migration_is_ordered_by_its_leading_date(self) -> None:
        for path in _migration_files(DEFAULT_MIGRATIONS_DIR):
            with self.subTest(migration=path.name):
                self.assertIsNotNone(re.match(r"^\d{8}[a-z]?_", path.name), path.name)


if __name__ == "__main__":
    unittest.main()
