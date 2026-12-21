from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping, Optional

import yaml

from backend.runtime.backends.base import (
    BackendRunContext,
    CyclicMode,
    DeliveryMode,
    StructureBackend,
)
from backend.runtime.backends.request import PredictionRequest
from backend.runtime.backends.residues import ResidueNomenclature
from backend.runtime.ccd import BOLTZ_CCD_ALIAS_LENGTH, CcdCatalog, ImageCcdCatalog, apply_custom_ccd_code_remap

if TYPE_CHECKING:
    from rdkit import Chem


_BOLTZ_CCD_READER = (
    "import pickle\n"
    "with open('{cache}/ccd.pkl', 'rb') as handle:\n"
    "    codes = pickle.load(handle)")


def _boltz_cache_dirs() -> tuple[str, str]:
    from backend.core.config import BOLTZ2_CONTAINER_CACHE_DIR, BOLTZ2_HOST_CACHE_DIR

    host_cache_dir = str(BOLTZ2_HOST_CACHE_DIR or "").strip()
    container_cache_dir = str(BOLTZ2_CONTAINER_CACHE_DIR or "/root/.boltz").strip() or "/root/.boltz"
    return host_cache_dir, container_cache_dir


PLATFORM_ONLY_KEYS = ("use_msa_server", "msa_server_url", "msa_mode", "notify_email", "notify_context", "project_id", "low_vram",
                      "strict_ligand_confidence_contract", "rfd4_spec", "peptide_structure_input")
LOW_VRAM_PRECISION = "bf16-mixed"


def boltz_cli_arguments(predict_args, model_name, low_vram, data_path, out_dir) -> list[str]:
    """Arguments of the wrapper's predict command for one job."""
    cli_args = {key: value for key, value in predict_args.items() if key not in PLATFORM_ONLY_KEYS}
    if model_name:
        cli_args["model"] = model_name
    if low_vram:
        cli_args["max_parallel_samples"] = 1
        cli_args.setdefault("trainer_precision", LOW_VRAM_PRECISION)
    cli_args["data"] = data_path
    cli_args["out_dir"] = out_dir
    positional = [str(cli_args.pop("data"))]
    options = []
    for key, value in cli_args.items():
        if value is None:
            continue
        if isinstance(value, bool):
            if value:
                options.append(f"--{key}")
            continue
        options.extend([f"--{key}", str(value)])
    return positional + options


def boltz_component(mol: Chem.Mol) -> Chem.Mol:
    """A custom component in the form Boltz's own CCD preprocessing leaves it: heavy atoms, stereo assigned."""
    from rdkit import Chem

    component = Chem.RemoveHs(mol)
    Chem.AssignStereochemistry(component, cleanIt=True, force=True)
    return component


