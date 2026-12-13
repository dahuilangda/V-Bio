from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

from .common import (
    CHAIN_SELECTION, CRYSTALLIZATION_ADDITIVES, FETCH_TYPES, MAP_EXTS, MOLECULE, NUCLEIC_RESN, PDB_ID, SOLVENT_RESN,
    STANDARD_AA, STRUCTURE_EXTS, new_object_name, object_names, require_atoms, resolve_state_file, sanitize_object_name,
    selection_names,
)

_NON_STRUCTURE_TOKENS = (
    "custom_residue", "custom_ccd", "components.cif", "ccd", "residue_def", "topology", "constraint",
    "template", "input", "params", "metadata", "manifest",
)


def is_structure_member(name: str) -> bool:
    base = Path(name).name.lower()
    return not any(token in base for token in _NON_STRUCTURE_TOKENS) and "__MACOSX" not in name


def score_member(name: str, preferred: str = "") -> tuple[int, int, str]:
    base = Path(name).name.lower()
    if preferred and base == preferred.lower():
        return (0, len(name), name)
    if any(tok in base for tok in ("sample_0.", "model_0.", "rank_1", "rank_001", "best")):
        return (1, len(name), name)
    if any(tok in base for tok in ("sample_", "model_", "prediction", "complex", "dock", "pose")):
        return (2, len(name), name)
    return (3, len(name), name)


def extract_archive(archive_path: Path, dest_dir: Path, member: str | None = None) -> tuple[Path, dict[str, Any], list[Path]]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    metadata: dict[str, Any] = {}
    templates: list[Path] = []
    with zipfile.ZipFile(archive_path) as outer:
        names = outer.namelist()
        if "workspace.json" in names:
            if "results.zip" not in names:
                raise ValueError(f"Workspace archive {archive_path.name} is missing results.zip.")
            manifest = json.loads(outer.read("workspace.json"))
            task = manifest.get("task") if isinstance(manifest.get("task"), dict) else {}
            metadata = {
                "workflow": manifest.get("workflow"),
                "backend": task.get("backend"),
                "structure_name": task.get("structure_name") or "",
                "name": task.get("name") or "",
            }
            for item in sorted(names):
                if item.startswith("evidence/template_") and Path(item).suffix.lower() in (".pdb", ".cif", ".mmcif"):
                    tpl = dest_dir / Path(item).name
                    tpl.write_bytes(outer.read(item))
                    templates.append(tpl)
            inner = dest_dir / "results.zip"
            inner.write_bytes(outer.read("results.zip"))
            source_zip = inner
        else:
            source_zip = archive_path

    preferred = str(metadata.get("structure_name") or "").strip()
    with zipfile.ZipFile(source_zip) as zf:
        candidates = [
            n for n in zf.namelist()
            if not n.endswith("/") and Path(n).suffix.lower() in STRUCTURE_EXTS and is_structure_member(n)
        ]
        if not candidates:
            raise ValueError(f"No structure files found in {archive_path.name}.")
        if member:
            matches = [n for n in candidates if n == member or Path(n).name == member]
            if not matches:
                raise ValueError(f"Member '{member}' not found in {archive_path.name}.")
            chosen = matches[0]
        else:
            chosen = sorted(candidates, key=lambda n: score_member(n, preferred))[0]
        extracted = dest_dir / Path(chosen).name
        extracted.write_bytes(zf.read(chosen))
    return extracted, metadata, templates


def fetch_structure(cmd: Any, code: str, name: str, type: str, split_states: bool, assembly: int | None,
                    directory: Path) -> dict[str, Any]:
    target = new_object_name(cmd, name)
    directory.mkdir(parents=True, exist_ok=True)
    if assembly is not None:
        cmd.set("assembly", assembly)
    try:
        loaded = cmd.fetch(code, target, type=type or "", state=0, multiplex=1 if split_states else -2, async_=0, path=str(directory))
    finally:
        if assembly is not None:
            cmd.unset("assembly")
    if not isinstance(loaded, str):
        raise ValueError(f"Could not fetch '{code}' from the RCSB. Check the identifier and the network connection.")
    files = sorted(path for path in directory.iterdir() if path.stem.lower() == code.lower())
    report: dict[str, Any] = {"object": loaded, "source": f"rcsb:{code.lower()}", "type": type or "pdb", "file": str(files[-1]) if files else None}
    if assembly is not None:
        report["assembly"] = assembly
    if split_states:
        report["objects"] = [obj for obj in object_names(cmd) if obj.startswith(loaded)]
    return _describe(cmd, report)


def _describe(cmd: Any, report: dict[str, Any]) -> dict[str, Any]:
    objects = report.get("objects") or [report["object"]]
    report["kind"] = cmd.get_type(objects[0]).split(":")[-1]
    if report["kind"] == "molecule":
        report["atom_count"] = sum(int(cmd.count_atoms(obj)) for obj in objects)
        report["states"] = int(cmd.count_states(objects[0]))
    return report


