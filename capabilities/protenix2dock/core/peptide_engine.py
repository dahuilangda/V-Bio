from __future__ import annotations

import json
import logging
import os
from itertools import combinations
from pathlib import Path
from typing import Any

import numpy as np

from core.alignment import align_complex_init_coords, assemble_atom_table, complete_reference_atoms
from core.constraints import (
    add_declared_bonds,
    compute_free_chain_tfg_constraints,
    compute_steric_constraints,
    compute_planar_dihedrals,
    compute_stereo_peptide_bonds,
    compute_vdw_shell_constraints,
    resolve_entity_atom_rows,
    restrict_to_projected,
)
from core.geometry_tables import ideal_bond_length
from core.geometry_tables import CLASH_OVERLAP, vdw_radii
from core.peptide_geometry import RECEPTOR_CLEARANCE, mirrored_receptor, peptide_stereo, receptor_template, sidechain_axes
from core.input_prep import build_peptide_complex_input, resolve_msa
from core.scaffold import predict_scaffold
from core.structure import ProteinChainData, load_residue_codes, parse_protein_chains
from core.topology import free_atom_bonds

log = logging.getLogger("protenix2dock")

BondRef = tuple[str, int, str]
_ENGINE_CHANNELS = (
    "PROTENIX_INIT_COORDS_PATH", "PROTENIX_PIN_MASK_PATH", "PROTENIX_TFG_CONSTRAINTS_PATH",
    "PROTENIX_TFG_STEREO", "PROTENIX_SCORE_ONLY", "PROTENIX_DISABLE_TFG",
)


def center_complex_on_receptor(
    complex_path: Path, work_dir: Path,
    peptide_letters: list[str], linker_letters: list[str],
) -> Path:
    """Translate the whole complex so the RECEPTOR centroid sits at origin."""
    import gemmi
    st = gemmi.read_structure(str(complex_path))
    st.setup_entities()
    st.remove_hydrogens()
    rec_pts = []
    for ch in st[0]:
        if ch.name in peptide_letters or ch.name in linker_letters:
            continue
        for r in ch:
            if r.het_flag == "H":
                continue
            for a in r:
                rec_pts.append((a.pos.x, a.pos.y, a.pos.z))
    if not rec_pts:
        return complex_path
    c = np.asarray(rec_pts, dtype=np.float64).mean(axis=0)
    if float(np.linalg.norm(c)) < 1.0:
        return complex_path
    st_full = gemmi.read_structure(str(complex_path))
    st_full.setup_entities()
    for model in st_full:
        for ch in model:
            for r in ch:
                for a in r:
                    a.pos = gemmi.Position(a.pos.x - c[0], a.pos.y - c[1], a.pos.z - c[2])
    centered = work_dir / f"{complex_path.stem}_centered{complex_path.suffix}"
    work_dir.mkdir(parents=True, exist_ok=True)
    if complex_path.suffix.lower() in (".cif", ".mmcif"):
        st_full.make_mmcif_document().write_file(str(centered))
    else:
        st_full.write_pdb(str(centered))
    log.info("complex centred on receptor centroid (offset %.1f A applied; "
             "output ships in the centred frame)", float(np.linalg.norm(c)))
    return centered


def _letters(value: str | None) -> list[str]:
    return [part.strip() for part in (value or "").split(",") if part.strip()]


def _parse_ref(ref: str) -> BondRef:
    parts = ref.strip().split(":")
    if len(parts) != 3:
        raise SystemExit(f"malformed bond atom reference {ref!r} (expect chain:resnum:atom)")
    return parts[0], int(parts[1]), parts[2]


def parse_bond_pairs(bond_pairs: str | None, peptide_letters: list[str]) -> list[tuple[BondRef, BondRef]]:
    """Parsed `chain:resnum:atom` pairs; every pair must touch the peptide chain."""
    pairs: list[tuple[BondRef, BondRef]] = []
    for pair in [p.strip() for p in (bond_pairs or "").split(";") if p.strip()]:
        atoms = [part.strip() for part in pair.split(",")]
        if len(atoms) != 2:
            raise SystemExit(
                f"malformed bond pair {pair!r} (expect chain:resnum:atom,chain:resnum:atom)")
        refs = _parse_ref(atoms[0]), _parse_ref(atoms[1])
        if not any(ref[0] in peptide_letters for ref in refs):
            raise SystemExit(f"bond pair {pair!r} does not touch the peptide chain {peptide_letters}")
        pairs.append(refs)
    return pairs