class BoltzBackend(StructureBackend):
    name = "boltz"
    cyclic_mode = CyclicMode.NATIVE
    ccd_alias_length = BOLTZ_CCD_ALIAS_LENGTH

    template_mode = DeliveryMode.DOCUMENT
    msa_mode = DeliveryMode.DOCUMENT
    injects_referenced_presets = True
    validates_ccd_mmcif = True
    residue_nomenclature = ResidueNomenclature.PDB

    def custom_component_mols(self, molecules: list[dict]) -> dict[str, Chem.Mol]:
        return {code: boltz_component(mol) for code, mol in super().custom_component_mols(molecules).items()}

    def residue_geometry_options(self, request: PredictionRequest, options: Mapping[str, Any]) -> dict[str, Any]:
        if options.get("model_name") not in (None, "boltz2") or not any(e.modifications for e in request.entities):
            return {}
        return {"use_potentials": True}

    def ccd_catalog(self) -> CcdCatalog:
        from backend.core.config import BOLTZ2_DOCKER_IMAGE

        host_cache_dir, container_cache_dir = _boltz_cache_dirs()
        if not host_cache_dir:
            raise RuntimeError("BOLTZ2_HOST_CACHE_DIR is required to resolve CCD codes.")
        return ImageCcdCatalog(
            self.name, BOLTZ2_DOCKER_IMAGE, "python",
            _BOLTZ_CCD_READER.format(cache=container_cache_dir),
            volumes=[(host_cache_dir, container_cache_dir)])

    def post_validate(self, request: PredictionRequest) -> PredictionRequest:
        from backend.runtime.constraints_pipeline import sanitize_constraints_for_chain_lengths
        from backend.runtime.run_single_prediction import (
            validate_amidated_terminal_constraints,
        )
        yaml_text = sanitize_constraints_for_chain_lengths(request.source_yaml)
        validate_amidated_terminal_constraints(
            yaml_text, request.custom_ccd_molecules)
        return self._document(request, yaml_text)

    def execute(self, request: PredictionRequest, ctx: BackendRunContext) -> None:
        request = self.prepare(
            request, ctx.options.get("custom_ccd_molecules"), ctx.options.get("templates"),
            ctx.options.get("alignments"))
        normalized_yaml = request.source_yaml

        from backend.core.config import (
            BASE_DIR,
            BOLTZ2_DOCKER_EXTRA_ARGS,
            BOLTZ2_DOCKER_IMAGE,
            BOLTZ2_DOCKER_SHM_SIZE,
        )
        from backend.runtime.constraints_pipeline import print_constraint_residue_summary
        from backend.runtime.custom_ccd_builder import (
            append_custom_residues_ccd_from_molecules,
            boltz_custom_ccd_aliases,
        )

        from backend.runtime.run_single_prediction import (
            prepare_task_boltz_custom_mols_dir,
        )
        from backend.runtime.ipsae_postprocess import (
            run_boltz_ipsae_postprocess,
        )
        from backend.runtime.archiving import (
            assert_boltz_preprocessing_succeeded,
            create_archive_with_a3m,
        )
        from backend.runtime.peptide_design_backend import (
            find_results_dir,
        )
        from backend.runtime.backends.support import (
            resolve_backend_results_root,
            resolve_backend_work_root,
        )
        from backend.runtime.docker_exec import remove_container, run_docker_streaming
        from backend.worker import docker_cmd
        from backend.worker.docker_cmd import (
            collect_gpu_device_group_ids,
            docker_args_has_flag,
            ensure_image,
            task_container_name,
            task_labels,
        )

        predict_args = {**(ctx.options.get("predict_args") or {}), **self.residue_geometry_options(request, ctx.options)}
        model_name = ctx.options.get("model_name")
        low_vram = bool(ctx.options.get("low_vram", False))
        ipsae_ligand_chain_id = ctx.options.get("ipsae_ligand_chain_id")

        host_cache_dir, container_cache_dir = _boltz_cache_dirs()
        ccd = self.ccd_resolution(request, ctx.options)
        custom_molecules = ccd.molecules
        if ccd.remap:
            normalized_yaml = apply_custom_ccd_code_remap(normalized_yaml, ccd.remap)
            print(f"[WARN] 自定义 CCD 编码冲突，已自动重命名: {ccd.remap}", file=sys.stderr)
        for molecule in custom_molecules:
            aliases = boltz_custom_ccd_aliases(molecule["ccd"])
            print(
                f"Registered custom residue CCD {molecule['ccd']} from drawn SMILES"
                + (f" aliases={','.join(aliases)}" if len(aliases) > 1 else "")
                + (f" at base residue {molecule['base_residue']}" if molecule.get("base_residue") else ""),
                file=sys.stderr,
            )
        residues = self.custom_residues(custom_molecules)
        normalized_yaml = residues.input_document(normalized_yaml)

        ensure_image(str(BOLTZ2_DOCKER_IMAGE or "").strip())
        print_constraint_residue_summary(normalized_yaml)

        results_root = resolve_backend_results_root(self.name, ctx.task_id, ctx.temp_dir)
        work_root = resolve_backend_work_root(results_root)
        tmp_yaml_path = str(work_root / 'data.yaml')
        with open(tmp_yaml_path, 'w', encoding="utf-8") as tmp_yaml:
            tmp_yaml.write(normalized_yaml)
        cmd_args = boltz_cli_arguments(
            predict_args, model_name, low_vram, tmp_yaml_path, str(results_root))

        gpu_arg = f"device={docker_cmd.assigned_gpu_id()}"

        image = (BOLTZ2_DOCKER_IMAGE or "").strip()

        extra_args = docker_cmd.engine_extra_args(BOLTZ2_DOCKER_EXTRA_ARGS)
        shm_size = str(BOLTZ2_DOCKER_SHM_SIZE or "").strip()

        runtime_task_id = str(ctx.task_id or os.environ.get("VBIO_TASK_ID") or "").strip()
        container_name = task_container_name(runtime_task_id, self.name)
        runtime_overridden = docker_args_has_flag(extra_args, "--runtime")

        docker_command = ["docker", "run", "--rm", *task_labels(runtime_task_id, self.name)]
        if not runtime_overridden:
            docker_command.extend(["--runtime", "nvidia"])
        if shm_size and not docker_args_has_flag(extra_args, "--shm-size") \
                and not docker_args_has_flag(extra_args, "--ipc"):
            docker_command.extend(["--shm-size", shm_size])

        docker_command.extend([
            "--gpus", gpu_arg,
            "--volume", f"{ctx.temp_dir}:{ctx.temp_dir}",
            "--volume", f"{results_root}:{results_root}",
            "--volume", f"{BASE_DIR}:/workspace/vbio:ro",
            "--workdir", "/workspace/vbio",
            "--env", "PYTHONPATH=/workspace/vbio",
        ])

        passthrough_env_keys = [
            "VBIO_DOWNLOAD_RETRIES",
            "BOLTZ_CCD_URL",
            "BOLTZ1_MODEL_URL",
            "BOLTZ2_MOLS_URL",
            "BOLTZ2_MODEL_URL",
            "BOLTZ2_AFFINITY_MODEL_URL",
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "NO_PROXY",
            "http_proxy",
            "https_proxy",
            "no_proxy",
        ]
        for env_key in passthrough_env_keys:
            env_val = str(os.environ.get(env_key, "") or "").strip()
            if env_val:
                docker_command.extend(["--env", f"{env_key}={env_val}"])
        if runtime_task_id:
            docker_command.extend(["--env", f"VBIO_TASK_ID={runtime_task_id}"])

        container_base_mols_dir = "/root/.boltz_base_mols"
        custom_mols_dir: Optional[Path] = None
        if residues.mols:
            custom_mols_dir = prepare_task_boltz_custom_mols_dir(
                ctx.temp_dir,
                residues.mols,
                Path(host_cache_dir) / "mols",
                container_base_mols_dir,
            )

        if custom_mols_dir and not host_cache_dir:
            raise RuntimeError("BOLTZ2_HOST_CACHE_DIR must be set to run Boltz with custom residues.")
        if host_cache_dir:
            os.makedirs(host_cache_dir, exist_ok=True)
            docker_command.extend(["--volume", f"{host_cache_dir}:{container_cache_dir}"])
            docker_command.extend(["--env", f"BOLTZ_CACHE={container_cache_dir}"])
            if custom_mols_dir:
                docker_command.extend(["--volume", f"{Path(host_cache_dir) / 'mols'}:{container_base_mols_dir}:ro"])
                docker_command.extend(["--volume", f"{custom_mols_dir}:{container_cache_dir}/mols:ro"])

        host_uid = os.getuid()
        host_gid = os.getgid()
        docker_command.extend(["--user", f"{host_uid}:{host_gid}"])
        for gid in collect_gpu_device_group_ids():
            docker_command.extend(["--group-add", str(gid)])

        docker_command.extend(extra_args)
        docker_command.append(image)
        docker_command.extend([
            "python",
            "/workspace/vbio/backend/runtime/boltz_wrapper.py",
            "predict",
            *cmd_args,
        ])

        remove_container(container_name)

        display_command = " ".join(shlex.quote(part) for part in docker_command)
        print(f"运行 Boltz2 Docker: {display_command}", file=sys.stderr)

        boltz_log_path = str(results_root / "boltz2_docker.log")
        return_code, tail_text = run_docker_streaming(docker_command, boltz_log_path)

        if return_code != 0:
            raise docker_cmd.docker_failure("Boltz2", return_code, tail_text, boltz_log_path)
        print(f"Boltz2 Docker 运行完成，日志已保存: {boltz_log_path}", file=sys.stderr)

        assert_boltz_preprocessing_succeeded(str(results_root / f"boltz_results_{Path(tmp_yaml_path).stem}"), normalized_yaml)

        output_directory_path = find_results_dir(str(results_root))
        if not os.listdir(output_directory_path):
            raise RuntimeError(f"Boltz result directory is empty: {output_directory_path}. Full log: {boltz_log_path}")
        residues.restore_output_names(Path(output_directory_path))

        extra_archive_files: list[tuple[Path, str]] = []
        try:
            parsed_yaml = yaml.safe_load(normalized_yaml)
            boltz_yaml_data = parsed_yaml if isinstance(parsed_yaml, dict) else {}
        except Exception as yaml_err:
            print(f"[WARN] Boltz IPSAE 后处理解析 YAML 失败，将跳过 IPSAE: {yaml_err}", file=sys.stderr)
            boltz_yaml_data = {}
        try:
            extra_archive_files.extend(
                run_boltz_ipsae_postprocess(
                    postprocess_base=results_root / "ipsae",
                    results_dir=Path(output_directory_path),
                    yaml_data=boltz_yaml_data,
                    explicit_ligand_chain=ipsae_ligand_chain_id,
                )
            )
        except Exception as err:
            print(f"[WARN] 运行 Boltz IPSAE 后处理失败: {err}", file=sys.stderr)

        append_custom_residues_ccd_from_molecules(extra_archive_files, custom_molecules, ctx.temp_dir, "boltz")
        input_record_path = work_root / "input.yaml"
        input_record_path.write_text(normalized_yaml)
        extra_archive_files.append((input_record_path, "boltz/input.yaml"))

        create_archive_with_a3m(
            ctx.output_archive_path,
            output_directory_path,
            normalized_yaml,
            extra_files=extra_archive_files,
        )
