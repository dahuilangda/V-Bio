# Analysis

Check the source object, chain IDs and state before measuring. Use the returned JSON for reported values.

## Inspect first

```bash
python3 <skill>/scripts/pymol_ctl.py load model.cif --name pred
python3 <skill>/scripts/pymol_ctl.py inspect pred
python3 <skill>/scripts/pymol_ctl.py sequence "pred and polymer"
```

`inspect` reports, per object: atoms, states, hydrogens, alternate locations, chains with kind and residue count, non-natural residues per chain, ligands, metals, crystallization additives, solvent atoms and the B-factor range. `bfactor_hint` says whether the range fits pLDDT or crystallographic B-factors; predicted structures from V-Bio store pLDDT there. Without an object it lists every loaded object with its type and atom count.

## Contacts

```bash
python3 <skill>/scripts/pymol_ctl.py contacts ligand pocket --cutoff 3.5
python3 <skill>/scripts/pymol_ctl.py contacts ligand pocket --cutoff 4.0 --all --show ab_contacts
python3 <skill>/scripts/pymol_ctl.py contacts ligand pocket --limit 0
```

A contact is a pair of N or O atoms, one in each selection, within the cutoff. `--all` lists every pair of heavy atoms. Rows name both atoms as `object/chain/resn resi/atom` with the distance in Å, nearest first. `count` is the number found and `contacts` holds the nearest `--limit` of them, 200 by default. `--show` draws the listed pairs as dashes.

N/O distances alone cannot establish a hydrogen bond. Proton positions, charge states and geometry matter.

For salt bridges and hydrogen bonds use PLIP. PyMOL polar-contact geometry is also available with `cmd "distance hb, ligand, pocket, mode=2"`.

## Interaction types

