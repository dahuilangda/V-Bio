from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "capabilities" / "boltz2score" / "benchmarks"


def _load(name: str):
    saved = list(sys.path)
    spec = importlib.util.spec_from_file_location(f"boltz2score_{name}", _SCRIPT / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = saved
    return module


def test_benchmark_inputs_come_from_assets_and_outputs_go_to_the_run_area(tmp_path):
    from backend.runtime.storage import task_storage

    compare = _load("compare_fep_benchmark_modes")
    assets, runs = task_storage().assets.capability("boltz2score"), task_storage().run_output.run_dir("boltz2score", "benchmarks")
    cdk8 = assets / "cdk8"
    (cdk8).mkdir(parents=True)
    (cdk8 / "ligands.sdf").write_text("")
    (assets / "mf-pcba").mkdir()
    (assets / "mf-pcba" / "README.md").write_text("")

    assert compare.benchmark_roots() == (assets, runs)
    assert compare.generated_mode_output_dir(cdk8, "score") == runs / "cdk8" / "boltz2score_modes" / "score"
    assert compare.discover_benchmark_dirs(assets) == [cdk8]
    assert compare.resolve_default_modes_for_benchmark(cdk8) == []

    compare.generated_mode_output_dir(cdk8, "pose").mkdir(parents=True)
    assert compare.resolve_default_modes_for_benchmark(cdk8) == [("pose", runs / "cdk8" / "boltz2score_modes" / "pose")]
    assert compare.build_parser().parse_args([]).benchmark_dir is None
    assert set(assets.iterdir()) == {cdk8, assets / "mf-pcba"}


def test_plot_defaults_to_the_benchmark_run_area(tmp_path, monkeypatch):
    from backend.runtime.storage import task_storage

    monkeypatch.setitem(sys.modules, "seaborn", types.ModuleType("seaborn"))
    plot = _load("plot_compare_fep_benchmark_modes")

    assert plot.benchmarks_run_root() == task_storage().run_output.run_dir("boltz2score", "benchmarks")
    assert plot.build_parser().parse_args([]).input_root is None


@pytest.mark.parametrize("name", ["compare_fep_benchmark_modes", "plot_compare_fep_benchmark_modes"])
def test_benchmark_scripts_keep_the_repository_out_of_their_paths(name):
    source = (_SCRIPT / f"{name}.py").read_text()

    assert 'default="data"' not in source
    assert "REPO_ROOT / \"results\"" not in source
    assert "benchmark_dir / \"mode_benchmark_compare\"" not in source
