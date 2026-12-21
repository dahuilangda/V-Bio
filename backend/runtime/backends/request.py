from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator

import yaml

ENTITY_KINDS = frozenset({"protein", "rna", "dna", "ligand", "ion"})
STANDARD_RESIDUES = frozenset("ACDEFGHIKLMNPQRSTVWY")
NUCLEOTIDES = frozenset("ACGTU")


@dataclass
class Modification:
    position: int
    ccd: str


@dataclass
class SequenceEntity:
    kind: str
    chain_id: str
    ids: list[str]
    sequence: str = ""
    modifications: list[Modification] = field(default_factory=list)
    cyclic: bool = False
    smiles: str = ""
    ccd: list[str] = field(default_factory=list)
    raw: dict = field(default_factory=dict)


@dataclass
class BondSpec:
    chain1: str
    residue1: int
    atom1: str
    chain2: str
    residue2: int
    atom2: str


@dataclass
class PredictionRequest:
    entities: list[SequenceEntity]
    bonds: list[BondSpec]
    other_constraints: list[dict]
    source_yaml: str
    custom_ccd_molecules: list[dict] = field(default_factory=list)
    properties: list[dict] = field(default_factory=list)
    templates: object | None = None
    alignments: object | None = None

    @classmethod
    def empty(cls) -> "PredictionRequest":
        return cls(entities=[], bonds=[], other_constraints=[], source_yaml="")

    def entity_by_chain(self, chain: str) -> SequenceEntity | None:
        return next((e for e in self.entities if e.chain_id == chain), None)

    def polymer_chains(self) -> dict[str, SequenceEntity]:
        chains: dict[str, SequenceEntity] = {}
        for e in self.entities:
            if e.kind not in ("protein", "rna", "dna") or not e.sequence:
                continue
            for chain in e.ids or ([e.chain_id] if e.chain_id else []):
                chains[chain] = e
        return chains

    def sequence_lengths(self) -> dict[str, int]:
        return {chain: len(e.sequence) for chain, e in self.polymer_chains().items()}

    def pocket_binder_chain(self) -> str | None:
        for constraint in self.other_constraints:
            if isinstance(constraint, dict) and isinstance(constraint.get("pocket"), dict):
                return str(constraint["pocket"].get("binder") or "").strip() or None
        return None

    def property_binder_chain(self) -> str | None:
        for prop in self.properties:
            if not isinstance(prop, dict):
                continue
            direct = str(prop.get("binder") or prop.get("ligand") or "").strip()
            if direct:
                return direct
            affinity = prop.get("affinity")
            if isinstance(affinity, dict):
                nested = str(affinity.get("binder") or affinity.get("ligand") or "").strip()
                if nested:
                    return nested
        return None

    def binder_chain(self) -> str | None:
        return self.pocket_binder_chain() or self.property_binder_chain()

    @classmethod
    def from_yaml(cls, yaml_text: str) -> "PredictionRequest":
        data = yaml.safe_load(yaml_text)
        if not isinstance(data, dict):
            raise ValueError("the document must be a mapping with a sequences list")
        entities: list[SequenceEntity] = []
        bonds: list[BondSpec] = []
        other: list[dict] = []

        sequences = data.get("sequences")
        if not isinstance(sequences, list) or not sequences:
            raise ValueError("the document needs a non-empty sequences list")
        for position, item in enumerate(sequences, start=1):
            if not isinstance(item, dict) or len(item) != 1 or not isinstance(next(iter(item.values())), dict):
                raise ValueError(f"sequences[{position}] must hold exactly one entity")
            kind, body = next(iter(item.items()))
            if kind not in ENTITY_KINDS:
                raise ValueError(f"sequences[{position}]: unknown entity type '{kind}'")
            entities.append(_parse_entity(kind, body))

        for constraint in data.get("constraints") or []:
            if not isinstance(constraint, dict):
                raise ValueError("each constraint must be a mapping")
            bond = constraint.get("bond")
            if "bond" in constraint:
                if not isinstance(bond, dict):
                    raise ValueError("constraint bond must be a mapping of atom1 and atom2")
                bonds.append(_parse_bond(bond))
            else:
                other.append(constraint)

        raw_properties = data.get("properties")
        if isinstance(raw_properties, dict):
            properties = [raw_properties]
        elif isinstance(raw_properties, list):
            properties = [entry for entry in raw_properties if isinstance(entry, dict)]
        else:
            properties = []

        _validate_entities(entities)
        return cls(entities=entities, bonds=bonds, other_constraints=other,
                   source_yaml=yaml_text,
                   custom_ccd_molecules=data.get("custom_ccd_molecules")
                   if isinstance(data.get("custom_ccd_molecules"), list) else [],
                   properties=properties)

    def to_yaml(self) -> str:
        sequences = []
        for e in self.entities:
            body: dict[str, Any] = {"id": e.ids or e.chain_id}
            if e.kind in ("protein", "rna", "dna"):
                body["sequence"] = e.sequence
                if e.modifications:
                    body["modifications"] = [
                        {"position": m.position, "ccd": m.ccd} for m in e.modifications]
                if e.cyclic:
                    body["cyclic"] = True
            elif e.smiles:
                body["smiles"] = e.smiles
            elif e.ccd:
                body["ccd"] = e.ccd
            sequences.append({e.kind: body})
        constraints = [{"bond": {
            "atom1": [b.chain1, b.residue1, b.atom1],
            "atom2": [b.chain2, b.residue2, b.atom2],
        }} for b in self.bonds] + self.other_constraints
        data = {"sequences": sequences}
        if constraints:
            data["constraints"] = constraints
        if self.properties:
            data["properties"] = self.properties
        if self.custom_ccd_molecules:
            data["custom_ccd_molecules"] = self.custom_ccd_molecules
        return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def _validate_entities(entities: list[SequenceEntity]) -> None:
    seen: set[str] = set()
    for entity in entities:
        if not entity.ids:
            raise ValueError(f"{entity.kind} entity needs a chain id")
        clash = sorted(seen.intersection(entity.ids))
        if clash:
            raise ValueError(f"chain id {', '.join(clash)} is used more than once")
        seen.update(entity.ids)
        alphabet = {"protein": STANDARD_RESIDUES, "dna": frozenset("ACGT"), "rna": NUCLEOTIDES}.get(entity.kind)
        if alphabet:
            unknown = sorted(set(entity.sequence.upper()) - alphabet)
            if unknown:
                raise ValueError(
                    f"chain {entity.chain_id}: non-standard residue {''.join(unknown)}; "
                    "protein modifications are declared per position")
        if entity.kind == "ligand":
            sources = [name for name in ("smiles", "ccd") if getattr(entity, name)]
            if len(sources) != 1:
                raise ValueError(f"ligand chain {entity.chain_id} needs exactly one of smiles or ccd")