Use [PLIP](https://github.com/pharmai/plip/blob/master/DOCUMENTATION.md) for a local interaction profile. Choose one command. By default it returns data and leaves the view unchanged.

```bash
python3 <skill>/scripts/pymol_ctl.py plip "pred and chain A" "pred and chain B"
python3 <skill>/scripts/pymol_ctl.py plip pred_receptor pred_binder --mode peptide --types hydrogen_bond salt_bridge --show polar
python3 <skill>/scripts/pymol_ctl.py plip "pred and polymer" "pred and resn BEN" --mode small-molecule
```

- Use disjoint selections from one structure in the displayed state. Select one conformation per site. Include the complete peptide and its covalent linker, for example `pred and chain B+C`. Include relevant waters in the receptor for water bridges.
- Auto mode recognizes at least two protein Cα atoms in the ligand. Specify `--mode peptide` for atypical residues. The temporary PDB uses chain aliases and short codes. Results map back to the original IDs. Stop if PLIP misses a residue or a field cannot be represented.
- The default allows local hydrogen addition to the temporary copy. Use `--nohydro` for an already protonated model. Record PLIP version, protonation, state and selections for comparisons. Hydrogen orientation and missing atoms affect the assignments.
- `--types` filters categories. Distances are in Å and angles in degrees. `--show <name>` draws the returned interactions as a separate object when matches exist. Use `object delete <name>` to remove it. Recalculate after changing coordinates.
- These are geometric assignments. Avoid inferring affinity or strength from counts. If PLIP is unavailable, check `doctor`. Use `contacts` only for a distance question.

## Pocket

```bash
python3 <skill>/scripts/pymol_ctl.py pocket "<ligand selection>" --object <object> --cutoff 4.5 --select pocket
```

Lists chain residues with any atom within the cutoff of the ligand, sorted by closest atom. `--select` keeps the selection for later commands. Take the ligand name from `inspect`. A chain that binds as a peptide is a selection such as `pred and chain B`.

## Interface and buried area

```bash
python3 <skill>/scripts/pymol_ctl.py interface "pred and chain A" "pred and chain B" --cutoff 4.0
python3 <skill>/scripts/pymol_ctl.py interface "receptor" "ligand" --per-residue --limit 10
python3 <skill>/scripts/pymol_ctl.py sasa "ligand" --buried-by "receptor"
python3 <skill>/scripts/pymol_ctl.py sasa "pred and polymer" --per-residue
```

`interface` reports the residues of each side within the cutoff of the other side and the buried surface area: (SASA₁ + SASA₂ − SASA₁₂) / 2. `--per-residue` also ranks the residues of each side by the area they bury. The sides may lie in different objects. Buried areas below about 500 Å² on a side are typical of crystal contacts; specific interfaces bury more.

`sasa` gives the solvent-accessible area of a selection on its own. `--buried-by` adds the area left when the neighbouring atoms are present, the buried area and the buried fraction, which answers how deeply a ligand sits in its pocket. `--per-residue` reports the relative exposure of standard residues, most buried first. `--molecular` gives the molecular surface instead. Areas use a fine dot sampling.

## Alignment

```bash
python3 <skill>/scripts/pymol_ctl.py align model_b model_a
python3 <skill>/scripts/pymol_ctl.py align model_b model_a --rmsd-only
python3 <skill>/scripts/pymol_ctl.py align model_b model_a --per-residue --limit 15
python3 <skill>/scripts/pymol_ctl.py align pred template --method super --selection "chain A and name CA"
```

The first object moves onto the second. `--rmsd-only` measures without moving. `--per-residue` ranks residues by deviation after the fit; `--b-factor` also stores the deviation in the B-factor of the mobile object, so `spectrum b` colors it.

| Method | Use |
| --- | --- |
| `align` | Sequence alignment followed by a least-squares fit. Best above 30 percent sequence identity. Default. |
| `super` | Structural alignment of local motifs. Better at low sequence identity. |
| `cealign` | Combinatorial extension for remote homologs. Reports no per-residue deviations. Fails on chains with few standard residues. |

Results give `rmsd_angstrom` after the fit, `rmsd_before_angstrom` measured on matching atoms before it, and the aligned atom and residue counts. To measure a ligand pose after superposing the receptors, align the receptors, then `sasa` or `measure distance` on the ligand atoms.

## Measurements

```bash
python3 <skill>/scripts/pymol_ctl.py measure distance "ligand and name N1" "pocket and resi 189 and name OD1" --name hb1
python3 <skill>/scripts/pymol_ctl.py measure angle a1 a2 a3
python3 <skill>/scripts/pymol_ctl.py measure dihedral a1 a2 a3 a4
python3 <skill>/scripts/pymol_ctl.py measure extent ligand
python3 <skill>/scripts/pymol_ctl.py measure center ligand
python3 <skill>/scripts/pymol_ctl.py measure overlap ligand receptor
```

Distance, angle and dihedral need single atoms: add `and name CA` or `and name OD1` until a selection matches one atom. `--name` also draws the measurement in the session. `extent` gives the bounding box of a selection, which sizes a docking box with a margin. `center` gives the center of mass. `overlap` sums the overlap of van der Waals spheres between two selections, a quick clash check.

## Confidence and flexibility

`b` holds pLDDT in predicted structures. `style confidence` colors it in four bands. `spectrum b --min 0 --max 100` gives a continuous scale, and `spectrum b --putty` thickens flexible regions in a crystal structure. Select low-confidence residues with `b < 50`.

## Maps

```bash
python3 <skill>/scripts/pymol_ctl.py load map.mrc --name density
python3 <skill>/scripts/pymol_ctl.py map info density
python3 <skill>/scripts/pymol_ctl.py map mesh density "ligand" --level 1.0 --carve 1.6
python3 <skill>/scripts/pymol_ctl.py map surface density "ligand" --level 1.0
python3 <skill>/scripts/pymol_ctl.py map level density_mesh 1.5
python3 <skill>/scripts/pymol_ctl.py map color density "receptor" --min -3 --max 3
python3 <skill>/scripts/pymol_ctl.py map delete density_mesh
```

Maps load from `.ccp4`, `.mrc`, `.dx` and `.xplor` files, or from a PDB entry with `load <entry> --type 2fofc`. `info` reports the minimum, maximum, mean and sigma, so a level of 1.0 is one sigma. `mesh` and `surface` contour the map around a selection within `--buffer` ångström and keep `--carve` ångström around the atoms. `color` shows a surface colored by the map between `--min` and `--max`.

## Electrostatics

```bash
python3 <skill>/scripts/pymol_ctl.py electrostatics <object>
```

Creates a charged copy `receptor_esp` with hydrogens and a vacuum Coulomb potential map, and shows its surface from red at −3 to blue at +3 kT/e. This is a quick look, not Poisson-Boltzmann: residues PyMOL does not recognize are removed from the copy. Run APBS outside for publication.

## Symmetry

```bash
python3 <skill>/scripts/pymol_ctl.py load <entry> --assembly 1
python3 <skill>/scripts/pymol_ctl.py symmetry <object> --cutoff 5 --cell
```

`load --assembly N` builds a biological assembly from a mmCIF entry. `symmetry` creates the crystal mates of an object within the cutoff, named `<object>_sym…`, and `--cell` draws the unit cell.