def complex_bonds(
    staged_bond_pairs: list[tuple[BondRef, BondRef]], peptide_letters: list[str],
    linker_letters: list[str], peptide_entity_no: int, linker_entity_no: int,
) -> tuple[list[dict[str, Any]], int]:
    """Staged-complex bonds as input.json covalent_bonds, with the linker bond count."""
    bonds: list[dict[str, Any]] = []
    n_linker_bonds = 0
    for ref1, ref2 in staged_bond_pairs:
        linker_refs = [ref for ref in (ref1, ref2) if ref[0] in linker_letters]
        if linker_refs:
            if len(linker_refs) != 1 or not any(ref[0] in peptide_letters for ref in (ref1, ref2)):
                raise ValueError("Each linker bond must connect the linker to the peptide")
            pep_ref, link_ref = (ref1, ref2) if ref1[0] in peptide_letters else (ref2, ref1)
            bonds.append({
                "entity1": peptide_entity_no,
                "copy1": 1,
                "position1": pep_ref[1],
                "atom1": pep_ref[2],
                "entity2": linker_entity_no,
                "copy2": 1,
                "position2": link_ref[1],
                "atom2": link_ref[2],
            })
            n_linker_bonds += 1
        elif ref1[0] in peptide_letters and ref2[0] in peptide_letters:
            bonds.append({
                "entity1": peptide_entity_no,
                "copy1": 1,
                "position1": ref1[1],
                "atom1": ref1[2],
                "entity2": peptide_entity_no,
                "copy2": 1,
                "position2": ref2[1],
                "atom2": ref2[2],
            })
        else:
            raise SystemExit(
                f"bond pair {(ref1, ref2)!r} does not touch the peptide chain "
                f"{peptide_letters} or the linker {linker_letters or '<none>'}")
    return bonds, n_linker_bonds


def _headtail_flags(staged_bond_pairs: list[tuple[BondRef, BondRef]],
                    peptide_letters: list[str], pep_len: int) -> list[bool]:
    """A head-tail bond is a TRUE amide bond when the pair connects the peptide's own N-terminus to its C-terminus."""
    return [
        r1[0] in peptide_letters and r2[0] in peptide_letters
        and ({r1[1], r2[1]} == {1, pep_len} if pep_len else False)
        and {r1[2], r2[2]} == {"N", "C"}
        for r1, r2 in staged_bond_pairs
    ]


def _concatenate(
    base: dict[str, np.ndarray] | None, extra: dict[str, np.ndarray],
) -> dict[str, np.ndarray]:
    if base is None:
        return dict(extra)
    empty = {
        "pairwise_distance_index": np.zeros((2, 0), dtype=np.int64),
        **{key: np.zeros(0, dtype=np.float32) for key in extra if key != "pairwise_distance_index"},
    }
    base = {**empty, **base}
    return {
        **{key: value for key, value in base.items() if key not in extra},
        **{key: np.concatenate([base[key], value], axis=1 if key == "pairwise_distance_index" else 0)
           for key, value in extra.items()},
    }


def _interchain_bond_rows(
    info: dict[str, Any], covalent_bonds: list[dict[str, Any]],
) -> list[tuple[int, int]]:
    """Atom row pairs of the covalent bonds that cross entities."""
    rows: list[tuple[int, int]] = []
    for bond in covalent_bonds:
        if bond["entity1"] == bond["entity2"]:
            continue
        first = resolve_entity_atom_rows(
            info, bond["entity1"] - 1, bond["position1"], [bond["atom1"].strip("[]")])
        second = resolve_entity_atom_rows(
            info, bond["entity2"] - 1, bond["position2"], [bond["atom2"].strip("[]")])
        rows.extend((a, b) for a in first for b in second)
    return rows


