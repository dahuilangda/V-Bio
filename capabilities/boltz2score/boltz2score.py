#!/usr/bin/env python3
"""Single-step Boltz2Score: input a PDB/mmCIF, output scores."""

from __future__ import annotations

import shutil
from pathlib import Path

from core.cli import build_main_parser, normalize_main_args, validate_main_args
from core.modes import SCORE_MODE
from core.pipeline import run_high_level_mode_pipeline


def main() -> None:
    parser = build_main_parser()
    args = normalize_main_args(parser.parse_args(), parser)

    validate_main_args(args, parser)

    output_dir = Path(args.output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    if args.mode != SCORE_MODE:
        run_high_level_mode_pipeline(args, output_dir)
        return

    from core.affinity import load_affinity_model
    from core.cli import build_execution_plan
    from core.inference import load_score_model
    from core.job import run_single_job
    from utils.ligand_utils import load_ligand_entries_from_file, slugify_identifier

    plan = build_execution_plan(
        args,
        parser,
        load_ligand_entries=load_ligand_entries_from_file,
        slugify_identifier=slugify_identifier,
    )

    checkpoint = Path(args.checkpoint) if args.checkpoint else None
    plan_contact_guidance = bool(plan.structure_refine and args.anchored_refine)
    model_module = load_score_model(
        cache_dir=plan.cache_dir,
        checkpoint=checkpoint,
        recycling_steps=plan.resolved_recycling_steps,
        sampling_steps=plan.resolved_sampling_steps,
        diffusion_samples=plan.resolved_diffusion_samples,
        max_parallel_samples=args.max_parallel_samples,
        structure_refine=plan.structure_refine,
        write_full_pae=args.compute_ipsae,
        step_scale=(args.step_scale if args.step_scale is not None else 1.5),
        no_kernels=args.no_kernels,
        contact_guidance=plan_contact_guidance,
        use_potentials=bool(plan.structure_refine and args.use_potentials),
        reference_from_input=bool(plan.structure_refine and args.reference_from_input),
        sampling_init_from_input=bool(plan.structure_refine and args.sampling_init_from_input),
        input_init_noise_scale=args.input_init_noise_scale,
        sigma_max=args.sigma_max,
        noise_scale=args.noise_scale,
        gamma_0=args.gamma_0,
        gamma_min=args.gamma_min,
    )

    affinity_model = None
    if plan.run_affinity:
        affinity_recycling = int(args.affinity_recycling_steps or 1)
        try:
            affinity_model = load_affinity_model(
                plan.cache_dir,
                affinity_refine=args.affinity_refine,
                checkpoint=None,
                no_kernels=args.no_kernels,
                recycling_steps=affinity_recycling,
            )
        except FileNotFoundError as exc:
            print(f"[Warning] {exc} — affinity will use per-job loading.")

    try:
        for job in plan.jobs:
            print(f"[Info] Running Boltz2Score job: {job.record_id}")
            run_single_job(
                args=args, plan=plan, job=job,
                model_module=model_module,
                affinity_model=affinity_model,
            )
    finally:
        if plan.cleanup_root:
            shutil.rmtree(plan.root_work_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