def load(cmd: Any, path: str | None = None, fetch: str | None = None, name: str | None = None, member: str | None = None,
        with_template: bool = False, type: str | None = None, assembly: int | None = None, state: int | None = None,
        split_states: bool = False, extract_root: Path | None = None) -> dict[str, Any]:
    if not path and not fetch:
        raise ValueError("Give a file path or a PDB entry ID to load.")
    if type is not None and type not in FETCH_TYPES:
        raise ValueError(f"Unknown type '{type}'. Choose one of: {', '.join(FETCH_TYPES)}.")
    files = extract_root or resolve_state_file().parent / "files"
    if fetch:
        if not PDB_ID.fullmatch(fetch.strip()):
            raise ValueError(f"'{fetch}' is not a PDB entry ID. Give four characters, for example 3PTB, or a file path.")
        if path:
            raise ValueError("Give either a file path or a PDB entry ID, not both.")
        return fetch_structure(cmd, fetch.strip(), name or fetch.strip(), type or "cif", split_states, assembly, files.parent / "fetched")

    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise ValueError(f"File not found: {source}")
    suffix = source.suffix.lower()
    if assembly is not None:
        cmd.set("assembly", assembly)
    try:
        return _load_file(cmd, source, name, member, with_template, state, split_states, files)
    finally:
        if assembly is not None:
            cmd.unset("assembly")


def _load_file(cmd: Any, source: Path, name: str | None, member: str | None, with_template: bool, state: int | None,
               split_states: bool, files: Path) -> dict[str, Any]:
    suffix = source.suffix.lower()
    if suffix == ".pse":
        cmd.load(str(source))
        return {"loaded": cmd.get_object_list("all"), "source": str(source), "kind": "session"}

    metadata: dict[str, Any] = {}
    templates: list[Path] = []
    struct_path = source
    if suffix in (".vbio", ".zip") or zipfile.is_zipfile(source):
        target_dir = files / sanitize_object_name(source.stem)
        struct_path, metadata, templates = extract_archive(source, target_dir, member=member)
    elif suffix in MAP_EXTS:
        obj_name = new_object_name(cmd, name or source.stem)
        cmd.load(str(source), obj_name)
        report: dict[str, Any] = {"object": obj_name, "source": str(source)}
        if cmd.get_type(obj_name) != "object:map":
            raise ValueError(f"'{source.name}' did not load as a map. Maps come as .ccp4, .mrc, .dx or .xplor files.")
        return _describe(cmd, report)

    obj_name = new_object_name(cmd, name or metadata.get("name") or struct_path.stem)
    cmd.load(str(struct_path), obj_name, multiplex=1 if split_states else -1)
    if state is not None and not split_states:
        total = int(cmd.count_states(obj_name))
        if not 1 <= state <= total:
            cmd.delete(obj_name)
            raise ValueError(f"'{struct_path.name}' has {total} state(s), so state {state} does not exist.")
        if state > 1:
            cmd.delete_states(obj_name, f"1-{state - 1}")
        if state < total:
            cmd.delete_states(obj_name, f"{state + 1}-{total}")
    loaded_templates: list[dict[str, str]] = []
    if with_template:
        for idx, tpl in enumerate(templates, start=1):
            tpl_name = f"{obj_name}_template" if idx == 1 else f"{obj_name}_template_{idx}"
            cmd.load(str(tpl), tpl_name)
            loaded_templates.append({"object": tpl_name, "path": str(tpl)})
    report = {
        "object": obj_name,
        "source": str(source),
        "structure_path": str(struct_path),
        "metadata": metadata,
        "templates": loaded_templates,
    }
    if split_states:
        report["objects"] = [obj for obj in object_names(cmd) if obj == obj_name or obj.startswith(f"{obj_name}_")]
    return _describe(cmd, report)


def save(cmd: Any, out: str, selection: str = "all", state: str | None = None) -> dict[str, Any]:
    dest = Path(out).expanduser().resolve()
    whole_session = dest.suffix.lower() == ".pse"
    if whole_session and (selection != "all" or state is not None):
        raise ValueError("A .pse file holds the whole session. --selection and --state apply to structure files.")
    if whole_session:
        if not cmd.get_object_list("all"):
            raise ValueError("The session holds no objects to save. Load a structure first.")
    else:
        require_atoms(cmd, selection)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if whole_session:
        cmd.save(str(dest))
    else:
        cmd.save(str(dest), selection, state=0 if state == "all" else int(state) if state is not None else -1)
    if not dest.is_file():
        raise RuntimeError(f"PyMOL did not save file: {dest}")
    return {"path": str(dest), "bytes": dest.stat().st_size}


