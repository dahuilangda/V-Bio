from __future__ import annotations

from typing import ClassVar

from backend.runtime.backends.base import BackendRunContext, CyclicMode, DeliveryMode, StructureBackend
from backend.runtime.backends.request import PredictionRequest, SequenceEntity
from backend.runtime.ccd import CcdCatalog, ImageCcdCatalog, normalize_ccd_code

_NESSO_CCD_READER = """
import os
from pathlib import Path
from huggingface_hub import hf_hub_download
from nesso.data.yaml_input import load_ccd_mol_dict
from nesso.main import HF_REPO_ID, resolve_model_revision

path = hf_hub_download(
    repo_id=HF_REPO_ID,
    filename="ccd.pkl",
    revision=resolve_model_revision(None),
    cache_dir=Path(os.environ["NESSO_CONTAINER_CACHE_DIR"]) / "huggingface",
    local_files_only=True,
)
codes = load_ccd_mol_dict(Path(path))
"""


def ligand_ccd(entity: SequenceEntity) -> str:
    if len(entity.ccd) != 1 or not (code := normalize_ccd_code(entity.ccd[0])):
        raise ValueError(f"Nesso ligand chain {entity.chain_id} requires a single CCD code.")
    return code


class NessoBackend(StructureBackend):
    name = "nesso"
    accepts_platform_ccd = False
    cyclic_mode = CyclicMode.NONE
    template_mode = DeliveryMode.NONE
    msa_mode = DeliveryMode.NONE
    default_seed = 42
    supported_entity_kinds: ClassVar[frozenset[str]] = frozenset({"protein", "ligand"})

    def ccd_catalog(self) -> CcdCatalog:
        from backend.core import config

        cache = config.NESSO_CONTAINER_CACHE_DIR
        return ImageCcdCatalog(
            self.name, config.NESSO_DOCKER_IMAGE, "python", _NESSO_CCD_READER,
            volumes=[(config.NESSO_HOST_CACHE_DIR, cache)],
            env={"NESSO_CONTAINER_CACHE_DIR": cache, "NESSO_MODEL_REVISION": config.NESSO_MODEL_REVISION,
                 "HF_HUB_OFFLINE": "1"},
        )

    def validate(self, request: PredictionRequest, custom_ccd_molecules=None) -> None:
        unsupported = sorted({e.kind for e in request.entities} - self.supported_entity_kinds)
        if unsupported:
            raise ValueError(f"{self.name} accepts protein and ligand chains only, not {', '.join(unsupported)}")
        super().validate(request, custom_ccd_molecules)
        for entity in request.entities:
            if entity.kind == "ligand" and not entity.smiles:
                ligand_ccd(entity)

    def execute(self, request: PredictionRequest, ctx: BackendRunContext) -> None:
        request = self.prepare(
            request, ctx.options.get("custom_ccd_molecules"), ctx.options.get("templates"),
            ctx.options.get("alignments"))
        from backend.runtime.nesso_backend import run_nesso_backend

        run_nesso_backend(
            temp_dir=ctx.temp_dir,
            yaml_content=request.source_yaml,
            output_archive_path=ctx.output_archive_path,
            seed=ctx.seed,
            task_id=ctx.task_id,
            low_vram=bool(ctx.options.get("low_vram", False)),
        )
