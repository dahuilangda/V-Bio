from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

import gemmi

from backend.core import config
from backend.core.errors import UserInputError
from backend.runtime.backends.base import (
    BackendRunContext,
    CyclicMode,
    DeliveryMode,
)
from backend.runtime.backends.protenix import ProtenixEngineBackend
from backend.runtime.backends.request import PredictionRequest
from backend.runtime.peptide_docking import DOCKING_MODES
from backend.services.common_utils import template_chain_id_list
from capabilities.protenix2dock.core.structure import polymer_chain

SAMPLE_NAME = "protenix2dock_peptide"


@dataclass(frozen=True)
class Scaffold:
    entity_chains: tuple[str, ...]
    structure_chains: dict[str, Path]
    binder: str
    mode: str = "fixed"


def _is_single_character(chain_id: str) -> bool:
    return len(chain_id) == 1 and chain_id.isalnum()


def _template_sequence(upload: dict) -> str:
    import base64

    from backend.runtime.templates import extract_chain_sequences_from_structure

    fmt = str(upload.get("format") or "").lower()
    text = base64.b64decode(upload.get("content_base64") or "").decode("utf-8", errors="replace")
    sequences = extract_chain_sequences_from_structure(text, fmt)
    chain_ids = template_chain_id_list(upload.get("template_chain_id")) or list(sequences)[:1]
    return sequences.get(chain_ids[0], "") if chain_ids else ""


def _check_receptor_sequence(chain_id: str, query: str, template: str) -> None:
    query, template = query.upper(), template.upper()
    mismatched = sorted(index + 1 for index, (a, b) in enumerate(zip(query, template)) if a != b)
    if len(query) != len(template):
        raise UserInputError(
            f"受体链 {chain_id} 的序列必须与模板链逐一对应（输入 {len(query)} 个残基）。")
    if mismatched:
        raise UserInputError(
            f"受体链 {chain_id} 的序列必须与模板链逐一对应，第 {', '.join(map(str, mismatched))} 位不一致。")


def _check_scaffold(request: PredictionRequest, templated: dict[str, tuple[str, str, str]],
                    mode: str = "fixed") -> str:
    chains = request.polymer_chains()
    free = [chain for chain in chains if chain not in templated]
    pocket_binder = request.pocket_binder_chain()
    binder = pocket_binder or request.property_binder_chain()
    if mode == "score":
        if pocket_binder is not None:
            raise UserInputError("Score 使用已有坐标，不支持 pocket 约束。")
        if len(chains) < 2 or free:
            raise UserInputError("Score 需要至少两条蛋白链，每条链都要上传同一坐标系下的结构。")
        for chain_id, (_, _, sequence) in templated.items():
            _check_receptor_sequence(chain_id, chains[chain_id].sequence, sequence)
        return binder or next(reversed(chains))
    if mode not in DOCKING_MODES:
        raise UserInputError("Protenix2Dock mode must be fixed, fit or score")
    if mode == "fit" and not templated:
        raise UserInputError("Fit 需要上传天然 L 受体结构。")
    if templated and len(free) != 1:
        raise UserInputError(
            f"protenix2dock 需要恰好一条没有模板的蛋白链作为 binder，当前 {len(free)} 条"
            f"{'（' + '、'.join(free) + '）' if free else ''}。")
    if not templated and len(chains) < 2:
        raise UserInputError(
            "protenix2dock 需要一条带结构模板的受体蛋白链和一条 binder 链，当前只有 "
            f"{len(chains)} 条链且没有模板。请为受体链上传结构模板，或改用 Protenix / AlphaFold3。")
    if not templated and binder is None:
        raise UserInputError(
            "protenix2dock 结构预测需要上传受体模板结构，或用 pocket 约束指定 binder 链。")
    if templated and pocket_binder is not None and pocket_binder != free[0]:
        raise UserInputError(
            f"pocket 约束的 binder 链 {pocket_binder} 带有模板，与作为 binder 生成的链 {free[0]} 不一致。")
    if len({source for source, _, _ in templated.values()}) > 1:
        raise UserInputError("protenix2dock 要求所有受体链的模板来自同一个结构文件。")
    template_chains = [template for _, template, _ in templated.values()]
    if len(templated) > 1 and (not all(template_chains) or len(set(template_chains)) != len(template_chains)):
        raise UserInputError("多条受体链的模板必须分别指定不同的 template_chain_id。")
    for chain_id, (_, _, template) in templated.items():
        _check_receptor_sequence(chain_id, chains[chain_id].sequence, template)
    binder = free[0] if templated else binder
    if mode == "fixed":
        peptide = chains[binder]
        d_sites = {m.position for m in peptide.modifications
                   if gemmi.find_tabulated_residue(m.ccd.upper()).kind == gemmi.ResidueKind.AAD}
        if d_sites and d_sites != {i for i, aa in enumerate(peptide.sequence, 1) if aa != "G"}:
            raise UserInputError("Fixed 不支持混合手性。请将除甘氨酸外的所有位点设为 D 型，或使用 Fit。")
    return binder


