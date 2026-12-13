from __future__ import annotations

import contextlib
import io
import math
from typing import Any

from .common import CHAIN_SELECTION, atom_lookup, atom_rows, natural_residue_key, object_names, require_atoms

POLAR_ELEMENTS = frozenset({"N", "O"})
MAX_CONTACTS = 200
MEASUREMENTS = {"distance": 2, "angle": 3, "dihedral": 4, "center": 1, "extent": 1, "overlap": 2}
ALIGNMENT_OBJECT = "vbio_alignment"
AREA_OBJECT = "vbio_area"


def _coordinate_rmsd(cmd: Any, sel1: str, sel2: str) -> float | None:
    atoms1 = [atom.coord for atom in cmd.get_model(sel1).atom]
    atoms2 = [atom.coord for atom in cmd.get_model(sel2).atom]
    if not atoms1 or len(atoms1) != len(atoms2):
        return None
    total = sum((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2 for a, b in zip(atoms1, atoms2))
    return round(math.sqrt(total / len(atoms1)), 4)


def _call_with_output(cmd: Any, method: str, args: tuple, **kwargs: Any) -> Any:
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
        try:
            return getattr(cmd, method)(*args, **kwargs)
        except Exception as exc:
            diagnostic = buffer.getvalue().strip() or str(exc).strip()
            raise ValueError(f"{method} failed: {diagnostic}") from exc


def _residue_deviations(cmd: Any, mobile_sel: str, target_sel: str) -> list[dict[str, Any]]:
    mobile = atom_lookup(cmd, mobile_sel)
    target = atom_lookup(cmd, target_sel)
    mobile_objects = {key[0] for key in mobile}
    squared: dict[tuple[str, str, str], list[float]] = {}
    for pair in cmd.get_raw_alignment(ALIGNMENT_OBJECT):
        first, second = pair[0], pair[1]
        if first[0] not in mobile_objects:
            first, second = second, first
        a, b = mobile.get(first), target.get(second)
        if a and b:
            squared.setdefault((a["chain"], a["resi"], a["resn"]), []).append(math.dist(a["coord"], b["coord"]) ** 2)
    rows = [
        {"chain": chain, "resi": resi, "resn": resn, "rmsd_angstrom": round(math.sqrt(sum(values) / len(values)), 3), "atoms": len(values)}
        for (chain, resi, resn), values in squared.items()
    ]
    rows.sort(key=lambda row: -row["rmsd_angstrom"])
    return rows


def _write_deviations(cmd: Any, mobile: str, rows: list[dict[str, Any]]) -> None:
    for row in rows:
        cmd.alter(f"({mobile}) and chain {row['chain']} and resi {row['resi']} and resn {row['resn']}", f"b = {row['rmsd_angstrom']}")


def align_structures(cmd: Any, mobile: str, target: str, method: str = "align", selection: str = "polymer",
                     rmsd_only: bool = False, per_residue: bool = False, b_factor: bool = False, limit: int = 30) -> dict[str, Any]:
    if method not in ("align", "super", "cealign"):
        raise ValueError(f"Unsupported align method '{method}'. Use align, super, or cealign.")
    if per_residue and method == "cealign":
        raise ValueError("Per-residue deviations need align or super. cealign reports no atom pairs.")
    m_sel = f"({mobile}) and ({selection})" if selection else mobile
    t_sel = f"({target}) and ({selection})" if selection else target
    mobile_atoms = require_atoms(cmd, m_sel)
    require_atoms(cmd, t_sel)
    result: dict[str, Any] = {"method": method, "mobile": mobile, "target": target}
    if rmsd_only:
        return {
            **result, "moved": False, "rmsd_angstrom": round(float(cmd.rms_cur(m_sel, t_sel)), 4), "atoms": mobile_atoms,
        }

    rmsd_before = _coordinate_rmsd(cmd, m_sel, t_sel)
    if rmsd_before is not None:
        result["rmsd_before_angstrom"] = rmsd_before
    result["moved"] = True
    kwargs = {"object": ALIGNMENT_OBJECT} if per_residue else {}
    res = _call_with_output(
        cmd, method, {"cealign": (t_sel, m_sel), "super": (m_sel, t_sel), "align": (m_sel, t_sel)}[method], **kwargs,
    )
    if method == "cealign":
        result.update(rmsd_angstrom=round(float(res["RMSD"]), 4), aligned_residues=int(res["alignment_length"]))
        return result
    result.update(
        rmsd_angstrom=round(float(res[0]), 4),
        aligned_atoms=int(res[1]),
        cycles=int(res[2]),
        aligned_residues=int(res[6]),
    )
    if per_residue:
        rows = _residue_deviations(cmd, m_sel, t_sel)
        cmd.delete(ALIGNMENT_OBJECT)
        if b_factor:
            _write_deviations(cmd, mobile, rows)
        result.update(
            per_residue=rows[:limit], residues_aligned=len(rows), truncated=len(rows) > limit, b_factor_written=b_factor,
        )
    return result


def find_contacts(cmd: Any, sel1: str, sel2: str, cutoff: float = 3.5, polar_only: bool = True, show_name: str | None = None,
                  color: str = "0x36495E", limit: int = MAX_CONTACTS) -> dict[str, Any]:
    require_atoms(cmd, sel1)
    require_atoms(cmd, sel2)
    pairs = cmd.find_pairs(sel1, sel2, cutoff=float(cutoff))
    info1 = atom_lookup(cmd, sel1)
    info2 = atom_lookup(cmd, sel2)
    contacts: list[dict[str, Any]] = []
    seen: set[tuple[tuple[str, int], tuple[str, int]]] = set()
    for a_key, b_key in pairs:
        norm = (a_key, b_key) if a_key <= b_key else (b_key, a_key)
        if a_key == b_key or norm in seen:
            continue
        seen.add(norm)
        a = info1.get(a_key)
        b = info2.get(b_key)
        if not a or not b:
            continue
        if polar_only and (a["elem"] not in POLAR_ELEMENTS or b["elem"] not in POLAR_ELEMENTS):
            continue
        contacts.append({
            "atom1": f"{a['object']}/{a['chain']}/{a['resn']}{a['resi']}/{a['name']}",
            "atom2": f"{b['object']}/{b['chain']}/{b['resn']}{b['resi']}/{b['name']}",
            "distance_angstrom": round(math.dist(a["coord"], b["coord"]), 2),
        })
    contacts.sort(key=lambda item: item["distance_angstrom"])
    listed = contacts[:limit] if limit > 0 else contacts
    if show_name:
        if polar_only:
            cmd.distance(show_name, f"({sel1}) and elem N+O", f"({sel2}) and elem N+O", cutoff=float(cutoff))
        else:
            cmd.distance(show_name, sel1, sel2, cutoff=float(cutoff))
        cmd.color(color, show_name)
        cmd.set("dash_radius", 0.055, show_name)
        cmd.set("dash_gap", 0.32, show_name)
        cmd.set("dash_length", 0.22, show_name)
        cmd.set("dash_round_ends", 1, show_name)
        cmd.hide("labels", show_name)
    return {
        "cutoff": float(cutoff),
        "polar_only": polar_only,
        "count": len(contacts),
        "contacts": listed,
        "truncated": len(listed) < len(contacts),
        "object": show_name,
    }


def analyze_pocket(cmd: Any, ligand: str, object: str | None = None, cutoff: float = 4.5,
                   select_name: str | None = None) -> dict[str, Any]:
    require_atoms(cmd, ligand)
    scope = f"({object}) and ({CHAIN_SELECTION})" if object else CHAIN_SELECTION
    pocket_expr = f"byres (({scope}) within {float(cutoff):.3f} of ({ligand}))"
    if select_name:
        cmd.select(select_name, pocket_expr)
    lig_atoms = list(atom_lookup(cmd, ligand).values())
    pocket_atoms = list(atom_lookup(cmd, f"({pocket_expr}) and not hydro").values())
    by_res: dict[tuple[str, str, str, str], float] = {}
    for atom in pocket_atoms:
        min_d = min(math.dist(atom["coord"], la["coord"]) for la in lig_atoms)
        key = (atom["object"], atom["chain"], atom["resi"], atom["resn"])
        prev = by_res.get(key)
        if prev is None or min_d < prev:
            by_res[key] = min_d
    residues = [
        {"object": o, "chain": c, "resi": r, "resn": rn, "min_distance_angstrom": round(d, 2)}
        for (o, c, r, rn), d in sorted(by_res.items(), key=lambda kv: kv[1])
    ]
    return {
        "ligand": ligand,
        "cutoff": float(cutoff),
        "selection": select_name,
        "count": len(residues),
        "residues": residues,
    }


def _identity(row: dict[str, Any]) -> tuple:
    return row["chain"], row["resi"], row["name"], tuple(row["coord"])


def _current_state(cmd: Any) -> int:
    return max(1, int(cmd.get_setting_int("state")))


class Areas:
    def __init__(self, cmd: Any, expression: str, solvent: bool, state: int) -> None:
        self.cmd = cmd
        self.expression = expression
        self.solvent = solvent
        self.state = state
        self.density = None
        self.rows: list[dict[str, Any]] = []
        self.areas: dict[tuple, float] = {}

    def __enter__(self) -> Areas:
        if AREA_OBJECT in object_names(self.cmd):
            raise ValueError(f"The temporary object name '{AREA_OBJECT}' is in use. Rename or delete that object.")
        self.density = self.cmd.get("dot_density")
        self.cmd.set("dot_density", 3)
        self.cmd.set("dot_solvent", 1 if self.solvent else 0)
        try:
            self.cmd.create(AREA_OBJECT, self.expression, self.state, 1)
            self.cmd.flag("ignore", AREA_OBJECT, "clear")
            self.cmd.get_area(AREA_OBJECT, load_b=1, state=1)
            self.rows = atom_rows(self.cmd, AREA_OBJECT)
            self.areas = {_identity(row): row["b"] for row in self.rows}
        except BaseException:
            self._close()
            raise
        return self

    def __exit__(self, *_exc: Any) -> None:
        self._close()

    def _close(self) -> None:
        self.cmd.delete(AREA_OBJECT)
        self.cmd.set("dot_density", self.density)

    @property
    def total(self) -> float:
        return round(sum(self.areas.values()), 2)

    def total_for(self, keys: set[tuple]) -> float:
        return round(sum(area for key, area in self.areas.items() if key in keys), 2)

    def by_residue(self, keys: set[tuple] | None = None) -> dict[tuple[str, str, str], float]:
        residues: dict[tuple[str, str, str], float] = {}
        for row in self.rows:
            key = _identity(row)
            if keys is None or key in keys:
                residue = (row["chain"], row["resi"], row["resn"])
                residues[residue] = residues.get(residue, 0.0) + self.areas[key]
        return residues


def _hotspots(alone: dict[tuple[str, str, str], float], together: dict[tuple[str, str, str], float],
              interface: list[dict[str, str]], limit: int) -> list[dict[str, Any]]:
    rows = []
    for residue in interface:
        key = (residue["chain"], residue["resi"], residue["resn"])
        if key in alone and key in together:
            rows.append({**residue, "buried_angstrom2": round(alone[key] - together[key], 2)})
    rows.sort(key=lambda row: -row["buried_angstrom2"])
    return rows[:limit]


def _interface_residues(cmd: Any, expression: str) -> list[dict[str, str]]:
    keys = sorted({(row["object"], row["chain"], row["resi"], row["resn"]) for row in atom_rows(cmd, expression)}, key=natural_residue_key)
    return [{"object": obj, "chain": chain, "resi": resi, "resn": resn} for obj, chain, resi, resn in keys]


def analyze_interface(cmd: Any, sel1: str, sel2: str, cutoff: float = 4.5, per_residue: bool = False,
                      limit: int = 30) -> dict[str, Any]:
    require_atoms(cmd, sel1)
    require_atoms(cmd, sel2)
    state = _current_state(cmd)
    sides = [_interface_residues(cmd, f"byres (({sel}) within {float(cutoff):.3f} of ({other}))") for sel, other in ((sel1, sel2), (sel2, sel1))]
    keys, isolated, totals = [], [], []
    for side in (sel1, sel2):
        with Areas(cmd, side, True, state) as alone:
            keys.append(set(alone.areas))
            isolated.append(alone.by_residue())
            totals.append(alone.total)
    with Areas(cmd, f"({sel1}) or ({sel2})", True, state) as together:
        s12 = together.total
        hotspots = None
        if per_residue:
            hotspots = [_hotspots(isolated[index], together.by_residue(keys[index]), sides[index], limit) for index in (0, 1)]
    s1, s2 = totals
    result: dict[str, Any] = {
        "cutoff": float(cutoff),
        "side1_residues": sides[0],
        "side2_residues": sides[1],
        "buried_surface_area_angstrom2": round(max(0.0, (s1 + s2 - s12) / 2.0), 2),
        "sasa_side1": s1,
        "sasa_side2": s2,
        "sasa_complex": s12,
        "state": state,
        "dot_density": 3,
    }
    if per_residue:
        result.update(side1_hotspots=hotspots[0], side2_hotspots=hotspots[1])
    return result


def compute_sasa(cmd: Any, selection: str, solvent: bool = True, per_residue: bool = False, buried_by: str | None = None,
                 limit: int = MAX_CONTACTS) -> dict[str, Any]:
    require_atoms(cmd, selection)
    if buried_by is not None:
        require_atoms(cmd, buried_by)
        if not solvent:
            raise ValueError("Buried area is reported for the solvent-accessible area. Leave out --molecular.")
    state = _current_state(cmd)
    with Areas(cmd, selection, solvent, state) as alone:
        keys = set(alone.areas)
        result: dict[str, Any] = {
            "selection": selection,
            "mode": "solvent_accessible" if solvent else "molecular",
            "area_angstrom2": alone.total,
            "atoms": len(keys),
            "state": state,
            "dot_density": 3,
        }
    if buried_by is not None:
        with Areas(cmd, f"({selection}) or ({buried_by})", solvent, state) as together:
            in_context = together.total_for(keys)
        result.update(
            buried_by=buried_by,
            area_in_context_angstrom2=in_context,
            buried_angstrom2=round(result["area_angstrom2"] - in_context, 2),
            buried_fraction=round(1.0 - in_context / result["area_angstrom2"], 3) if result["area_angstrom2"] else None,
        )
    if per_residue:
        from pymol import util

        relative = util.get_sasa_relative(selection, _self=cmd)
        rows = [
            {"object": obj, "chain": chain, "resi": resi, "relative_sasa": round(value, 4)}
            for (obj, _segi, chain, resi), value in relative.items()
        ]
        rows.sort(key=lambda row: row["relative_sasa"])
        result.update(residues=rows[:limit], residue_count=len(rows), truncated=len(rows) > limit)
    return result


def measure(cmd: Any, kind: str, args: list[str], name: str | None = None) -> dict[str, Any]:
    if kind not in MEASUREMENTS:
        raise ValueError(f"Unknown measurement '{kind}'. Choose one of: {', '.join(MEASUREMENTS)}.")
    count = MEASUREMENTS[kind]
    if len(args) != count:
        raise ValueError(f"measure {kind} takes {count} selection(s) and got {len(args)}: {' '.join(args) or '(none)'}")
    for selection in args:
        require_atoms(cmd, selection)

    if kind in ("distance", "angle", "dihedral"):
        labels = []
        for selection in args:
            atoms = int(cmd.count_atoms(selection))
            if atoms != 1:
                raise ValueError(f"measure {kind} needs single atoms. '{selection}' matches {atoms} atoms. Add 'and name CA' or 'and name OD1'.")
            row = atom_rows(cmd, selection)[0]
            labels.append(f"{row['object']}/{row['chain']}/{row['resn']}{row['resi']}/{row['name']}")
        if name:
            getattr(cmd, kind)(name, *args)
        getter = {"distance": cmd.get_distance, "angle": cmd.get_angle, "dihedral": cmd.get_dihedral}[kind]
        value = round(float(getter(*args)), 3)
        return {"kind": kind, "atoms": labels, "value": value, "unit": "angstrom" if kind == "distance" else "degree", "object": name}

    if kind == "center":
        return {"kind": kind, "selection": args[0], "value": [round(float(c), 3) for c in cmd.centerofmass(args[0])], "unit": "angstrom"}
    if kind == "extent":
        low, high = cmd.get_extent(args[0])
        return {
            "kind": kind, "selection": args[0], "unit": "angstrom",
            "min": [round(float(c), 3) for c in low], "max": [round(float(c), 3) for c in high],
            "size": [round(float(b - a), 3) for a, b in zip(low, high)],
        }
    return {"kind": kind, "selections": args, "value": round(float(cmd.overlap(args[0], args[1])), 3), "unit": "angstrom"}