def _declared_bonds(
    info: dict[str, Any],
    pairs: list[tuple[BondRef, BondRef]],
    chain_names: list[str],
) -> list[tuple[int, int, float]]:
    """(row, row, rest length) of the declared bonds, the head-tail closure excepted."""
    staged_to_auto = {name: chr(ord("A") + index) for index, name in enumerate(chain_names)}
    asym_to_letter: dict[int, str] = {}
    for value in np.asarray(info["asym"]):
        asym_to_letter.setdefault(int(value), chr(ord("A") + len(asym_to_letter)))
    names = np.asarray(info["atom_names"]).astype(str)
    lookup = {
        (asym_to_letter[int(asym)], int(res_id), str(name)): row
        for row, (asym, res_id, name) in enumerate(zip(info["asym"], info["res_id"], names))}
    elements = np.char.upper(np.asarray(info["elements"]).astype(str))
    bonds: list[tuple[int, int, float]] = []
    for (chain_a, res_a, atom_a), (chain_b, res_b, atom_b) in pairs:
        first = lookup.get((staged_to_auto.get(chain_a, chain_a), res_a, atom_a))
        second = lookup.get((staged_to_auto.get(chain_b, chain_b), res_b, atom_b))
        if first is None or second is None:
            raise SystemExit(
                f"bond pair {chain_a}:{res_a}:{atom_a},{chain_b}:{res_b}:{atom_b} "
                "names atoms outside the assembled table")
        bonds.append((first, second, ideal_bond_length(elements[first], elements[second])))
    return bonds


def _bismuth_separations(
    declared: list[tuple[int, int, float]], elements: np.ndarray,
) -> dict[str, np.ndarray] | None:
    """Lower bounds keeping the thiolate sulfurs of a bismuth anchor apart."""
    anchors = [(first, second) for first, second, _ in declared
               if "BI" in {elements[first], elements[second]}]
    sulfurs = sorted({row for pair in anchors for row in pair if elements[row] == "S"})
    if len(sulfurs) < 2:
        return None
    index = np.asarray(list(combinations(sulfurs, 2)), dtype=np.int64).T
    count = index.shape[1]
    return {
        "pairwise_distance_index": index,
        "pairwise_distance_upper_bound": np.full(count, 1e3, dtype=np.float32),
        "pairwise_distance_lower_bound": np.full(count, 3.0, dtype=np.float32),
        "pairwise_distance_is_bond": np.zeros(count, dtype=np.float32),
        "pairwise_distance_is_angle": np.zeros(count, dtype=np.float32),
    }


