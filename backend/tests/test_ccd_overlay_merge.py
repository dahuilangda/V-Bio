from __future__ import annotations

import os
import pickle
import sys
from pathlib import Path

from backend.core import config
from backend.runtime.run_single_prediction import merge_custom_ccd_with_existing_cache
from backend.worker import docker_cmd

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

LINKER_SEZ_CIF = REPO_ROOT / "backend" / "runtime" / "linker_ccd" / "SEZ.cif"


def _make_source_common_cache(root: Path) -> Path:
    src = root / "common_cache"
    src.mkdir()
    (src / "components.cif").write_text("data_SRC\n#\n", encoding="utf-8")
    with (src / "components.cif.rdkit_mol.pkl").open("wb") as handle:
        pickle.dump({"SRC": "placeholder-mol"}, handle)
    (src / "clusters-by-entity-40.txt").write_text("cluster\n", encoding="utf-8")
    blob = src / "hf_hub" / "hub" / "models--m" / "blobs" / "deadbeef"
    blob.parent.mkdir(parents=True)
    blob.write_bytes(b"w" * 4096)
    weights_dir = src / "hf_hub" / "hub" / "models--m" / "snapshots" / "rev1" / "weights"
    weights_dir.mkdir(parents=True)
    os.symlink("../../../blobs/deadbeef", weights_dir / "model.pth")
    return src


def test_merge_writes_the_two_merged_files_and_leaves_the_shared_cache_alone(tmp_path: Path) -> None:
    src = _make_source_common_cache(tmp_path)
    overlay = tmp_path / "task_overlay"

    result = merge_custom_ccd_with_existing_cache(
        src, overlay, custom_molecules=[], extra_cif_text=LINKER_SEZ_CIF.read_text())

    assert result == overlay
    assert sorted(path.name for path in overlay.iterdir()) == ["components.cif", "components.cif.rdkit_mol.pkl"]
    merged_cif = (overlay / "components.cif").read_text(encoding="utf-8")
    assert "data_SRC" in merged_cif and "data_SEZ" in merged_cif
    with (overlay / "components.cif.rdkit_mol.pkl").open("rb") as handle:
        assert isinstance(pickle.load(handle), dict)
    assert (src / "components.cif").read_text(encoding="utf-8") == "data_SRC\n#\n"
    assert (src / "hf_hub" / "hub" / "models--m" / "blobs" / "deadbeef").stat().st_nlink == 1


def test_extra_components_the_source_already_defines_are_not_appended_again(tmp_path: Path) -> None:
    src = _make_source_common_cache(tmp_path)
    (src / "components.cif").write_text("data_SRC\n#\n" + LINKER_SEZ_CIF.read_text(), encoding="utf-8")
    with (src / "components.cif.rdkit_mol.pkl").open("wb") as handle:
        pickle.dump({"SRC": "placeholder-mol", "SEZ": "source-mol"}, handle)

    merge_custom_ccd_with_existing_cache(
        src, tmp_path / "task_overlay", custom_molecules=[],
        extra_cif_text=LINKER_SEZ_CIF.read_text(), extra_mols={"SEZ": "overlay-mol"})

    merged_cif = (tmp_path / "task_overlay" / "components.cif").read_text(encoding="utf-8")
    assert merged_cif.count("data_SEZ") == 1
    with (tmp_path / "task_overlay" / "components.cif.rdkit_mol.pkl").open("rb") as handle:
        assert pickle.load(handle)["SEZ"] == "source-mol"


def test_nothing_to_merge_leaves_no_overlay(tmp_path: Path) -> None:
    src = _make_source_common_cache(tmp_path)

    assert merge_custom_ccd_with_existing_cache(src, tmp_path / "task_overlay", custom_molecules=[]) is None
    assert not (tmp_path / "task_overlay").exists()


def test_overlay_files_are_mounted_over_the_shared_cache(tmp_path, monkeypatch) -> None:
    shared = tmp_path / "common_cache"
    shared.mkdir()
    overlay = tmp_path / "task_overlay"
    overlay.mkdir()
    for name in ("components.cif", "components.cif.rdkit_mol.pkl"):
        (overlay / name).write_text("merged")
    monkeypatch.setattr(config, "PROTENIX_COMMON_CACHE_DIR", str(shared))
    monkeypatch.setattr(config, "PROTENIX_MODEL_DIR", str(tmp_path / "model"))

    def cache_mounts(**kwargs) -> list[str]:
        command: list[str] = []
        docker_cmd.protenix_runtime_mounts(command, **kwargs)
        return [command[index + 1] for index, part in enumerate(command)
                if part == "--volume" and "/cache/common" in command[index + 1]]

    assert cache_mounts() == [f"{shared}:/cache/common:ro"]
    assert cache_mounts(cache_overlay=overlay) == [
        f"{shared}:/cache/common:ro",
        f"{overlay / 'components.cif'}:/cache/common/components.cif:ro",
        f"{overlay / 'components.cif.rdkit_mol.pkl'}:/cache/common/components.cif.rdkit_mol.pkl:ro",
    ]


def test_overlay_writer_uses_protenix_rdkit_version():
    def rdkit_pin(path: Path) -> str:
        return next(line for line in path.read_text().splitlines() if line.startswith("rdkit=="))

    assert rdkit_pin(REPO_ROOT / "requirements.txt") == rdkit_pin(
        REPO_ROOT / "vendor/protenix-source/requirements.txt"
    )
