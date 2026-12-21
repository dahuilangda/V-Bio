from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections import Counter
from enum import Enum
from dataclasses import dataclass, field
from typing import Any, Callable, ClassVar, Iterable, Mapping, TYPE_CHECKING

import yaml

from backend.core.errors import UserInputError
from backend.runtime.backends.request import (
    PredictionRequest,
    cyclic_proteins,
    with_cyclic_bonds,
)
from backend.runtime.ccd import CcdCatalog, normalize_ccd_code
from backend.runtime.backends.residues import CustomResidues, ResidueNomenclature

if TYPE_CHECKING:
    from rdkit import Chem


@dataclass
class BackendRunContext:
    temp_dir: str
    yaml_content: str
    output_archive_path: str
    seed: int
    task_id: str | None = None
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CcdResolution:
    molecules: list[dict]
    remap: dict[str, str] = field(default_factory=dict)


class CyclicMode(str, Enum):
    NATIVE = "native"
    BOND = "bond"
    MOLECULE = "molecule"
    NONE = "none"


class DeliveryMode(str, Enum):
    DOCUMENT = "document"
    PAYLOAD = "payload"
    NONE = "none"


def _referenced_ccd_codes(request: PredictionRequest) -> set[str]:
    codes = {normalize_ccd_code(m.ccd) for entity in request.entities for m in entity.modifications}
    codes |= {normalize_ccd_code(c) for entity in request.entities for c in entity.ccd}
    codes.discard("")
    return codes


def _platform_ccd_codes() -> frozenset[str]:
    from backend.runtime.bicyclic_linkers import atom_map
    from backend.runtime.peptide_design_backend import PEPTIDE_PRESET_CUSTOM_CCD_MOLECULES

    return frozenset(PEPTIDE_PRESET_CUSTOM_CCD_MOLECULES) | frozenset(atom_map())


