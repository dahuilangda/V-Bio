"""Stock Protenix prediction staged as the complex of the platform peptide route."""

from __future__ import annotations

import json
from pathlib import Path

from core.modes import SCAFFOLD_CONFIG
from core.runner import collect_results, run_protenix
from core.structure import polymer_chain


def best_structure(summary: dict) -> Path | None:
    best = summary.get("best") or {}
    confidence = Path(str(best.get("file") or ""))
    if not confidence.is_file():
        return None
    return next(iter(confidence.parent.glob(f"*_sample_{best['sample']}.cif")), None)


def stage_prediction(structure: Path, entity_chain_names: list[str], out_path: Path) -> Path:
    """Write a Protenix prediction as the staged complex; chain i takes the name of entity i."""
    import gemmi

    predicted = gemmi.read_structure(str(structure))
    predicted.setup_entities()
    if len(predicted[0]) != len(entity_chain_names):
        raise RuntimeError(
            f"{structure} has {len(predicted[0])} chains, the input json has "
            f"{len(entity_chain_names)} entities")
    staged = gemmi.Structure()
    staged.add_model(gemmi.Model("1"))
    for chain, name in zip(predicted[0], entity_chain_names):
        kept = polymer_chain(chain, name)
        if not len(kept):
            raise RuntimeError(f"chain {chain.name} of {structure} carries no polymer")
        staged[0].add_chain(kept)
    staged.write_pdb(str(out_path))
    return out_path


def predict_scaffold(
    input_json: Path,
    entity_chain_names: list[str],
    work_dir: Path,
    *,
    model_name: str,
    checkpoint_dir: Path,
    seed: int,
    low_vram: bool,
) -> Path:
    """Stock Protenix prediction of the whole complex; the best-ranked sample is staged."""
    output_dir = work_dir / "scaffold"
    run_protenix(
        input_json_path=input_json,
        output_dir=output_dir,
        model_name=model_name,
        checkpoint_dir=checkpoint_dir,
        seeds=[seed],
        n_step=int(SCAFFOLD_CONFIG["sampling_steps"]),
        n_sample=int(SCAFFOLD_CONFIG["diffusion_samples"]),
        sigma_max=float(SCAFFOLD_CONFIG["sigma_max"]),
        guidance_enable=True,
        low_vram=low_vram,
    )
    summary = collect_results(output_dir)
    structure = best_structure(summary)
    if structure is None:
        raise RuntimeError(f"the scaffold prediction under {output_dir} produced no structure")
    (work_dir / "scaffold_summary.json").write_text(
        json.dumps(summary, indent=2, default=str), encoding="utf-8")
    return stage_prediction(structure, entity_chain_names, work_dir / "scaffold.pdb")