def write_engine_state(
    *,
    input_json: Path,
    complex_path: Path,
    entity_chain_names: list[str],
    peptide_entity: int,
    linker_entity: int | None,
    covalent_bonds: list[dict[str, Any]],
    staged_bond_pairs: list[tuple[BondRef, BondRef]],
    blind_peptide: bool,
    score_only: bool,
    complete_from_reference: bool,
    mode: str = "fixed",
    stereo_from_ccd: bool = False,
    work_dir: Path,
) -> dict[str, Any]:
    """Align the staged complex onto the assembled atoms and write every side channel."""
    receptor_entities = tuple(i for i in range(len(entity_chain_names)) if i not in (peptide_entity, linker_entity))
    flexible = mode == "fit"
    d_target = mode == "fixed" and mirrored_receptor(complex_path, {entity_chain_names[i] for i in receptor_entities})
    mirror_peptide = flexible and not stereo_from_ccd
    d_entities = (peptide_entity,) if mirror_peptide else receptor_entities if d_target else ()
    free_entities = {peptide_entity, *((linker_entity,) if linker_entity is not None else ())}
    coords, mask, info = align_complex_init_coords(
        input_json, complex_path, entity_chain_names, require_complete=score_only, d_entities=d_entities,
        linker_chain=entity_chain_names[linker_entity] if linker_entity is not None else None,
        blind_entities=tuple(sorted(free_entities)) if blind_peptide else ())
    peptide_rows = info["entity_rows"][peptide_entity]
    infer_disulfides = not blind_peptide and bool(mask[peptide_rows].any())
    if not score_only and (complete_from_reference or d_entities):
        ref = info["ref_pos"].copy()
        for entity in d_entities:
            ref[info["entity_rows"][entity]] *= -1
        for entity, rows in info["entity_rows"].items():
            completed = complete_reference_atoms(
                ref, info["res_id"], info["atom_names"], rows, coords, mask)
            if completed:
                log.info("entity %d: %d atom(s) placed from the CCD reference geometry",
                         entity, completed)
    elements = np.char.upper(np.asarray(info["elements"]).astype(str))
    free_rows = np.concatenate([info["entity_rows"][i] for i in sorted(free_entities)])
    headtail = _headtail_flags(
        staged_bond_pairs, [entity_chain_names[peptide_entity]],
        int(info["res_id"][peptide_rows].max()))
    pairwise = compute_free_chain_tfg_constraints(
        info, coords, mask, free_entities=free_entities, cyclic_chains=any(headtail),
        detect_disulfides=infer_disulfides)
    vdw = compute_vdw_shell_constraints(
        info, free_rows,
        interchain_bond_pairs=_interchain_bond_rows(info, covalent_bonds) or None)
    if vdw is not None:
        pairwise = _concatenate(pairwise, vdw)
        log.info("inter-chain VDW shell: %d lower-bound pairs",
                 len(vdw["pairwise_distance_lower_bound"]))
    stereo = compute_stereo_peptide_bonds(info, mask, free_entities=free_entities, cyclic=any(headtail))
    if stereo is not None:
        os.environ["PROTENIX_TFG_STEREO"] = "1"
        log.info("peptide-bond omega stereo constraints: %d trans quadruples (X-Pro left free)",
                 len(stereo["stereo_bond_orientation"]))
    staged = _declared_bonds(info, staged_bond_pairs, entity_chain_names)
    declared = [bond for bond, closure in zip(staged, headtail) if not closure]
    pairwise = add_declared_bonds(pairwise, info, declared)
    separations = _bismuth_separations(declared, elements)
    if separations is not None:
        pairwise = _concatenate(pairwise, separations)
        log.info("Bi SG-SG separation floors: %d pairs", len(separations["pairwise_distance_lower_bound"]))
    steric = compute_steric_constraints(pairwise, info, free_rows)
    if steric is not None:
        pairwise = _concatenate(pairwise, steric)
    planar = compute_planar_dihedrals(info, free_entities=free_entities)
    constraints = {**(pairwise or {}), **(stereo or {}), **(planar or {})}
    if blind_peptide:
        log.info("blind peptide: the projected channel keeps %d declared covalent pairs",
                 restrict_to_projected(constraints))

    if flexible:
        os.environ.pop("PROTENIX_PIN_MASK_PATH", None)
        os.environ.pop("PROTENIX_INIT_COORDS_PATH", None)
    if not (blind_peptide and flexible):
        init_mask = mask.copy()
        init_coords = coords
        if blind_peptide:
            init_coords = coords.copy()
            init_coords[free_rows] = 0.0
            init_mask[free_rows] = 0.0
            log.info("Blind docking starts %d free atoms from noise", len(free_rows))
        init_npz = work_dir / "init_coords.npz"
        np.savez(init_npz, coords=init_coords, mask=init_mask)
        os.environ["PROTENIX_INIT_COORDS_PATH"] = str(init_npz)

    ref_mask = np.zeros(len(coords), dtype=np.float32)
    for entity in receptor_entities:
        rows = info["entity_rows"][entity]
        ref_mask[rows] = mask[rows]
    n_unreferenced = int(
        sum((mask[info["entity_rows"][e]] == 0).sum() for e in receptor_entities))
    if n_unreferenced:
        log.warning("%d receptor atom(s) absent from the input run free", n_unreferenced)
    if not flexible and not score_only:
        linked = {row for first, second, _ in staged for row in (first, second)}
        for bond in covalent_bonds:
            for end in (1, 2):
                linked.update(resolve_entity_atom_rows(
                    info, bond[f"entity{end}"] - 1, bond[f"position{end}"], [bond[f"atom{end}"].strip("[]")]))
        constraints["sidechain_axes"] = sidechain_axes(info, ref_mask, linked)
        constraints["contact_radii"] = vdw_radii(elements) - CLASH_OVERLAP / 2
        pin_npz = work_dir / "pin_mask.npz"
        np.savez(pin_npz, pin=ref_mask)
        os.environ["PROTENIX_PIN_MASK_PATH"] = str(pin_npz)
    peptide_centers = None
    if not score_only:
        if n_unreferenced:
            raise ValueError("Receptor template requires complete receptor coordinates")
        if "pairwise_distance_index" not in constraints:
            raise ValueError("Receptor template requires peptide geometry constraints")
        constraints.update(receptor_template(info, coords, ref_mask, d_target=d_target))
        peptide_centers = peptide_stereo(info, peptide_rows, normalize_alpha=d_target or mirror_peptide)
        constraints["peptide_chiral_index"] = peptide_centers["center_index"]
        constraints["peptide_volume_sign"] = peptide_centers["volume_sign"] * (-1 if mirror_peptide else 1)
        local = (pairwise["pairwise_distance_is_bond"] + pairwise["pairwise_distance_is_angle"]) > 0
        constraints["local_index"] = pairwise["pairwise_distance_index"][:, local]
        constraints["local_lower"] = pairwise["pairwise_distance_lower_bound"][local]
        constraints["local_upper"] = pairwise["pairwise_distance_upper_bound"][local]
        if flexible:
            receptor = ref_mask.astype(bool)
            target = peptide_stereo(info, np.flatnonzero(receptor))
            target_graph = compute_free_chain_tfg_constraints(info, coords, mask, free_entities=set(receptor_entities))
            constraints["invert_reference"] = peptide_centers["invert_reference"]
            if stereo_from_ccd:
                constraints["reflected_rows"] = peptide_centers["d_rows"]
            constraints["flexible_receptor"] = receptor
            constraints["receptor_reference"] = coords[receptor]
            constraints["receptor_clearance"] = RECEPTOR_CLEARANCE
            constraints["receptor_local_index"] = target_graph["pairwise_distance_index"]
            constraints["receptor_chiral_index"] = target["center_index"]
            constraints["receptor_volume_sign"] = target["volume_sign"]
        else:
            invert = ref_mask.astype(bool) & d_target
            if d_target:
                invert[peptide_rows] = (~peptide_centers["invert_reference"][peptide_rows]
                                        & (info["comp_ids"][peptide_rows] != "GLY"))
            constraints["invert_reference"] = invert
            constraints["receptor_tokens"] = np.unique(info["atom_to_token_idx"][ref_mask > 0])

    if "pairwise_distance_index" in constraints:
        motion = ((mask > 0) & (ref_mask <= 0)).astype(np.float32)
        topology = free_atom_bonds(
            info, coords if infer_disulfides else None, mask, ref_mask,
            [(first, second) for first, second, _ in staged])
        save_engine_channel(work_dir, info, constraints, topology, motion)

    return {
        "coords": coords,
        "mask": mask,
        "info": info,
        "receptor_mask": ref_mask,
        "sidechain_axes": constraints.get("sidechain_axes"),
        "stereo": peptide_centers,
        "peptide_volume_sign": constraints.get("peptide_volume_sign"),
        "distance_bounds": pairwise,
        "stereo_bonds": stereo,
        "planar_groups": planar,
        "mode": mode,
        "peptide_entity": peptide_entity,
        "linker_entity": linker_entity,
        "entity_chain_names": entity_chain_names,
    }


