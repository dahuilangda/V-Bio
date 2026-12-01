from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from backend.core.errors import UserInputError
from backend.runtime.backends.base import (
    BackendRunContext,
    CyclicMode,
    DeliveryMode,
    StructureBackend,
)
from backend.runtime.backends.request import PredictionRequest
from backend.runtime.ccd import CcdCatalog, EmptyCcdCatalog

P2D_SCRIPT = "/workspace/vbio/capabilities/protenix2dock/protenix2dock.py"
SAMPLE_NAME = "protenix2dock_peptide"
BINDER_CLEARANCE = 20.0


@dataclass(frozen=True)
class Scaffold:
    receptor_chains: tuple[str, ...]
    structure_chains: dict[str, Path]
    binder: str


def _is_single_character(chain_id: str) -> bool:
    return len(chain_id) == 1 and chain_id.isalnum()


def _head_to_tail(bond, chains: dict[str, "PredictionRequest"]) -> bool:
    return (
        bond.chain1 == bond.chain2
        and {bond.atom1, bond.atom2} == {"N", "C"}
        and {bond.residue1, bond.residue2} == {1, len(chains[bond.chain1].sequence)}
    )


def _receptor_chain(cif_path: Path) -> "object":
    import gemmi

    structure = gemmi.read_structure(str(cif_path))
    structure.setup_entities()
    structure.remove_alternative_conformations()
    chain = structure[0][0]
    for residue in list(chain):
        if residue.entity_type != gemmi.EntityType.Polymer:
            chain.remove_residue(residue)
    return chain


def _binder_chain(chain_id: str, sequence: str, seed: int, center) -> "object":
    import gemmi
    from rdkit import Chem
    from rdkit.Chem import AllChem

    mol = Chem.AddHs(Chem.MolFromFASTA(sequence))
    if AllChem.EmbedMolecule(mol, randomSeed=seed, useRandomCoords=True) != 0:
        raise RuntimeError(f"could not embed the binder backbone for chain {chain_id}")
    structure = gemmi.read_pdb_string(Chem.MolToPDBBlock(Chem.RemoveHs(mol)))
    structure.setup_entities()
    chain = structure[0][0]
    chain.name = chain_id
    atoms = [atom.pos for residue in chain for atom in residue]
    if not atoms:
        raise RuntimeError(f"binder chain {chain_id} has no atoms")
    current = [sum(pos.x for pos in atoms) / len(atoms),
               sum(pos.y for pos in atoms) / len(atoms),
               sum(pos.z for pos in atoms) / len(atoms)]
    for residue in chain:
        for atom in residue:
            atom.pos = gemmi.Position(
                atom.pos.x + center[0] - current[0],
                atom.pos.y + center[1] - current[1],
                atom.pos.z + center[2] - current[2])
    return chain


def _write_staged_complex(scaffold: Scaffold, sequence: str, seed: int, out_path: Path) -> None:
    import gemmi

    complex_structure = gemmi.Structure()
    complex_structure.add_model(gemmi.Model("1"))
    receptor_atoms = []
    for chain_id in scaffold.receptor_chains:
        chain = _receptor_chain(scaffold.structure_chains[chain_id])
        chain.name = chain_id
        complex_structure[0].add_chain(chain)
        receptor_atoms.extend(atom.pos for residue in chain for atom in residue)
    if not receptor_atoms:
        raise RuntimeError("the scaffold carries no receptor atoms")
    center = [sum(pos.x for pos in receptor_atoms) / len(receptor_atoms),
              sum(pos.y for pos in receptor_atoms) / len(receptor_atoms),
              sum(pos.z for pos in receptor_atoms) / len(receptor_atoms)]
    radius = max((pos.x - center[0]) ** 2 + (pos.y - center[1]) ** 2
                 + (pos.z - center[2]) ** 2 for pos in receptor_atoms) ** 0.5
    binder_center = [center[0] + radius + BINDER_CLEARANCE, center[1], center[2]]
    complex_structure[0].add_chain(_binder_chain(scaffold.binder, sequence, seed, binder_center))
    complex_structure.setup_entities()
    complex_structure.write_pdb(str(out_path))


def _template_sequence(upload: dict) -> str:
    import base64

    from backend.runtime.templates import extract_chain_sequences_from_structure

    fmt = str(upload.get("format") or "").lower()
    text = base64.b64decode(upload.get("content_base64") or "").decode("utf-8", errors="replace")
    sequences = extract_chain_sequences_from_structure(text, fmt)
    chain_id = str(upload.get("template_chain_id") or "") or next(iter(sequences), "")
    return sequences.get(chain_id, "")


def _split_chains(request: PredictionRequest, templated: dict) -> str:
    chains = request.polymer_chains()
    free = [chain for chain in chains if chain not in templated]
    if len(free) != 1:
        raise UserInputError(
            f"protenix2dock 需要恰好一条没有模板的蛋白链作为 binder，当前 {len(free)} 条"
            f"{'（' + '、'.join(free) + '）' if free else ''}。")
    if len(chains[free[0]].ids) != 1:
        raise UserInputError(f"binder 链 {free[0]} 不能与其他链共用序列实体。")
    return free[0]