class StructureBackend(ABC):
    name: ClassVar[str] = ""
    ccd_code_pattern: ClassVar[str] = r"[A-Z0-9_-]{1,12}"
    serializes_ccd_blocks: ClassVar[bool] = True
    ccd_alias_length: ClassVar[int | None] = None
    accepts_platform_ccd: ClassVar[bool] = True
    injects_referenced_presets: ClassVar[bool] = False
    validates_ccd_mmcif: ClassVar[bool] = False
    cyclic_mode: ClassVar[CyclicMode]
    template_mode: ClassVar[DeliveryMode]
    msa_mode: ClassVar[DeliveryMode]
    scores_affinity: ClassVar[bool] = False
    chain_id_rule: ClassVar[tuple[Callable[[str], bool], str] | None] = None
    chain_id_requirement: ClassVar[str | None] = None
    workflow: ClassVar[str | None] = None
    residue_nomenclature: ClassVar[ResidueNomenclature] = ResidueNomenclature.INDEXED
    default_seed: ClassVar[int] = 101
    _catalog: CcdCatalog | None = None

    @classmethod
    def supported_constraints(cls) -> frozenset[str]:
        from backend.core.engine_capabilities import engine_constraints
        return engine_constraints(cls.name, cls.workflow)

    @abstractmethod
    def ccd_catalog(self) -> CcdCatalog:
        pass

    def check_ccd_codes(self, codes: Iterable[str]) -> None:
        accepted = re.compile(self.ccd_code_pattern)
        normalized = {normalize_ccd_code(code) for code in codes}
        rejected = sorted(code for code in normalized if not accepted.fullmatch(code))
        if rejected:
            raise UserInputError(f"{self.name} 不接受的 CCD 编码: {', '.join(rejected)}")

    def build_ccd(self, molecules: list[dict]) -> None:
        from backend.runtime.custom_ccd_builder import (
            build_custom_ccd_bundle,
            build_custom_ccd_mol,
        )

        if not self.serializes_ccd_blocks:
            for molecule in molecules:
                if molecule["kind"] == "residue":
                    build_custom_ccd_mol(
                        molecule["smiles"], kind="residue", backbone=molecule["backbone"],
                        amidated=molecule["cTerminalAmidated"])
            return
        bundle, _ = build_custom_ccd_bundle(molecules)
        if self.validates_ccd_mmcif:
            from backend.runtime.ccd_contract import validate_ccd_additions
            validate_ccd_additions(bundle)

    def custom_residues(self, molecules: list[dict]) -> CustomResidues:
        """The custom components of a job, in the form this backend hands them to its predictor."""
        return CustomResidues(self.custom_component_mols(molecules), self.residue_nomenclature)

    def residue_geometry_options(self, request: PredictionRequest, options: Mapping[str, Any]) -> dict[str, Any]:
        """Predictor options that keep the chemistry of modified residues, laid over the job's options."""
        return {}

    def resolve_seed(self, seed: int | None) -> int:
        """The seed a job runs with when the request names none."""
        return self.default_seed if seed is None else seed

    def msa_mode_label(self, yaml_content: str, requested_mode: str) -> str:
        """MSA mode of a job as the task list labels it."""
        from backend.services.common_utils import ProteinMsaMode, extract_protein_msa_policies

        if self.msa_mode is DeliveryMode.NONE or requested_mode == "none":
            return "none"
        modes = {policy.mode for policy in extract_protein_msa_policies(yaml_content)}
        if ProteinMsaMode.EXTERNAL in modes:
            return requested_mode
        return ProteinMsaMode.PROVIDED.value if ProteinMsaMode.PROVIDED in modes else "none"

    def custom_component_mols(self, molecules: list[dict]) -> dict[str, Chem.Mol]:
        """The custom components in the platform's own definition, keyed by CCD code."""
        from backend.runtime.custom_ccd_builder import build_custom_ccd_mols

        return build_custom_ccd_mols(molecules)

    def validate_ccd_input(self, request: PredictionRequest, custom_ccd_molecules) -> CcdResolution:
        from backend.runtime.custom_ccd_builder import normalize_custom_ccd_molecules

        self.validate_modifications(request, custom_ccd_molecules)
        molecules = normalize_custom_ccd_molecules(custom_ccd_molecules or [])
        if self.injects_referenced_presets:
            from backend.runtime.peptide_design_backend import merge_referenced_preset_molecules
            molecules = merge_referenced_preset_molecules(molecules, request.source_yaml)
        molecules = [dict(molecule) for molecule in molecules]
        self.check_ccd_codes(_referenced_ccd_codes(request) | {m["ccd"] for m in molecules})
        for entity in request.entities:
            stacked = sorted(
                position for position, count
                in Counter(m.position for m in entity.modifications).items() if count > 1)
            if stacked:
                raise UserInputError(
                    f"链 {entity.chain_id} 第 {', '.join(map(str, stacked))} 位叠加了多个修饰；"
                    "每个残基位只能有一个修饰，需要叠加时请合并为一个自定义残基。")
        self.build_ccd(molecules)
        return CcdResolution(molecules=molecules)

    def resolve_ccd_codes(self, request: PredictionRequest,
                          resolution: CcdResolution) -> CcdResolution:
        referenced = _referenced_ccd_codes(request)
        if not resolution.molecules and not referenced:
            return resolution
        if self._catalog is None:
            self._catalog = self.ccd_catalog()
        molecules = [dict(molecule) for molecule in resolution.molecules]
        defined = {str(m["ccd"]) for m in molecules}
        if self.accepts_platform_ccd:
            defined.update(_platform_ccd_codes())
        missing = self._catalog.missing(referenced - defined)
        if missing:
            raise UserInputError(
                f"{self.name} 无法解析 CCD 编码: {', '.join(missing)}。"
                "请使用该引擎支持的 CCD 编码。")
        remap = self._catalog.rename_collisions(molecules, alias_length=self.ccd_alias_length)
        return CcdResolution(molecules=molecules, remap=remap)

    def ccd_resolution(self, request: PredictionRequest, options: Mapping[str, Any]) -> CcdResolution:
        prepared = options.get("ccd_resolution")
        if prepared is not None:
            return CcdResolution(molecules=prepared["molecules"], remap=prepared["remap"])
        return self.resolve_ccd_codes(
            request, self.validate_ccd_input(request, options.get("custom_ccd_molecules")))

    def resolve_cyclic(self, request: PredictionRequest, custom_ccd_molecules=None) -> PredictionRequest:
        if not any(e.cyclic for e in request.entities):
            return request
        if self.cyclic_mode is CyclicMode.NONE:
            raise UserInputError(f"{self.name} 不支持蛋白链首尾环化。")
        if self.cyclic_mode is CyclicMode.NATIVE:
            return request
        if any(e.cyclic and e.kind != "protein" for e in request.entities):
            raise UserInputError(f"{self.name} 只支持蛋白链首尾环化。")
        from backend.runtime.run_single_prediction import validate_amidated_terminal_constraints

        validate_amidated_terminal_constraints(request.source_yaml, custom_ccd_molecules)
        data = yaml.safe_load(request.source_yaml)
        if self.cyclic_mode is CyclicMode.BOND:
            return PredictionRequest.from_yaml(
                yaml.safe_dump(with_cyclic_bonds(data), sort_keys=False, allow_unicode=True))

        from backend.runtime.cyclic_peptide import build_cyclic_peptide

        bonded_chains = {
            str(atom[0])
            for constraint in data.get("constraints") or []
            if isinstance(constraint, dict) and isinstance(constraint.get("bond"), dict)
            for atom in (constraint["bond"].get("atom1") or [], constraint["bond"].get("atom2") or [])
            if atom}
        residues = {}
        for entity, protein, chain_ids, _length in cyclic_proteins(data):
            if bonded_chains & set(map(str, chain_ids)):
                raise UserInputError(f"{self.name} 的环肽链不能再参与其他共价键。")
            smiles, sizes = build_cyclic_peptide(protein, custom_ccd_molecules or [])
            residues.update((chain_id, sizes) for chain_id in chain_ids)
            entity.clear()
            entity["ligand"] = {"id": protein.get("id"), "smiles": smiles}
        request = PredictionRequest.from_yaml(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
        request.molecule_residues = residues
        return request

    def validate_templates(self, request: PredictionRequest, template_inputs=()) -> None:
        from backend.runtime.constraints_pipeline import build_chain_sequence_map

        uploads = list(template_inputs or [])
        if not uploads:
            return
        if self.template_mode is DeliveryMode.NONE:
            raise UserInputError(f"{self.name} 不支持结构模板。")
        chains = set(build_chain_sequence_map(yaml.safe_load(request.source_yaml) or {}))
        for upload in uploads:
            targets = [str(chain) for chain in upload.get("target_chain_ids") or []]
            if not targets:
                raise UserInputError(f"模板 {upload.get('file_name')} 未指定目标链。")
            unknown = [chain for chain in targets if chain not in chains]
            if unknown:
                raise UserInputError(f"模板 {upload.get('file_name')} 的目标链 {unknown} 不在输入的蛋白序列中。")

    def _document(self, request: PredictionRequest, yaml_text: str) -> PredictionRequest:
        document = PredictionRequest.from_yaml(yaml_text)
        document.molecule_residues = request.molecule_residues
        document.templates = request.templates
        document.alignments = request.alignments
        return document

    def resolve_templates(self, request: PredictionRequest, templates) -> PredictionRequest:
        if not templates or self.template_mode is not DeliveryMode.DOCUMENT:
            return request
        from backend.runtime.templates import with_document_templates

        return self._document(request, with_document_templates(request.source_yaml, templates.document))

    def resolve_msa(self, request: PredictionRequest, alignments) -> PredictionRequest:
        if not alignments or self.msa_mode is not DeliveryMode.DOCUMENT:
            return request
        from backend.runtime.msa_pipeline import with_alignment_paths

        return self._document(request, with_alignment_paths(request.source_yaml, alignments))

    def prepare(self, request: PredictionRequest, custom_ccd_molecules=None, templates=None,
                alignments=None) -> PredictionRequest:
        from backend.runtime.constraints_pipeline import remap_constraints_by_template_alignment
        from backend.runtime.custom_ccd_builder import normalize_custom_ccd_molecules

        if templates and templates.payloads and self.template_mode is DeliveryMode.NONE:
            raise UserInputError(f"{self.name} 不支持结构模板。")
        if alignments and alignments.paths and self.msa_mode is DeliveryMode.NONE:
            raise UserInputError(f"{self.name} 不支持 MSA。")
        molecules = normalize_custom_ccd_molecules(custom_ccd_molecules or [])
        request = self.resolve_cyclic(request, molecules)
        request.templates = templates
        request.alignments = alignments
        request = self.resolve_templates(request, templates)
        request = self.resolve_msa(request, alignments)
        if templates and templates.payloads:
            request = self._document(
                request, remap_constraints_by_template_alignment(request.source_yaml, templates.payloads))
        self.validate(request, molecules)
        return self.post_validate(request)

    def validate(self, request: PredictionRequest, custom_ccd_molecules=None) -> None:
        supported = self.supported_constraints()
        present = set()
        if request.bonds:
            present.add("bond")
        for constraint in request.other_constraints:
            if isinstance(constraint, dict):
                present.update(constraint)
        unsupported = sorted(present - supported)
        if unsupported:
            raise ValueError(
                f"constraints {unsupported} are not supported by the {self.name} backend")
        if self.chain_id_rule is not None:
            rejected = sorted({chain for entity in request.entities for chain in entity.ids if not self.chain_id_rule(chain)})
            if rejected:
                raise UserInputError(
                    f"{self.name} 要求链 id{self.chain_id_error}，以下不符合: {', '.join(rejected)}")
        self.validate_modifications(request, custom_ccd_molecules)

    def validate_modifications(self, request: PredictionRequest,
                               custom_ccd_molecules=None) -> None:
        from backend.core.engine_capabilities import engine_modification_support
        support = engine_modification_support(self.name, self.workflow)
        has_modifications = any(e.modifications for e in request.entities)
        if has_modifications and not support["standard_ccd"]:
            raise ValueError(
                f"{self.name} backend does not support CCD residue modifications")
        if custom_ccd_molecules and not support["custom_residue_upload"]:
            raise ValueError(
                f"{self.name} backend does not support custom residue uploads")
        lengths = request.sequence_lengths()
        chains = set(lengths) | {
            chain for e in request.entities for chain in (e.ids or [e.chain_id])
        }
        for bond in request.bonds:
            for chain, residue in ((bond.chain1, bond.residue1),
                                   (bond.chain2, bond.residue2)):
                if chain not in chains:
                    raise ValueError(f"bond constraint references unknown chain: {chain}")
                expected = lengths.get(chain)
                if expected and not 1 <= residue <= expected:
                    raise ValueError(
                        f"bond residue {residue} out of range 1..{expected} for chain {chain}")

    def post_validate(self, request: PredictionRequest) -> PredictionRequest:
        return request

    @abstractmethod
    def execute(self, request: PredictionRequest, ctx: BackendRunContext) -> None:
        pass
