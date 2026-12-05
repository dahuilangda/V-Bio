# Recipes

Each recipe is a sequence of client commands for a running session. `<skill>` is the skill directory; run the commands from the user's working directory. Selections refer to object names and chains reported by `inspect`.

Run one PyMOL command directly:

```bash
python3 <skill>/scripts/pymol_ctl.py cmd "show sticks, resn LIG"
```

Run Python with `cmd`, `util` and `stored` in scope. Assign to `result` to return a value:

```bash
python3 <skill>/scripts/pymol_ctl.py py "result = cmd.get_distance('lig and name N', 'pocket and resn ASP118 and name OD1')"
```

## Separate donor and acceptor contacts

`contacts` lists both directions together. For a per-direction table, read the atom pairs and classify by element.

```bash
python3 <skill>/scripts/pymol_ctl.py contacts "lig" "pocket" --cutoff 3.5
```

A pair whose ligand atom is `N` or `O` with an attached hydrogen is a ligand donor contact. PyMOL does not add hydrogens; when the file has none, run `cmd "h_add lig and pocket"` once and repeat.

## Salt bridges

```bash
python3 <skill>/scripts/pymol_ctl.py cmd "select pos_res, pocket and ((resn ARG and name NH1+NH2+NE) or (resn LYS and name NZ))"
python3 <skill>/scripts/pymol_ctl.py cmd "select neg_res, pocket and ((resn ASP and name OD1+OD2) or (resn GLU and name OE1+OE2))"
python3 <skill>/scripts/pymol_ctl.py contacts "lig and elem N" "neg_res" --cutoff 4.0 --all
python3 <skill>/scripts/pymol_ctl.py contacts "lig and elem O" "pos_res" --cutoff 4.0 --all
```

## Metal coordination

```bash
python3 <skill>/scripts/pymol_ctl.py cmd "select metal, resn ZN+MG+MN+CA+FE"
python3 <skill>/scripts/pymol_ctl.py contacts "metal" "not metal and not solvent" --cutoff 2.6 --all --show coordination
```

## Pi stacking

Measure ring-centroid distances with pseudoatoms.

```bash
python3 <skill>/scripts/pymol_ctl.py py "cmd.pseudoatom('ring_lig', 'lig and name C1+C2+C3+C4+C5+C6'); cmd.pseudoatom('ring_phe', 'chain A and resi 142 and name CG+CD1+CD2+CE1+CE2+CZ'); result = cmd.get_distance('ring_lig', 'ring_phe')"
```

Atom names differ between ligands. Read them with `cmd "iterate lig, print(name)"` first.

## Electrostatic surface

PyMOL cannot compute electrostatic potentials. Run APBS outside, then color by the map.

```bash
pdb2pqr --ff=PARSE receptor.pdb receptor.pqr
apbs input.in
```

```bash
python3 <skill>/scripts/pymol_ctl.py cmd "load pot.dx, potential"
python3 <skill>/scripts/pymol_ctl.py cmd "ramp_new epot, potential, [-5, 0, 5], [0xC83E37, 0xFFFFFF, 0x2B5EA7]"
python3 <skill>/scripts/pymol_ctl.py cmd "show surface, receptor"
python3 <skill>/scripts/pymol_ctl.py cmd "set surface_color, epot, receptor"
```

Install `apbs` and `pdb2pqr` from conda-forge into the PyMOL environment.

## Density map around a ligand

```bash
python3 <skill>/scripts/pymol_ctl.py cmd "load map.ccp4, density"
python3 <skill>/scripts/pymol_ctl.py cmd "isomesh lig_mesh, density, 1.5, lig, carve=1.8"
python3 <skill>/scripts/pymol_ctl.py cmd "color 0x4DBBD5, lig_mesh"
```

## Overlay of several poses

```bash
python3 <skill>/scripts/pymol_ctl.py load pose_1.cif --name p1
python3 <skill>/scripts/pymol_ctl.py load pose_2.cif --name p2
python3 <skill>/scripts/pymol_ctl.py align p2 p1
python3 <skill>/scripts/pymol_ctl.py cmd "show sticks, p2 and organic"
python3 <skill>/scripts/pymol_ctl.py cmd "set stick_radius, 0.14, p2"
python3 <skill>/scripts/pymol_ctl.py cmd "set stick_transparency, 0.45, p2"
```

## Shared camera across panels

```bash
python3 <skill>/scripts/pymol_ctl.py camera get
```

Copy the 18 values into the next session before rendering:

```bash
python3 <skill>/scripts/pymol_ctl.py camera set 0.47,0.86,-0.15,...
```

Change the view with `camera turn x|y|z <degrees>` and `camera move x|y|z <angstrom>`.

## Save an editable session

```bash
python3 <skill>/scripts/pymol_ctl.py save session.pse
```

The `.pse` reopens in the PyMOL GUI with every object, selection and setting. `load session.pse` restores it in a headless session.