def _check_sources(templated: dict[str, dict]) -> None:
    if len({str(upload.get("file_name")) for upload in templated.values()}) > 1:
        raise UserInputError("protenix2dock 要求所有受体链的模板来自同一个结构文件。")
    if len(templated) > 1:
        chain_ids = [str(upload.get("template_chain_id") or "") for upload in templated.values()]
        if len(set(chain_ids)) != len(chain_ids) or not all(chain_ids):
            raise UserInputError("多条受体链的模板必须分别指定不同的 template_chain_id。")


def _check_sequences(request: PredictionRequest, templated: dict[str, dict]) -> None:
    chains = request.polymer_chains()
    for chain_id, upload in templated.items():
        expected = len(chains[chain_id].sequence)
        if len(_template_sequence(upload)) != expected:
            raise UserInputError(
                f"受体链 {chain_id} 的序列必须与模板链逐一对应（输入 {expected} 个残基）。")


def _scaffold(request: PredictionRequest) -> Scaffold:
    payloads = request.templates.payloads if request.templates else []
    templated: dict[str, dict] = {}
    for payload in payloads:
        for chain_id in payload["target_chain_ids"]:
            if chain_id in templated:
                raise UserInputError(f"链 {chain_id} 对应了多个模板。")
            templated[chain_id] = payload
    binder = _split_chains(request, templated)
    chains = request.polymer_chains()
    for chain_id, payload in templated.items():
        if len(chains[chain_id].sequence) != len(payload["queryIndices"]) or \
                payload["queryIndices"] != payload["templateIndices"]:
            raise UserInputError(f"受体链 {chain_id} 的序列必须与模板链逐一对应。")
    if len({payload["source_name"] for payload in templated.values()}) > 1:
        raise UserInputError("protenix2dock 要求所有受体链的模板来自同一个结构文件。")
    template_chains = [payload["template_chain_id"] for payload in templated.values()]
    if len(set(template_chains)) != len(template_chains):
        raise UserInputError("多条受体链的模板必须分别指定不同的 template_chain_id。")
    for bond in request.bonds:
        if bond.chain1 != binder:
            raise UserInputError("protenix2dock 只支持 binder 链首尾环化。")
    receptor_chains = tuple(chain for chain in chains if chain in templated)
    return Scaffold(
        receptor_chains=receptor_chains,
        structure_chains={chain: Path(templated[chain]["cif_path"]) for chain in receptor_chains},
        binder=binder,
)


def _assigned_gpu_id() -> int:
    raw = str(os.environ.get("VBIO_ASSIGNED_GPU_ID") or os.environ.get("CUDA_VISIBLE_DEVICES") or "").strip()
    tokens = [token for token in raw.split(",") if token.strip()]
    if len(tokens) != 1 or not tokens[0].isdigit():
        raise RuntimeError(f"protenix2dock needs exactly one assigned GPU, got {raw!r}.")
    return int(tokens[0])


def _stage_msa(request: PredictionRequest, alignments, cache_dir: Path) -> dict[str, Path]:
    from backend.runtime.msa_pipeline import get_sequence_hash

    cache_dir.mkdir(parents=True, exist_ok=True)
    staged: dict[str, Path] = {}
    for chain_id, entity in request.polymer_chains().items():
        source = (alignments.paths if alignments else {}).get(chain_id)
        if source is None:
            continue
        target = cache_dir / f"msa_{get_sequence_hash(entity.sequence)}.a3m"
        shutil.copyfile(source, target)
        staged[chain_id] = Path(source)
    return staged