def _scaffold(request: PredictionRequest, mode: str = "fixed") -> Scaffold:
    templated: dict[str, dict] = {}
    for payload in (request.templates.payloads if request.templates else []):
        for chain_id in payload["target_chain_ids"]:
            if chain_id in templated:
                raise UserInputError(f"链 {chain_id} 对应了多个模板。")
            templated[chain_id] = payload
    binder = _check_scaffold(request, {
        chain_id: (payload["source_name"], payload["template_chain_id"], payload["templateSequence"])
        for chain_id, payload in templated.items()}, mode)
    return Scaffold(
        entity_chains=tuple(entity.ids[0] for entity in request.entities),
        structure_chains={chain_id: Path(payload["cif_path"]) for chain_id, payload in templated.items()},
        binder=binder, mode=mode)


def _polymer_chain(cif_path: Path, chain_id: str) -> "object":
    import gemmi

    structure = gemmi.read_structure(str(cif_path))
    structure.setup_entities()
    structure.remove_alternative_conformations()
    return polymer_chain(structure[0][0], chain_id)


def _write_staged_complex(scaffold: Scaffold, out_path: Path) -> None:
    import gemmi

    complex_structure = gemmi.Structure()
    complex_structure.add_model(gemmi.Model("1"))
    for chain_id in scaffold.entity_chains:
        if chain_id in scaffold.structure_chains:
            complex_structure[0].add_chain(_polymer_chain(scaffold.structure_chains[chain_id], chain_id))
    if not any(residue for chain in complex_structure[0] for residue in chain):
        raise RuntimeError("the scaffold carries no receptor atoms")
    complex_structure.setup_entities()
    complex_structure.write_pdb(str(out_path))


def _bond_pairs(request: PredictionRequest, binder: str) -> str:
    return ";".join(
        f"{bond.chain1}:{bond.residue1}:{bond.atom1},{bond.chain2}:{bond.residue2}:{bond.atom2}"
        for bond in request.bonds if binder in (bond.chain1, bond.chain2))


