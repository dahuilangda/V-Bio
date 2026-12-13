"""Custom residues as a predictor reads them."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

if TYPE_CHECKING:
    from rdkit import Chem


class ResidueNomenclature(str, Enum):
    """The atom names with which a predictor reads a custom residue."""
    INDEXED = "indexed"
    PDB = "pdb"


def _platform_names(mols: dict[str, Chem.Mol]) -> dict[str, dict[str, str]]:
    """The platform names of the custom residues' atoms, keyed by component code and predictor name."""
    from backend.runtime.custom_ccd_builder import boltz_custom_ccd_aliases
    from backend.runtime.pdb_atom_names import atom_name_map

    return {
        alias: {predicted: platform for platform, predicted in atom_name_map(mol).items()}
        for ccd, mol in mols.items()
        for alias in boltz_custom_ccd_aliases(ccd)
    }


@dataclass
class CustomResidues:
    """The custom components of a job, in the form a backend hands them to its predictor."""
    mols: dict[str, Chem.Mol]
    nomenclature: ResidueNomenclature = ResidueNomenclature.INDEXED

    def __post_init__(self) -> None:
        from backend.runtime.pdb_atom_names import adopt_pdb_atom_names

        if self.nomenclature is ResidueNomenclature.PDB:
            for mol in self.mols.values():
                if mol.HasProp("residue_topology"):
                    adopt_pdb_atom_names(mol)

    def _atom_names(self, data: dict) -> dict[tuple[str, int], dict[str, str]]:
        """The atoms of the modified residues of a document, keyed by chain and position."""
        from backend.runtime.pdb_atom_names import atom_name_map

        names = {}
        for entity in data.get("sequences") or []:
            body = next(iter(entity.values()), None)
            if not isinstance(body, dict):
                continue
            chain_ids = body.get("id")
            for chain_id in chain_ids if isinstance(chain_ids, list) else [chain_ids]:
                for modification in body.get("modifications") or []:
                    if modification["ccd"] in self.mols:
                        names[(str(chain_id), int(modification["position"]))] = atom_name_map(
                            self.mols[modification["ccd"]])
        return names

    def input_document(self, yaml_text: str) -> str:
        """The input with the atoms of custom residues named as the predictor reads them."""
        if self.nomenclature is ResidueNomenclature.INDEXED or not self.mols:
            return yaml_text
        data = yaml.safe_load(yaml_text) or {}
        names = self._atom_names(data)
        renamed = False
        for constraint in data.get("constraints") or []:
            bond = constraint.get("bond") if isinstance(constraint, dict) else None
            if not isinstance(bond, dict):
                continue
            for side in ("atom1", "atom2"):
                atom = bond.get(side)
                atoms = names.get((str(atom[0]), int(atom[1]))) if isinstance(atom, list) and len(atom) == 3 else None
                if atoms is not None:
                    if str(atom[2]) not in atoms:
                        raise ValueError(f"Custom residue at {atom[0]}:{atom[1]} has no atom {atom[2]}.")
                    atom[2] = atoms[str(atom[2])]
                    renamed = True
        return yaml.safe_dump(data, sort_keys=False, allow_unicode=True) if renamed else yaml_text

    def restore_output_names(self, results_dir: Path) -> None:
        """Rename the atoms of custom residues in predicted structures back to the platform's names."""
        if self.nomenclature is ResidueNomenclature.INDEXED or not self.mols:
            return
        renamed = {alias: names for alias, names in _platform_names(self.mols).items() if names}
        if not renamed:
            return
        import gemmi

        for path in sorted(results_dir.glob("**/*_model_*.cif")):
            document = gemmi.cif.read(str(path))
            table = document.sole_block().find("_atom_site.", ["label_atom_id", "label_comp_id"])
            changed = False
            for row in table:
                names = renamed.get(row.str(1))
                if names and row.str(0) in names:
                    row[0] = names[row.str(0)]
                    changed = True
            if changed:
                document.write_file(str(path))
