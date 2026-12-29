from __future__ import annotations

from backend.runtime.backends.af3 import Af3Backend
from backend.runtime.backends.boltz import BoltzBackend
from backend.runtime.backends.esmfold2 import EsmFold2Backend
from backend.runtime.backends.mol1 import Mol1Backend
from backend.runtime.backends.nesso import NessoBackend
from backend.runtime.backends.base import DeliveryMode, StructureBackend
from backend.runtime.backends.protenix import ProtenixBackend
from backend.runtime.backends.protenix2dock import Protenix2DockBackend
from backend.runtime.backends.request import PredictionRequest

_REGISTRY: dict[str, StructureBackend] = {}
_ALIASES = {"boltz2dock": "boltz", "mol1dock": "mol1", "nesso1": "nesso", "nesso-1": "nesso"}
_DESIGN_PREDICTORS = {"protenix2dock": "protenix"}


def _canonical(name: str) -> str:
    token = str(name or "").strip().lower()
    return _ALIASES.get(token, token)


def structure_backend(name: str, workflow: str = "prediction") -> StructureBackend:
    token = _canonical(name)
    if workflow == "peptide_design":
        token = _DESIGN_PREDICTORS.get(token, token)
    backend = _REGISTRY.get(token)
    if backend is None:
        raise ValueError(f"no migrated structure backend for '{name}'")
    return backend


def is_structure_backend(name: str) -> bool:
    return _canonical(name) in _REGISTRY


def validate_prediction_input(backend: str, yaml_content: str, custom_ccd_molecules,
                              template_inputs=None, workflow: str = "prediction", protenix2dock_mode: str = "fixed") -> PredictionRequest:
    engine = structure_backend(backend, workflow)
    request = PredictionRequest.from_yaml(yaml_content)
    engine.validate_ccd_input(request, custom_ccd_molecules)
    if isinstance(engine, Protenix2DockBackend):
        engine.validate_templates(request, template_inputs, mode=protenix2dock_mode)
    else:
        engine.validate_templates(request, template_inputs)
    return engine.prepare(request, custom_ccd_molecules)


def resolve_ccd_before_gpu(backend: str, yaml_content: str, custom_ccd_molecules,
                           workflow: str = "prediction") -> dict | None:
    if not is_structure_backend(backend):
        return None
    engine = structure_backend(backend, workflow)
    request = PredictionRequest.from_yaml(yaml_content)
    request = engine.prepare(request, custom_ccd_molecules)
    resolution = engine.resolve_ccd_codes(
        request, engine.validate_ccd_input(request, custom_ccd_molecules))
    return {"molecules": resolution.molecules, "remap": resolution.remap}


for _backend in (BoltzBackend(), Af3Backend(), ProtenixBackend(), Protenix2DockBackend(),
                 Mol1Backend(), EsmFold2Backend(), NessoBackend()):
    _REGISTRY[_backend.name] = _backend


def _validate_matrix() -> None:
    from backend.core.engine_capabilities import ENGINES, engine_features

    for name in ENGINES:
        backend = _REGISTRY.get(_canonical(name))
        workflow = backend.workflow if backend is not None else None
        features = engine_features(name, workflow)
        for feature, attribute in (("cyclic", "cyclic_mode"), ("template", "template_mode"), ("msa", "msa_mode")):
            supported = backend is not None and getattr(backend, attribute) is not type(getattr(backend, attribute)).NONE
            if bool(features.get(feature)) != supported:
                raise ValueError(f"引擎能力矩阵与后端不一致: {name}.{feature}")
        if backend is not None and backend.scores_affinity != (features["affinity"] == "postprocess"):
            raise ValueError(f"引擎能力矩阵与后端不一致: {name}.affinity")


_validate_matrix()