def save_engine_channel(
    work_dir: Path,
    info: dict[str, Any],
    constraints: dict[str, np.ndarray],
    topology: dict[str, np.ndarray] | None,
    motion: np.ndarray,
) -> None:
    """Write the TFG channel of one job: distance rows, covalent graph and motion mask."""
    tfg_npz = work_dir / "tfg_constraints.npz"
    if "planar_dihedral_index" not in constraints:
        constraints = {**constraints, "planar_dihedral_index": np.empty((4, 0), dtype=np.int64)}
    np.savez(tfg_npz, **constraints, **(topology or {}), motion=motion,
             elements=np.char.upper(np.asarray(info["elements"]).astype(str)),
             atom_names=np.asarray(info["atom_names"]).astype(str),
             res_id=np.asarray(info["res_id"]).astype(np.int64),
             asym=np.asarray(info["asym"]).astype(np.int64))
    os.environ["PROTENIX_TFG_CONSTRAINTS_PATH"] = str(tfg_npz)
    log.info("TFG constraints: %d bonds + %d angles, %d covalent bonds around the free atoms, "
             "%d coplanar quadruples",
             int(constraints["pairwise_distance_is_bond"].sum()),
             int(constraints["pairwise_distance_is_angle"].sum()),
             len(topology["bond_rotatable"]) if topology else 0,
             constraints["planar_dihedral_index"].shape[1])


