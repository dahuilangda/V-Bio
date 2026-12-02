from __future__ import annotations

import os
from pathlib import Path

import pytest

_CCD_HOST_DIR = Path("/data/protenix/common_cache")


@pytest.fixture(autouse=True, scope="session")
def ccd_root(tmp_path_factory):
    if not (_CCD_HOST_DIR / "components.cif").is_file():
        pytest.skip("the Protenix chemical component dictionary is not installed")
    root = tmp_path_factory.mktemp("protenix_root")
    os.symlink(_CCD_HOST_DIR, root / "common")
    os.environ["PROTENIX_ROOT_DIR"] = str(root)
    yield root
    os.environ.pop("PROTENIX_ROOT_DIR", None)
