from __future__ import annotations

from typing import ClassVar

from backend.runtime.backends.base import BackendRunContext, CyclicMode, DeliveryMode, StructureBackend
from backend.runtime.backends.request import PredictionRequest
from backend.runtime.ccd import CcdCatalog


class _NoResidueCatalog(CcdCatalog):
    name = "nesso"
    read = staticmethod(lambda: frozenset())


class NessoBackend(StructureBackend):
    name = "nesso"
    cyclic_mode = CyclicMode.NONE
    template_mode = DeliveryMode.NONE
    msa_mode = DeliveryMode.NONE
    supported_entity_kinds: ClassVar[frozenset[str]] = frozenset({"protein", "ligand"})

    def ccd_catalog(self) -> CcdCatalog:
        return _NoResidueCatalog()

    def validate(self, request: PredictionRequest, custom_ccd_molecules=None) -> None:
        from backend.core.engine_capabilities import engine_modification_support

        unsupported = sorted({e.kind for e in request.entities} - self.supported_entity_kinds)
        if unsupported:
            raise ValueError(f"{self.name} accepts protein and ligand chains only, not {', '.join(unsupported)}")
        super().validate(request, custom_ccd_molecules)
        if not engine_modification_support(self.name)["standard_ccd"] and custom_ccd_molecules:
            raise ValueError(f"{self.name} does not take custom residues")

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