def _job_bond_refs(
    job: dict[str, Any], chain_names: list[str] | None = None,
) -> list[tuple[BondRef, BondRef]]:
    """``chain:residue:atom`` pairs of the covalent bonds of a stock job."""
    starts, ordinal = [], 0
    for sequence in job["sequences"]:
        starts.append(ordinal)
        ordinal += int(next(iter(sequence.values())).get("count") or 1)
    pairs = []
    for bond in job.get("covalent_bonds") or []:
        ends = []
        for side in (1, 2):
            entity = int(bond[f"entity{side}"]) - 1
            copy = int(bond[f"copy{side}"]) - 1
            if not 0 <= entity < len(starts) or copy < 0:
                raise ValueError("Invalid bond entity or copy")
            index = starts[entity] + copy
            limit = starts[entity + 1] if entity + 1 < len(starts) else ordinal
            if index >= limit or (chain_names is not None and index >= len(chain_names)):
                raise ValueError("Bond references an unknown chain")
            chain = chain_names[index] if chain_names is not None else chr(ord("A") + index)
            ends.append((chain, int(bond[f"position{side}"]), str(bond[f"atom{side}"]).strip("[]")))
        pairs.append((ends[0], ends[1]))
    return pairs


def write_chain_state(input_json: Path, work_dir: Path, chains: list[str]) -> bool:
    """Write the TFG channel of a stock job for the chains in ``chains``; False without rows."""
    job = json.loads(Path(input_json).read_text(encoding="utf-8"))[0]
    info = assemble_atom_table(job)
    mask = np.ones(len(info["asym"]), dtype=np.float32)
    free_entities = {ord(chain) - ord("A") for chain in chains}
    refs = _job_bond_refs(job)
    bonded = True
    while bonded:
        bonded = False
        for first, second in refs:
            pair = {ord(first[0]) - ord("A"), ord(second[0]) - ord("A")}
            if pair & free_entities and not pair <= free_entities:
                free_entities |= pair
                bonded = True
    lengths = {entity: len(set(info["res_id"][info["entity_rows"][entity]])) for entity in free_entities}
    closure = [
        first[0] == second[0] and first[0] in chains
        and {first[1], second[1]} == {1, lengths[ord(first[0]) - ord("A")]}
        and {first[2], second[2]} == {"N", "C"}
        for first, second in refs]
    declared = [bond for bond, closes in zip(_declared_bonds(info, refs, []), closure) if not closes]
    pairwise = compute_free_chain_tfg_constraints(
        info, info["ref_pos"], mask, free_entities=free_entities,
        cyclic_chains=any(closure), detect_disulfides=False)
    binder_rows = np.concatenate([info["entity_rows"][entity] for entity in sorted(free_entities)])
    vdw = compute_vdw_shell_constraints(
        info, binder_rows,
        interchain_bond_pairs=_interchain_bond_rows(info, job.get("covalent_bonds") or []) or None)
    if vdw is not None:
        pairwise = _concatenate(pairwise, vdw)
        log.info("inter-chain VDW shell: %d lower-bound pairs",
                 len(vdw["pairwise_distance_lower_bound"]))
    stereo = compute_stereo_peptide_bonds(info, mask, free_entities=free_entities, cyclic=any(closure))
    if stereo is not None:
        os.environ["PROTENIX_TFG_STEREO"] = "1"
    pairwise = add_declared_bonds(pairwise, info, declared)
    steric = compute_steric_constraints(pairwise, info, binder_rows)
    if steric is not None:
        pairwise = _concatenate(pairwise, steric)
    planar = compute_planar_dihedrals(info, free_entities=free_entities)
    constraints = {**(pairwise or {}), **(stereo or {}), **(planar or {})}
    if "pairwise_distance_index" not in constraints:
        return False
    log.info("chain constraints: the projected channel keeps %d declared covalent pairs",
             restrict_to_projected(constraints))
    motion = np.isin(np.arange(len(mask)), binder_rows).astype(np.float32)
    topology = free_atom_bonds(
        info, None, mask, 1.0 - motion, [(first, second) for first, second, _ in declared])
    save_engine_channel(work_dir, info, constraints, topology, motion)
    return True