class Protenix2DockBackend(StructureBackend):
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

    def ccd_catalog(self) -> CcdCatalog:
        return EmptyCcdCatalog(self.name)

    def validate(self, request: PredictionRequest, custom_ccd_molecules=None) -> None:
        unsupported = sorted({entity.kind for entity in request.entities} - self.supported_entity_kinds)
        if unsupported:
            raise UserInputError(f"protenix2dock 只接受蛋白链，不支持: {', '.join(unsupported)}")
        if custom_ccd_molecules or any(entity.modifications for entity in request.entities):
            raise UserInputError("protenix2dock 的受体残基取自模板结构，binder 链只支持标准氨基酸。")
        if request.other_constraints:
            raise UserInputError("protenix2dock 不支持 pocket 等约束。")
        chains = request.polymer_chains()
        for bond in request.bonds:
            if not _head_to_tail(bond, chains):
                raise UserInputError("protenix2dock 只支持 binder 链首尾环化。")
        super().validate(request, custom_ccd_molecules)

    def validate_ccd_input(self, request: PredictionRequest, custom_ccd_molecules):
        from backend.runtime.backends.base import CcdResolution

        self.validate(request, custom_ccd_molecules)
        return CcdResolution(molecules=[])

    def validate_templates(self, request: PredictionRequest, template_inputs=()) -> None:
        uploads = list(template_inputs or [])
        if not uploads:
            raise UserInputError("protenix2dock 结构预测需要为受体链上传模板结构。")
        chains = request.polymer_chains()
        templated: dict[str, dict] = {}
        for upload in uploads:
            for chain_id in upload.get("target_chain_ids") or []:
                if chain_id not in chains:
                    raise UserInputError(f"模板 {upload.get('file_name')} 的目标链 {chain_id} 不在输入的蛋白序列中。")
                if chain_id in templated:
                    raise UserInputError(f"链 {chain_id} 对应了多个模板。")
                templated[chain_id] = upload
        _split_chains(request, templated)
        _check_sources(templated)
        _check_sequences(request, templated)
        if any(chains[chain_id].cyclic for chain_id in templated):
            raise UserInputError("protenix2dock 只支持 binder 链首尾环化。")

    def execute(self, request: PredictionRequest, ctx: BackendRunContext) -> None:
        request = self.prepare(
            request, ctx.options.get("custom_ccd_molecules"), ctx.options.get("templates"),
            ctx.options.get("alignments"))
        scaffold = _scaffold(request)
        binder = request.polymer_chains()[scaffold.binder]

        from backend.core.config import PROTENIX_DOCKER_EXTRA_ARGS
        from backend.runtime.archiving import create_protenix_archive
        from backend.runtime.backends.support import (
            resolve_backend_results_root,
            resolve_backend_work_root,
        )
        from backend.runtime.docker_exec import remove_container, run_docker_streaming
        from backend.runtime.run_single_prediction import (
            _raise_if_protenix_reported_error_without_structure,
            locate_protenix_structure_file,
        )
        from backend.worker import docker_cmd
        from backend.worker.docker_cmd import readable_docker_failure_diagnosis

        seed = int(ctx.seed or 101)
        results_root = resolve_backend_results_root(self.name, ctx.task_id, ctx.temp_dir)
        work_root = resolve_backend_work_root(results_root)
        input_dir = work_root / "input"
        input_dir.mkdir(parents=True, exist_ok=True)
        output_dir = results_root / "output"
        output_dir.mkdir(parents=True, exist_ok=True)
        staged_complex = input_dir / "staged_complex.pdb"
        _write_staged_complex(scaffold, binder.sequence, seed, staged_complex)
        msa_cache = work_root / "msa_cache"
        msa_sources = _stage_msa(request, request.alignments, msa_cache)

        runtime_task_id = str(ctx.task_id or os.environ.get("VBIO_TASK_ID") or "").strip()
        command, container_name = docker_cmd.build_task_docker_skeleton(
            task_id=runtime_task_id, gpu_id=_assigned_gpu_id(), runtime_label="protenix2dock")
        for host_dir in (work_root, results_root):
            command.extend(["--volume", f"{host_dir}:{host_dir}"])
        docker_cmd.protenix_runtime_mounts(command)
        command.extend(docker_cmd.sanitize_docker_extra_args(
            shlex.split(str(PROTENIX_DOCKER_EXTRA_ARGS or ""))))
        image, python_bin = docker_cmd.image_and_python()
        command.extend([
            image, python_bin, P2D_SCRIPT,
            "--mode", "peptide",
            "--input", str(staged_complex),
            "--output_dir", str(output_dir),
            "--work_dir", str(work_root / "p2d"),
            "--msa_cache_dir", str(msa_cache),
            "--msa_mode", "env",
            "--seed", str(seed),
            "--peptide_chain", scaffold.binder,
            "--peptide_sequence", binder.sequence,
            "--blind_peptide",
        ])
        if request.bonds:
            command.extend(["--bond_pairs", f"{scaffold.binder}:1:N,{scaffold.binder}:{len(binder.sequence)}:C"])
        if ctx.options.get("low_vram"):
            command.append("--low_vram")

        log_path = results_root / "protenix2dock_docker.log"
        remove_container(container_name)
        print("运行 Protenix2Dock Docker: " + " ".join(shlex.quote(part) for part in command), file=sys.stderr)
        return_code, tail_text = run_docker_streaming(command, str(log_path))
        if return_code != 0:
            raise RuntimeError(
                f"Protenix2Dock Docker run failed with exit code {return_code}. "
                f"{readable_docker_failure_diagnosis(return_code, tail_text)}\n"
                f"Last output:\n{tail_text}\nFull log: {log_path}")
        _raise_if_protenix_reported_error_without_structure(output_dir, SAMPLE_NAME)
        if locate_protenix_structure_file(output_dir, SAMPLE_NAME) is None:
            raise RuntimeError(f"Protenix2Dock finished without a structure.\nLast output:\n{tail_text}\nFull log: {log_path}")

        engine_input = json.loads((work_root / "p2d" / "input.json").read_text(encoding="utf-8"))
        create_protenix_archive(
            output_archive_path=ctx.output_archive_path,
            protenix_json=engine_input,
            yaml_content=request.source_yaml,
            input_name=SAMPLE_NAME,
            chain_msa_paths={chain: str(path) for chain, path in msa_sources.items()},
            protenix_output_dir=str(output_dir),
            extra_files=[
                (staged_complex, "protenix2dock/staged_complex.pdb"),
                (log_path, "protenix/protenix2dock_docker.log"),
            ],
        )