class Protenix2DockBackend(ProtenixEngineBackend):
    name = "protenix2dock"
    workflow = "prediction"
    cyclic_mode = CyclicMode.BOND
    template_mode = DeliveryMode.PAYLOAD
    msa_mode = DeliveryMode.PAYLOAD
    scores_affinity = True
    supported_entity_kinds: ClassVar[frozenset[str]] = frozenset({"protein"})
    chain_id_rule = staticmethod(_is_single_character)
    chain_id_requirement = "single letters or digits"
    chain_id_error = " 为单个字母或数字"

    def validate(self, request: PredictionRequest, custom_ccd_molecules=None) -> None:
        unsupported = sorted({entity.kind for entity in request.entities} - self.supported_entity_kinds)
        if unsupported:
            raise UserInputError(f"protenix2dock 只接受蛋白链，不支持: {', '.join(unsupported)}")
        shared = sorted(chain for chain, entity in request.polymer_chains().items() if len(entity.ids) != 1)
        if shared:
            raise UserInputError(
                f"protenix2dock 的每条蛋白链需要单独声明，以下链共用了同一个序列实体: {', '.join(shared)}")
        pocket_binder = request.pocket_binder_chain()
        if pocket_binder is not None and pocket_binder not in request.polymer_chains():
            raise UserInputError(f"pocket 约束的 binder 链 {pocket_binder} 不在输入的蛋白序列中。")
        prop_binder = request.property_binder_chain()
        if pocket_binder is None and prop_binder is not None and prop_binder not in request.polymer_chains():
            raise UserInputError(f"指定的 binder 链 {prop_binder} 不在输入的蛋白序列中。")
        super().validate(request, custom_ccd_molecules)

    def validate_templates(self, request: PredictionRequest, template_inputs=(), *, mode: str = "fixed") -> None:
        chains = request.polymer_chains()
        templated: dict[str, tuple[str, str, str]] = {}
        for upload in template_inputs or []:
            targets = [str(chain) for chain in upload.get("target_chain_ids") or []]
            if len(targets) != 1:
                raise UserInputError(
                    f"模板 {upload.get('file_name')} 需要恰好指定一条受体链作为目标，当前 {len(targets)} 条。")
            chain_id = targets[0]
            if chain_id not in chains:
                raise UserInputError(f"模板 {upload.get('file_name')} 的目标链 {chain_id} 不在输入的蛋白序列中。")
            if chain_id in templated:
                raise UserInputError(f"链 {chain_id} 对应了多个模板。")
            templated[chain_id] = (
                str(upload.get("file_name")), tuple(template_chain_id_list(upload.get("template_chain_id"))),
                _template_sequence(upload))
        _check_scaffold(request, templated, mode)

    def execute(self, request: PredictionRequest, ctx: BackendRunContext) -> None:
        request = self.prepare(
            request, ctx.options.get("custom_ccd_molecules"), ctx.options.get("templates"),
            ctx.options.get("alignments"))
        scaffold = _scaffold(request, ctx.options.get("protenix2dock_mode", "fixed"))

        from backend.runtime.archiving import create_protenix_archive
        from backend.runtime.backends.protenix import stage_msa
        from backend.runtime.backends.support import (
            resolve_backend_results_root,
            resolve_backend_work_root,
        )
        from backend.runtime.ccd import apply_custom_ccd_code_remap
        from backend.runtime.custom_ccd_builder import append_custom_residues_ccd_from_molecules
        from backend.runtime.protenix_adapter import parse_yaml_for_protenix
        from backend.runtime.run_single_prediction import (
            merge_custom_ccd_with_existing_cache,
            raise_if_protenix_reported_error_without_structure,
            locate_protenix_structure_file,
        )
        from backend.worker import docker_cmd
        from backend.worker.docker_cmd import readable_docker_failure_diagnosis

        yaml_content = request.source_yaml
        ccd = self.ccd_resolution(request, ctx.options)
        if ccd.remap:
            yaml_content = apply_custom_ccd_code_remap(yaml_content, ccd.remap)
        prep = parse_yaml_for_protenix(yaml_content, default_input_name=SAMPLE_NAME)

        seed = int(ctx.seed)
        results_root = resolve_backend_results_root(self.name, ctx.task_id, ctx.temp_dir)
        work_root = resolve_backend_work_root(results_root)
        input_dir = work_root / "input"
        input_dir.mkdir(parents=True, exist_ok=True)
        output_dir = results_root / "output"
        output_dir.mkdir(parents=True, exist_ok=True)
        staged_complex = input_dir / "staged_complex.pdb"
        if scaffold.structure_chains:
            _write_staged_complex(scaffold, staged_complex)
        msa_dir = input_dir / "msa"
        msa_sources, _ = stage_msa(prep, request.alignments, msa_dir, str(msa_dir))
        input_json = input_dir / "input.json"
        input_json.write_text(json.dumps(prep.payload, indent=2, ensure_ascii=False), encoding="utf-8")
        overlay_root = merge_custom_ccd_with_existing_cache(
            Path(str(config.PROTENIX_COMMON_CACHE_DIR).strip()), work_root / "common_overlay", ccd.molecules)
        with ExitStack() as stack:
            if overlay_root is not None:
                stack.callback(shutil.rmtree, overlay_root, ignore_errors=True)
            return_code, tail_text, log_path, p2d_work = self._run_engine(
                ctx, request, prep, scaffold, staged_complex, input_json, results_root, work_root,
                overlay_root)
        if return_code != 0:
            raise RuntimeError(
                f"Protenix2Dock Docker run failed with exit code {return_code}. "
                f"{readable_docker_failure_diagnosis(return_code, tail_text)}\n"
                f"Last output:\n{tail_text}\nFull log: {log_path}")
        raise_if_protenix_reported_error_without_structure(output_dir, prep.input_name)
        if locate_protenix_structure_file(output_dir, prep.input_name) is None:
            raise RuntimeError(f"Protenix2Dock finished without a structure.\nLast output:\n{tail_text}\nFull log: {log_path}")

        extra_files = [(log_path, "protenix/protenix2dock_docker.log")]
        if scaffold.structure_chains:
            extra_files.append((staged_complex, "protenix2dock/staged_complex.pdb"))
        else:
            extra_files.append((p2d_work / "scaffold.pdb", "protenix2dock/scaffold.pdb"))
            extra_files.extend(
                (path, f"protenix2dock/scaffold/{path.relative_to(p2d_work / 'scaffold')}")
                for path in sorted((p2d_work / "scaffold").rglob("*")) if path.is_file())
        append_custom_residues_ccd_from_molecules(extra_files, ccd.molecules, ctx.temp_dir, "protenix")
        create_protenix_archive(
            output_archive_path=ctx.output_archive_path,
            protenix_json=prep.payload,
            yaml_content=yaml_content,
            input_name=prep.input_name,
            chain_msa_paths=msa_sources,
            protenix_output_dir=str(output_dir),
            extra_files=extra_files,
        )

    def _run_engine(self, ctx, request, prep, scaffold, staged_complex, input_json, results_root,
                    work_root, cache_overlay):
        from backend.runtime.docker_exec import remove_container, run_docker_streaming
        from backend.worker import docker_cmd

        output_dir = results_root / "output"
        runtime_task_id = str(ctx.task_id or os.environ.get("VBIO_TASK_ID") or "").strip()
        command, container_name = docker_cmd.build_task_docker_skeleton(
            task_id=runtime_task_id, gpu_id=docker_cmd.assigned_gpu_id(), runtime_label="protenix2dock")
        for host_dir in (work_root, results_root):
            command.extend(["--volume", f"{host_dir}:{host_dir}"])
        docker_cmd.protenix_runtime_mounts(command, cache_overlay=cache_overlay)
        command.extend(docker_cmd.sanitize_docker_extra_args(
            shlex.split(str(config.PROTENIX_DOCKER_EXTRA_ARGS or ""))))
        if prep.payload[0].get("constraint"):
            command.extend(["--env", "PROTENIX_POCKET_GUIDANCE=1"])
        image, python_bin = docker_cmd.image_and_python()
        p2d_work = work_root / "p2d"
        command.extend([
            image, python_bin,
            f"{docker_cmd.REPO_MOUNT_CONTAINER}/capabilities/protenix2dock/protenix2dock.py",
            "--mode", scaffold.mode,
            *(["--input", str(staged_complex)] if scaffold.structure_chains else []),
            "--input_json", str(input_json),
            "--entity_chains", ",".join(scaffold.entity_chains),
            "--peptide_chain", scaffold.binder,
            "--output_dir", str(output_dir),
            "--work_dir", str(p2d_work),
            "--seed", str(int(ctx.seed)),
        ])
        if scaffold.mode != "score":
            command.append("--blind_peptide")
        bond_pairs = _bond_pairs(request, scaffold.binder)
        if bond_pairs:
            command.extend(["--bond_pairs", bond_pairs])
        if ctx.options.get("low_vram"):
            command.append("--low_vram")

        log_path = results_root / "protenix2dock_docker.log"
        remove_container(container_name)
        print("运行 Protenix2Dock Docker: " + " ".join(shlex.quote(part) for part in command), file=sys.stderr)
        return_code, tail_text = run_docker_streaming(command, str(log_path))
        return return_code, tail_text, log_path, p2d_work
