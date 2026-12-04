# Analysis

Each analysis command returns JSON and changes nothing unless asked to draw.

## Inspect

`inspect [object]` reports atoms, chains with kind and residue count, non-natural residue names per chain, ligands, metals, crystallization additives, solvent atoms, and the B-factor range.

`kind` is `protein` above 35 residues, `peptide` at 35 or fewer, `nucleic` when nucleotides outnumber amino acids.

A residue counts as part of a chain when PyMOL marks it as polymer or when it is bonded to a polymer residue. Non-natural residues in a predicted peptide therefore stay in their chain. The same rule decides what `pocket` and `interface` search.

`bfactor_hint` states the range and that it is consistent with pLDDT or with crystallographic B-factors. The two cannot be told apart from the file. Predicted structures from V-Bio store pLDDT there.

## Contacts

```bash
python3 pymol_ctl.py contacts "lig" "pocket" --cutoff 3.5
python3 pymol_ctl.py contacts "chain A" "chain B" --cutoff 4.0 --all --show ab_contacts
```

Polar contacts by default: donor-acceptor geometry within the cutoff. `--all` lists every heavy-atom pair. Each row names both atoms as `object/chain/resn resi/atom` with the distance in Å. `--show` draws them as dashes in the session.

Hydrogen positions are not required. PyMOL infers donors and acceptors from atom names and geometry.

## Pocket

```bash
python3 pymol_ctl.py pocket "resn LIG" --object complex --cutoff 4.5 --select pocket
```

Lists chain residues with any atom within the cutoff of the ligand, sorted by closest atom. `--select` keeps the selection for later commands.

Choose the ligand selection from `inspect`. `resn LIG` matches a residue name; a chain such as a peptide binder is `chain B and not resn HOH`.

## Interface

```bash
python3 pymol_ctl.py interface "chain A" "chain B"
```

Reports interface residues on each side and buried surface area, computed as (SASA₁ + SASA₂ − SASA₁₂) / 2 over the complex.

## Solvent-accessible area

```bash
python3 pymol_ctl.py sasa "chain A"
python3 pymol_ctl.py sasa "chain A" --molecular
```

Solvent-accessible area in Å². `--molecular` gives the molecular surface instead.

## Alignment

```bash
python3 pymol_ctl.py align model_b --target model_a
python3 pymol_ctl.py align model_b --target model_a --method super
python3 pymol_ctl.py align model_b --target model_a --method cealign --selection "name CA"
```

| Method | Use |
| --- | --- |
| `align` | Sequence-independent least-squares fit after sequence alignment. Default. |
| `super` | Fit after structural alignment of local motifs. Better for low sequence identity. |
| `cealign` | Combinatorial extension on standard amino-acid backbones. Fails on chains with few standard residues. |

Results give `rmsd_angstrom` after the fit, `rmsd_before_angstrom` measured on matching atoms before it, and the aligned atom and residue counts. `rmsd_before_angstrom` is omitted when the two selections have different atom counts.

Alignment rewrites the coordinates of the mobile object. Create a copy first when the original pose matters.
