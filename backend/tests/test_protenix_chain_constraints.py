from __future__ import annotations

import pytest

from backend.runtime.backends.protenix import _constrained_chain_letters
from backend.runtime.protenix_adapter import parse_yaml_for_protenix
from backend.tests.test_protenix_pocket import _document, _POCKET, _protenix_execute

_LONG = ("sequences:\n  - protein:\n      id: A\n      sequence: " + "M" * 60 + "\n      msa: empty\n"
         "  - protein:\n      id: B\n      sequence: " + "G" * 80 + "\n      msa: empty\n")
_COPIES = ("sequences:\n  - protein:\n      id: [A, B]\n      sequence: " + "M" * 8 + "\n      msa: empty\n"
           "  - ligand:\n      id: C\n      smiles: CCO\n"
           "  - protein:\n      id: D\n      sequence: " + "G" * 8 + "\n      msa: empty\n"
           "  - protein:\n      id: E\n      sequence: " + "G" * 80 + "\n      msa: empty\n")


def _script_and_args(command: list[str]) -> tuple[str, list[str]]:
    index = command.index("protenix-image")
    return command[index + 2], command[index + 3:]


def test_short_protein_chains_run_through_the_constrained_launcher(tmp_path, monkeypatch):
    script, args = _script_and_args(_protenix_execute(tmp_path, monkeypatch, _document()))

    assert script.endswith("/capabilities/protenix2dock/stock_inference.py")
    assert args[args.index("--constrained_chains") + 1] == "A,B"
    assert "--sample_diffusion.guidance.enable" not in args


@pytest.mark.parametrize("document", [_LONG, _document(_POCKET)])
def test_jobs_without_a_constrained_chain_keep_the_stock_runner(tmp_path, monkeypatch, document):
    script, args = _script_and_args(_protenix_execute(tmp_path, monkeypatch, document))

    assert script.endswith("/runner/inference.py")
    assert "--constrained_chains" not in args


def test_constrained_chain_letters_follow_every_chain_in_order():
    assert _constrained_chain_letters(parse_yaml_for_protenix(_COPIES)) == ["A", "B", "D"]
    assert _constrained_chain_letters(parse_yaml_for_protenix(_LONG)) == []