def cyclic_proteins(data: dict) -> Iterator[tuple[dict, dict, list, int]]:
    for entity in data.get("sequences") or []:
        protein = entity.get("protein") if isinstance(entity, dict) else None
        if not isinstance(protein, dict) or not protein.pop("cyclic", False):
            continue
        chain_ids = protein.get("id")
        chain_ids = chain_ids if isinstance(chain_ids, list) else [chain_ids]
        length = len("".join(str(protein.get("sequence") or "").split()))
        if length < 2 or not all(chain_ids):
            raise ValueError("cyclic chain needs a sequence of at least two residues and a chain id")
        yield entity, protein, chain_ids, length


BondEndpoint = tuple[str, int, str]


def cyclic_lengths(
    proteins: dict[str, int], pairs: Iterable[tuple[BondEndpoint, BondEndpoint]]
) -> dict[str, int]:
    lengths = {}
    for first, last in pairs:
        chain = first[0]
        length = proteins.get(chain, 0)
        if length < 2 or chain != last[0]:
            continue
        if {first[1:], last[1:]} == {(1, "N"), (length, "C")}:
            lengths[chain] = length
    return lengths


def head_to_tail_bond(chain_id: str, length: int) -> dict:
    return {"bond": {"atom1": [chain_id, 1, "N"], "atom2": [chain_id, length, "C"]}}


def with_cyclic_bonds(data: dict) -> dict:
    if not isinstance(data.get("constraints"), list):
        data["constraints"] = []
    data["constraints"].extend(
        head_to_tail_bond(chain_id, length)
        for _entity, _protein, chain_ids, length in cyclic_proteins(data)
        for chain_id in chain_ids
    )
    return data


def _parse_entity(kind: str, entity: dict) -> SequenceEntity:
    raw_ids = entity.get("id")
    if isinstance(raw_ids, list) and raw_ids:
        ids = [str(x) for x in raw_ids]
    elif raw_ids:
        ids = [str(raw_ids)]
    else:
        ids = []
    modifications = [
        Modification(position=int(m["position"]), ccd=str(m["ccd"]))
        for m in (entity.get("modifications") or [])
        if isinstance(m, dict) and m.get("ccd")
    ]
    return SequenceEntity(
        kind=kind,
        chain_id=ids[0] if ids else "",
        ids=ids,
        sequence=str(entity.get("sequence") or ""),
        modifications=modifications,
        cyclic=bool(entity.get("cyclic")),
        smiles=str(entity.get("smiles") or ""),
        ccd=[c for c in (entity.get("ccd") if isinstance(entity.get("ccd"), list)
                         else [entity.get("ccd")]) if c],
        raw=entity,
    )


def _parse_bond_atom(atom, name: str) -> tuple[str, int, str]:
    if not isinstance(atom, (list, tuple)) or len(atom) != 3 or not all(part is not None for part in atom):
        raise ValueError(f"bond {name} must be [chain_id, residue_index, atom_name]")
    chain, residue, label = (str(part).strip() for part in atom)
    if not chain or not label:
        raise ValueError(f"bond {name} needs a chain id and an atom name")
    try:
        return chain, int(residue), label
    except ValueError as exc:
        raise ValueError(f"bond {name} residue index must be an integer, got {residue!r}") from exc


def _parse_bond(bond: dict) -> BondSpec:
    chain1, residue1, atom1 = _parse_bond_atom(bond.get("atom1"), "atom1")
    chain2, residue2, atom2 = _parse_bond_atom(bond.get("atom2"), "atom2")
    return BondSpec(chain1=chain1, residue1=residue1, atom1=atom1,
                    chain2=chain2, residue2=residue2, atom2=atom2)
