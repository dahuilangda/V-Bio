from __future__ import annotations

import ast
from pathlib import Path



from backend.runtime.backends.boltz import boltz_cli_arguments

_WRAPPER = Path(__file__).resolve().parents[1] / "runtime" / "boltz_wrapper.py"


def _wrapper_options() -> set[str]:
    options = set()
    for node in ast.walk(ast.parse(_WRAPPER.read_text())):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "option":
            options.update(arg.value for arg in node.args
                           if isinstance(arg, ast.Constant) and isinstance(arg.value, str))
    return options


def _emitted(arguments: list[str]) -> set[str]:
    return {part for part in arguments if part.startswith("--")}


def test_platform_only_keys_never_reach_the_wrapper():
    arguments = boltz_cli_arguments(
        {"use_msa_server": True, "msa_server_url": "http://x", "msa_mode": "env", "notify_email": "a@b", "notify_context": {"name": "demo"},
         "project_id": "p", "low_vram": True, "strict_ligand_confidence_contract": True, "seed": 7,
         "rfd4_spec": "contig: [A]", "peptide_structure_input": {"file_name": "p.pdb"}},
        None, False, "/t/data.yaml", "/t/out")

    assert _emitted(arguments) <= _wrapper_options()
    assert "--seed" in arguments and "7" in arguments
    assert "--low_vram" not in arguments
    assert "--strict_ligand_confidence_contract" not in arguments
    assert "--rfd4_spec" not in arguments and "--peptide_structure_input" not in arguments


def test_low_vram_serialises_samples_and_drops_precision():
    arguments = boltz_cli_arguments({"seed": 7}, None, True, "/t/data.yaml", "/t/out")

    assert arguments[arguments.index("--max_parallel_samples") + 1] == "1"
    assert arguments[arguments.index("--trainer_precision") + 1] == "bf16-mixed"
    explicit = boltz_cli_arguments({"trainer_precision": "32"}, None, True, "/t/data.yaml", "/t/out")
    assert explicit[explicit.index("--trainer_precision") + 1] == "32"


def test_model_is_forwarded():
    arguments = boltz_cli_arguments({}, "boltz1", False, "/t/data.yaml", "/t/out")

    assert arguments[arguments.index("--model") + 1] == "boltz1"
    assert _emitted(arguments) <= _wrapper_options()


def test_none_and_false_values_are_dropped_and_data_is_positional():
    arguments = boltz_cli_arguments({"affinity": False, " recycling_steps": None, "seed": 3},
                                    None, False, "/t/data.yaml", "/t/out")

    assert arguments[0] == "/t/data.yaml"
    assert "--affinity" not in arguments and "None" not in arguments
    assert arguments.count("--out_dir") == 1
