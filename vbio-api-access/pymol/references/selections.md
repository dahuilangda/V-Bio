# Selections

Selections use PyMOL syntax. Every command that takes a selection also takes a named selection made with `select`. When several objects are loaded, name the object in the selection: `pred and chain A`. A bare chain or residue name matches every object that has it.

## Name the parts

```bash
python3 <skill>/scripts/pymol_ctl.py select ligand "<ligand selection>"
python3 <skill>/scripts/pymol_ctl.py select pocket "byres (<object> and polymer within 4.5 of ligand)"
python3 <skill>/scripts/pymol_ctl.py select
python3 <skill>/scripts/pymol_ctl.py select pocket --delete
```

A new selection reports its atoms, residues, chains and a sample. `select` alone lists them. Named selections keep their atoms, so later changes to the object do not move the selection.

## Vocabulary

| To select | Write | Notes |
| --- | --- | --- |
| One object | `pred` or `object pred` | Names come from `load` and `object list`. |
| A chain | `chain A` | Case-sensitive. Read chain IDs with `inspect`. |
| A residue | `resi 189`, `resi 189-195`, `resi 189+195+216` | |
| Residue types | `resn LYS`, `resn ASP+GLU` | Case-insensitive. |
| An atom | `name CA`, `name OD1`, `name CA+N+C+O` | Atom names come from `atoms`. |
| An element | `elem N`, `elem C`, `not hydro` | |
| By property | `b > 90`, `q < 1`, `alt A` | `b` carries pLDDT in predicted structures. |
| By secondary structure | `ss H`, `ss S`, `ss L` | Helix, sheet, loop. |
| Within a distance | `A within 4.5 of B` | A atoms within 4.5 Å of any B atom. Includes B itself when it is in A. |
| Bonded neighbours | `neighbor A`, `A extend 2` | `extend` counts bonds. |
| Whole residues | `byres (...)` | Whole chains: `bychain (...)`. Whole objects: `byobject (...)`. |
| Combining | `A and B`, `A or B`, `A and not B` | Parenthesize distance selectors: `byres ((chain A or chain B) within 5 of ligand) and not ligand`. |

## Groups PyMOL knows

| Group | Keyword | Contains |
| --- | --- | --- |
| Polymer | `polymer`, `polymer.protein`, `polymer.nucleic` | Standard residues with a complete backbone. Non-natural residues fall outside it. |
| Ligands | `organic` | Carbon-containing residues that are neither polymer nor solvent. Includes non-natural residues. |
| Ions | `metals`, `inorganic` | By element. |
| Water | `solvent` | Common water names and a lone oxygen. |
| Non-polymer | `hetatm` | Atoms flagged HETATM in the file. |
| Backbone and side chain | `backbone`, `sidechain` | Polymer atoms only. |
| Visible atoms | `visible`, `rep sticks` | Atoms that currently have a representation shown. |

`inspect` reports chains with the rule this skill uses everywhere: a residue bonded to a polymer residue belongs to its chain, so a non-natural residue in a predicted peptide stays in its chain. To write that rule in a selection, use the chain ID: `pred and chain A`.

## Ready-made selections

| For | Write |
| --- | --- |
| Ligand | `pred and resn LIG`, or `pred and organic and not polymer` |
| Pocket residues | `byres (pred and polymer within 4.5 of ligand)` |
| Interface between chains | `byres (pred and chain A within 4.0 of (pred and chain B))` |
| Catalytic or binding site | `pred and chain A and resi 57+102+195` |
| Backbone | `pred and backbone` |
| Low-confidence residues | `pred and b < 50` |
| Charged groups | `resn ARG and name NH1+NH2+NE`, `resn ASP+GLU and name OD1+OD2+OE1+OE2` |
| Waters near a ligand | `solvent within 3.5 of ligand` |
| A state | `pred and state 2` |

## Atoms and measurements from a selection

```bash
python3 <skill>/scripts/pymol_ctl.py atoms "pocket and name CA" --limit 5
python3 <skill>/scripts/pymol_ctl.py measure extent ligand
python3 <skill>/scripts/pymol_ctl.py measure center ligand
```

`atoms` lists object, chain, residue, atom name, element, B-factor, occupancy and coordinates, 200 rows at a time. `--offset` pages through longer lists.