def inspect_object(cmd: Any, obj: str) -> dict[str, Any]:
    model = cmd.get_model(obj)
    chain_res: dict[str, dict[tuple[str, str], str]] = {}
    ligands_map: dict[tuple[str, str, str], int] = {}
    metals: set[str] = set()
    additives: set[str] = set()
    solvent_atoms = 0
    bfactors: list[float] = []
    chain_indices: set[int] = set()
    metal_indices: set[int] = set()
    cmd.iterate(f"({obj}) and ({CHAIN_SELECTION})", "ids.add(index)", space={"ids": chain_indices})
    cmd.iterate(f"({obj}) and metals", "ids.add(index)", space={"ids": metal_indices})

    for atom in model.atom:
        bfactors.append(float(atom.b))
        resn = str(atom.resn or "").strip().upper()
        chain = str(atom.chain or "").strip() or "_"
        resi = f"{atom.resi}{getattr(atom, 'ins_code', '') or ''}"
        if resn in SOLVENT_RESN:
            solvent_atoms += 1
        elif atom.index in chain_indices:
            chain_res.setdefault(chain, {})[(resi, resn)] = resn
        elif atom.index in metal_indices:
            metals.add(resn)
        elif resn in CRYSTALLIZATION_ADDITIVES:
            additives.add(resn)
        else:
            ligands_map[(chain, resi, resn)] = ligands_map.get((chain, resi, resn), 0) + 1

    chains: list[dict[str, Any]] = []
    for chain_id in sorted(chain_res):
        residues = chain_res[chain_id]
        resn_values = list(residues.values())
        aa_count = sum(1 for rn in resn_values if rn in STANDARD_AA)
        na_count = sum(1 for rn in resn_values if rn in NUCLEIC_RESN)
        non_std = sorted({rn for rn in resn_values if rn not in STANDARD_AA and rn not in NUCLEIC_RESN})
        if na_count > aa_count:
            kind = "nucleic"
        elif len(residues) <= 35:
            kind = "peptide"
        else:
            kind = "protein"
        chains.append({
            "chain": chain_id,
            "kind": kind,
            "residue_count": len(residues),
            "non_natural": non_std,
        })

    ligands = [
        {"chain": chain, "resi": resi, "resn": resn, "atoms": count}
        for (chain, resi, resn), count in sorted(ligands_map.items())
    ]

    b_min = round(min(bfactors), 3) if bfactors else None
    b_max = round(max(bfactors), 3) if bfactors else None
    if b_min is None or b_max is None or (b_min == 0.0 and b_max == 0.0):
        bfactor_hint = "none"
    elif 0.0 <= b_min and b_max <= 1.05:
        bfactor_hint = "0-1 (consistent with normalized pLDDT or low B-factors)"
    elif 0.0 <= b_min and b_max <= 100.5:
        bfactor_hint = "0-100 (consistent with pLDDT or crystallographic B-factors)"
    else:
        bfactor_hint = "bfactor"

    return {
        "object": obj,
        "atom_count": len(model.atom),
        "states": int(cmd.count_states(obj)),
        "hydrogens": int(cmd.count_atoms(f"({obj}) and hydro")),
        "altlocs": int(cmd.count_atoms(f"({obj}) and not alt ''")),
        "chains": chains,
        "ligands": ligands,
        "metals": sorted(metals),
        "additives": sorted(additives),
        "solvent_atoms": solvent_atoms,
        "bfactor_range": [b_min, b_max],
        "bfactor_hint": bfactor_hint,
    }


def inspect_session(cmd: Any, object: str | None = None) -> dict[str, Any]:
    objects = object_names(cmd)
    if object is not None:
        if object not in objects:
            raise ValueError(f"Object '{object}' is not loaded. Loaded objects: {', '.join(objects) or '(none)'}.")
        if cmd.get_type(object) != MOLECULE:
            return {"object": object, "type": cmd.get_type(object).split(":")[-1]}
        return inspect_object(cmd, object)
    listing = []
    for name in objects:
        entry: dict[str, Any] = {"name": name, "type": cmd.get_type(name).split(":")[-1]}
        if entry["type"] == "molecule":
            entry["atoms"] = int(cmd.count_atoms(name))
            entry["states"] = int(cmd.count_states(name))
        listing.append(entry)
    return {
        "objects": listing,
        "molecules": {name: inspect_object(cmd, name) for name in objects if cmd.get_type(name) == MOLECULE},
        "selections": {name: int(cmd.count_atoms(name)) for name in selection_names(cmd)},
    }


def sequence(cmd: Any, selection: str = "all") -> dict[str, Any]:
    require_atoms(cmd, selection)
    records: list[dict[str, Any]] = []
    for line in cmd.get_fastastr(selection).splitlines():
        if line.startswith(">"):
            name = line[1:]
            object, _, chain = name.rpartition("_")
            records.append({"object": object, "chain": chain, "sequence": ""})
        elif records:
            records[-1]["sequence"] += line.strip()
    for record in records:
        record["length"] = len(record["sequence"])
    return {"selection": selection, "chains": records}