def run_peptide_engine(args, work_dir: Path) -> tuple[Path, dict[str, Any]]:
    for key in _ENGINE_CHANNELS:
        os.environ.pop(key, None)
    peptide_letters = _letters(args.peptide_chain)
    linker_letters = _letters(args.linker_chain)
    if len(linker_letters) > 1 or set(linker_letters) & set(peptide_letters):
        raise ValueError("Use one distinct linker chain")
    complex_path = Path(args.input).expanduser().resolve()
    if not complex_path.is_file():
        raise SystemExit(f"--input complex file not found: {complex_path}")
    if not args.score_only:
        complex_path = center_complex_on_receptor(
            complex_path, work_dir, peptide_letters, linker_letters)

    if len(peptide_letters) != 1:
        raise SystemExit("peptide mode requires one --peptide_chain")
    peptide_id = peptide_letters[0]
    codes = load_residue_codes(getattr(args, "residue_codes", None)).get(peptide_id.upper(), {})
    chains = parse_protein_chains(complex_path, residue_codes={peptide_id.upper(): codes})
    peptide_chains = [c for c in chains if c.chain_name.upper() == peptide_id.upper()]
    if len(peptide_chains) > 1:
        raise SystemExit(f"Ambiguous peptide chain {peptide_id}")
    receptor_letters = [
        c for c in chains if c.chain_name.upper() != peptide_id.upper() and c.chain_name not in linker_letters
    ]
    receptor_names = [c.chain_name for c in receptor_letters]
    if not receptor_names:
        raise SystemExit("peptide mode requires at least one receptor protein chain")

    sequence = str(args.peptide_sequence or "").strip().upper()
    if not peptide_chains:
        if not args.blind_peptide or not sequence:
            raise SystemExit(f"Missing chain {peptide_id}. Receptor-only input requires --blind_peptide and --peptide_sequence.")
        peptide = ProteinChainData.from_sequence(peptide_id, sequence, codes)
    else:
        peptide = peptide_chains[0]
        if sequence and len(sequence) != len(peptide.sequence):
            raise SystemExit(
                f"--peptide_sequence length {len(sequence)} does not match "
                f"the parsed peptide chain ({len(peptide.sequence)})"
            )
        if sequence:
            for position, entry in codes.items():
                if not 1 <= int(position) <= len(sequence) or sequence[int(position) - 1] != entry["base"].upper():
                    raise ValueError(f"Residue code conflicts with sequence at {peptide_id}:{position}")
        peptide.sequence = sequence or peptide.sequence

    msa_cache = Path(args.msa_cache_dir) if args.msa_cache_dir else None
    msa_paths = {
        chain.chain_name: resolve_msa(
            chain.sequence, chain.chain_name, msa_cache,
            args.msa_server_url, work_dir / "msa", msa_mode=args.msa_mode,
        )
        for chain in receptor_letters
    }
    peptide_msa_timeout = int(os.environ.get("P2D_PEPTIDE_MSA_TIMEOUT_SECONDS", "1800"))
    msa_paths[peptide.chain_name] = resolve_msa(
        peptide.sequence, peptide.chain_name, msa_cache,
        args.msa_server_url, work_dir / "msa",
        timeout=max(60, peptide_msa_timeout),
        msa_mode=args.msa_mode,
    )

    peptide_entity = len(receptor_names)
    linker_entity = linker_letters[0] if linker_letters else None
    staged_bond_pairs = parse_bond_pairs(args.bond_pairs, peptide_letters)
    covalent_bonds, n_linker_bonds = complex_bonds(
        staged_bond_pairs, peptide_letters, linker_letters,
        peptide_entity + 1, peptide_entity + 2)
    if linker_entity is not None and not n_linker_bonds:
        raise SystemExit("linker chain given but --bond_pairs defines no linker bonds")

    entity_chain_names: list[str] = receptor_names + [peptide.chain_name]
    if linker_entity is not None:
        entity_chain_names.append(linker_entity)

    input_json = work_dir / "input.json"
    input_json.write_text(json.dumps([
        build_peptide_complex_input(
            receptor_chains=receptor_letters,
            peptide_chain=peptide,
            msa_paths=msa_paths,
            linker_ccd=str(args.linker_ccd).strip().upper() if linker_entity else None,
            covalent_bonds=covalent_bonds,
            sample_name="protenix2dock_peptide",
            seeds=[args.seed],
        )
    ], indent=2), encoding="utf-8")

    state = write_engine_state(
        input_json=input_json,
        complex_path=complex_path,
        entity_chain_names=entity_chain_names,
        peptide_entity=peptide_entity,
        linker_entity=peptide_entity + 1 if linker_entity is not None else None,
        covalent_bonds=covalent_bonds,
        staged_bond_pairs=staged_bond_pairs,
        blind_peptide=bool(getattr(args, "blind_peptide", False)),
        score_only=bool(getattr(args, "score_only", False)),
        mode=args.mode,
        complete_from_reference=not peptide_chains,
        work_dir=work_dir,
    )
    return input_json, state


