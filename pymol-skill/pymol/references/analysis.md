# Analysis

Each analysis command returns JSON and changes nothing unless asked to draw. `<skill>` is the skill directory; run the commands from the user's working directory.

## Inspect

`inspect [object]` reports atoms, chains with kind and residue count, non-natural residue names per chain, ligands, metals, crystallization additives, solvent atoms, and the B-factor range.

`kind` is `protein` above 35 residues, `peptide` at 35 or fewer, `nucleic` when nucleotides outnumber amino acids.

A residue counts as part of a chain when PyMOL marks it as polymer or when it is bonded to a polymer residue. Non-natural residues in a predicted peptide therefore stay in its chain. The same rule decides what `pocket`, `interface` and the `style` commands treat as a chain.

`bfactor_hint` states the range and that it is consistent with pLDDT or with crystallographic B-factors. The two cannot be told apart from the file. Predicted structures from V-Bio store pLDDT there.

## Contacts

```bash
python3 <skill>/scripts/pymol_ctl.py contacts "lig" "pocket" --cutoff 3.5
python3 <skill>/scripts/pymol_ctl.py contacts "chain A" "chain B" --cutoff 4.0 --all --show ab_contacts
python3 <skill>/scripts/pymol_ctl.py contacts "chain A" "chain B" --limit 0
```

By default a contact is a pair of N or O atoms, one in each selection, within the cutoff. `--all` lists every pair of heavy atoms. Each row names both atoms as `object/chain/resn resi/atom` with the distance in Å, nearest first. `count` is the number of pairs found and `contacts` holds the nearest `--limit` of them, 200 by default; `truncated` is true when rows were left out. `--show` draws the found pairs as dashes in the session.

Hydrogens are not needed and donor and acceptor roles are not assigned. Read an N or O atom of the ligand with a hydrogen as a donor contact.

With several objects loaded, name the object in each selection, for example `pred and chain A`.

## Pocket

```bash
python3 <skill>/scripts/pymol_ctl.py pocket "resn LIG" --object complex --cutoff 4.5 --select pocket
```

Lists chain residues with any atom within the cutoff of the ligand, sorted by closest atom. `--select` keeps the selection for later commands.

Choose the ligand selection from `inspect`. `resn LIG` matches a residue name; a chain such as a peptide binder is `chain B and not resn HOH`.

## Interface

```bash
python3 <skill>/scripts/pymol_ctl.py interface "chain A" "chain B"
```

Reports interface residues on each side and buried surface area, computed as (SASA₁ + SASA₂ − SASA₁₂) / 2 over the complex. Both selections must lie in one object; with several objects loaded, name it as in `pred and chain A`.

## Solvent-accessible area

```bash
python3 <skill>/scripts/pymol_ctl.py sasa "chain A"
python3 <skill>/scripts/pymol_ctl.py sasa "chain A" --molecular
```

Solvent-accessible area in Å². `--molecular` gives the molecular surface instead.

## Alignment

```bash
python3 <skill>/scripts/pymol_ctl.py align model_b model_a
python3 <skill>/scripts/pymol_ctl.py align model_b model_a --method super
python3 <skill>/scripts/pymol_ctl.py align model_b model_a --method cealign --selection "name CA"
```

The first object moves onto the second.

| Method | Use |
| --- | --- |
| `align` | Sequence-independent least-squares fit after sequence alignment. Default. |
| `super` | Fit after structural alignment of local motifs. Better for low sequence identity. |
| `cealign` | Combinatorial extension on standard amino-acid backbones. Fails on chains with few standard residues. |

Results give `rmsd_angstrom` after the fit, `rmsd_before_angstrom` measured on matching atoms before it, and the aligned atom and residue counts. `rmsd_before_angstrom` is omitted when the two selections have different atom counts.

Alignment rewrites the coordinates of the mobile object. Create a copy first when the original pose matters.

## Direct commands and Python

```bash
python3 <skill>/scripts/pymol_ctl.py cmd "show sticks, resn LIG"
python3 <skill>/scripts/pymol_ctl.py py "result = cmd.get_distance('lig and name N', 'pocket and resn ASP118 and name OD1')"
```

`cmd` takes a PyMOL command line and returns what PyMOL prints. Lines are run in order. `py` runs Python with `cmd`, `util` and `stored` in scope; assign to `result` to return a value.

`cmd` refuses `python`, which would leave the interpreter in Python mode for good, and `quit`, which would end the PyMOL process without cleanup. Use `py` and `stop`.