def run_platform_engine(args, work_dir: Path) -> tuple[Path, dict[str, Any]]:
    for key in _ENGINE_CHANNELS:
        os.environ.pop(key, None)
    entity_chain_names = _letters(args.entity_chains)
    if len(entity_chain_names) != len(set(entity_chain_names)) or args.peptide_chain not in entity_chain_names:
        raise SystemExit("--entity_chains must list distinct chains including --peptide_chain")
    peptide_entity = entity_chain_names.index(args.peptide_chain)
    if len(entity_chain_names) == 1:
        raise SystemExit("peptide mode requires at least one receptor protein chain")
    job = json.loads(Path(args.input_json).expanduser().resolve().read_text(encoding="utf-8"))
    if len(job) != 1:
        raise SystemExit("--input_json must hold exactly one job")
    staged_complex = Path(args.input).expanduser().resolve() if args.input else None
    if staged_complex is not None and not staged_complex.is_file():
        raise SystemExit(f"--input complex file not found: {staged_complex}")
    linker = getattr(args, "linker_chain", None)
    if linker and (linker not in entity_chain_names or linker == args.peptide_chain):
        raise ValueError("Expected a distinct linker entity")
    linker_entity = entity_chain_names.index(linker) if linker else None
    staged_bond_pairs = parse_bond_pairs(args.bond_pairs, [args.peptide_chain])
    if not staged_bond_pairs:
        for pair in _job_bond_refs(job[0], entity_chain_names):
            if args.peptide_chain in (pair[0][0], pair[1][0]):
                staged_bond_pairs.append(pair)
    if linker and not any(linker in (a[0], b[0]) for a, b in staged_bond_pairs):
        raise ValueError("The linker requires a bond to the peptide")
    input_json = work_dir / "input.json"
    input_json.write_text(json.dumps(job, indent=2), encoding="utf-8")
    if staged_complex is None:
        staged_complex = predict_scaffold(
            input_json, entity_chain_names, work_dir, model_name=args.model_name,
            checkpoint_dir=Path(args.checkpoint_dir), seed=args.seed, low_vram=args.low_vram)
    complex_path = staged_complex if args.score_only else center_complex_on_receptor(
        staged_complex, work_dir, [args.peptide_chain], [linker] if linker else [])
    state = write_engine_state(
        input_json=input_json,
        complex_path=complex_path,
        entity_chain_names=entity_chain_names,
        peptide_entity=peptide_entity,
        linker_entity=linker_entity,
        covalent_bonds=job[0].get("covalent_bonds") or [],
        staged_bond_pairs=staged_bond_pairs,
        blind_peptide=bool(args.blind_peptide),
        score_only=bool(args.score_only),
        mode=args.mode,
        stereo_from_ccd=True,
        complete_from_reference=True,
        work_dir=work_dir,
    )
    return input_json, state


def peptide_pocket(job, chains, peptide, contacts):
    lengths = {
        name: len(entity.get("proteinChain", {}).get("sequence", ""))
        for name, entity in zip(chains, job["sequences"])
    }
    residues = []
    for contact in dict.fromkeys(contacts.split(",")):
        chain, _, position = contact.strip().partition(":")
        if chain == peptide or not position.isdigit() or not 1 <= int(position) <= lengths.get(chain, 0):
            raise ValueError(f"Invalid receptor position {contact}")
        residues.append({"entity": chains.index(chain) + 1, "copy": 1, "position": int(position)})
    return {
        "binder_chain": {"entity": chains.index(peptide) + 1, "copy": 1},
        "max_distance": 8.0,
        "contact_residues": residues,
    }


def run_engine(args, work_dir: Path) -> tuple[Path, dict[str, Any]]:
    engine = run_platform_engine if getattr(args, "input_json", None) else run_peptide_engine
    path, state = engine(args, work_dir)
    if getattr(args, "peptide_pocket", None):
        job = json.loads(path.read_text())[0]
        constraints = job.setdefault("constraint", {})
        if "pocket" in constraints:
            raise ValueError("Specify the peptide pocket only once")
        constraints["pocket"] = peptide_pocket(
            job, state["entity_chain_names"], args.peptide_chain, args.peptide_pocket)
        path.write_text(json.dumps([job], indent=2), encoding="utf-8")
        os.environ["PROTENIX_POCKET_GUIDANCE"] = "1"
    return path, state
