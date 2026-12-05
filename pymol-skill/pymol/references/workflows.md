# Workflows

Each workflow starts a session, works, and ends with `stop`. Commands assume a session that is already running. Object names come from `load`, chain and residue names from `inspect`.

## Show me this structure

```bash
python3 <skill>/scripts/pymol_ctl.py load model.cif --name complex
python3 <skill>/scripts/pymol_ctl.py inspect
python3 <skill>/scripts/pymol_ctl.py style complex complex
python3 <skill>/scripts/pymol_ctl.py render overview.png --draft
python3 <skill>/scripts/pymol_ctl.py render overview.png --layout hd
```

Report the chains, ligands and ions from `inspect` with the image.

## The ligand in its pocket, with the residues around it

```bash
python3 <skill>/scripts/pymol_ctl.py pocket "complex and resn BEN" --object complex --select pocket
python3 <skill>/scripts/pymol_ctl.py contacts "complex and resn BEN" "pocket" --cutoff 3.5
python3 <skill>/scripts/pymol_ctl.py sasa "complex and resn BEN" --buried-by "complex and polymer"
python3 <skill>/scripts/pymol_ctl.py style pocket complex --ligand BEN --labels
python3 <skill>/scripts/pymol_ctl.py render pocket.png --draft
python3 <skill>/scripts/pymol_ctl.py render pocket.png --layout single
```

Report the pocket table, the polar contacts and the buried fraction, then the figure.

## Highlight a few residues or a mutation site

```bash
python3 <skill>/scripts/pymol_ctl.py select site "complex and chain A and resi 45+102+138"
python3 <skill>/scripts/pymol_ctl.py style complex complex
python3 <skill>/scripts/pymol_ctl.py hide cartoon site
python3 <skill>/scripts/pymol_ctl.py show sticks site
python3 <skill>/scripts/pymol_ctl.py color deepsalmon "site and elem C"
python3 <skill>/scripts/pymol_ctl.py label site
python3 <skill>/scripts/pymol_ctl.py camera zoom "site extend 6" 2
```

## Color by confidence, B-factor or chain position

```bash
python3 <skill>/scripts/pymol_ctl.py style plddt pred
python3 <skill>/scripts/pymol_ctl.py spectrum b "pred and polymer" --min 20 --max 60 --palette blue_white_red
python3 <skill>/scripts/pymol_ctl.py spectrum count "pred and chain A" --palette rainbow
python3 <skill>/scripts/pymol_ctl.py spectrum b "pred and polymer" --putty
```

## Is this ligand buried, is this interface real

```bash
python3 <skill>/scripts/pymol_ctl.py interface "pred and chain A" "pred and chain B" --cutoff 4.0 --per-residue
python3 <skill>/scripts/pymol_ctl.py sasa "pred and resn BEN" --buried-by "pred and polymer"
python3 <skill>/scripts/pymol_ctl.py measure distance "pred and resn BEN and name N1" "pred and resi 189 and name OD1" --name hb1
```

Report buried area, the top residues by buried area, the ligand's buried fraction and the measured distances.

## Compare a prediction with a template or the crystal

```bash
python3 <skill>/scripts/pymol_ctl.py load vbio-results/vbio-<task_id>.vbio --name pred --with-template
python3 <skill>/scripts/pymol_ctl.py align pred pred_template --rmsd-only
python3 <skill>/scripts/pymol_ctl.py align pred pred_template --method super --per-residue --b-factor --limit 10
python3 <skill>/scripts/pymol_ctl.py style align pred --target pred_template
python3 <skill>/scripts/pymol_ctl.py spectrum b "pred and polymer" --min 0 --max 5 --palette blue_white_red
```

To compare a redocked pose with the crystal ligand, align the receptors, then measure between the ligand atoms with `measure distance`.

## A figure from several panels with one camera

```bash
python3 <skill>/scripts/pymol_ctl.py camera orient ligand
python3 <skill>/scripts/pymol_ctl.py camera get
python3 <skill>/scripts/pymol_ctl.py scene store overview
python3 <skill>/scripts/pymol_ctl.py style pocket complex --labels
python3 <skill>/scripts/pymol_ctl.py scene store pocket
python3 <skill>/scripts/pymol_ctl.py scene recall overview
python3 <skill>/scripts/pymol_ctl.py render panel_a.png --layout single
python3 <skill>/scripts/pymol_ctl.py scene recall pocket
python3 <skill>/scripts/pymol_ctl.py render panel_b.png --layout single
```

`camera set` restores the 18 values of `camera get` in a later session.

## Clean a structure for docking or a simulation

```bash
python3 <skill>/scripts/pymol_ctl.py load receptor.pdb --name rec
python3 <skill>/scripts/pymol_ctl.py object extract ligand "rec and resn BEN"
python3 <skill>/scripts/pymol_ctl.py edit remove-waters rec
python3 <skill>/scripts/pymol_ctl.py edit remove "rec and not (chain A and polymer)"
python3 <skill>/scripts/pymol_ctl.py edit add-hydrogens rec
python3 <skill>/scripts/pymol_ctl.py save receptor_clean.pdb --selection rec
python3 <skill>/scripts/pymol_ctl.py save ligand.sdf --selection ligand
python3 <skill>/scripts/pymol_ctl.py measure extent ligand
```

`edit remove` deletes atoms for good. Read `inspect` first and name exactly what to remove.

## One object per chain, renumbered

```bash
python3 <skill>/scripts/pymol_ctl.py object split complex
python3 <skill>/scripts/pymol_ctl.py object rename complex_B peptide
python3 <skill>/scripts/pymol_ctl.py edit rename-chain "peptide and polymer" C
python3 <skill>/scripts/pymol_ctl.py edit renumber "peptide and polymer" 1
```

## A structure from the PDB with its assembly, density or crystal contacts

```bash
python3 <skill>/scripts/pymol_ctl.py load 3PTB --name trypsin
python3 <skill>/scripts/pymol_ctl.py load 3VJ8 --name assembly --assembly 1
python3 <skill>/scripts/pymol_ctl.py load 3PTB --type 2fofc --name density
python3 <skill>/scripts/pymol_ctl.py map mesh density "trypsin and resn BEN" --level 1.0 --carve 1.6
python3 <skill>/scripts/pymol_ctl.py symmetry trypsin --cutoff 5 --cell
python3 <skill>/scripts/pymol_ctl.py electrostatics trypsin
```

## A turntable

```bash
python3 <skill>/scripts/pymol_ctl.py style complex pred
python3 <skill>/scripts/pymol_ctl.py movie --frames 90 --out-dir frames --fps 30 --encode turntable.mp4
```

## Something the commands do not cover

```bash
python3 <skill>/scripts/pymol_ctl.py cmd "set cartoon_nucleic_acid_mode, 4"
python3 <skill>/scripts/pymol_ctl.py py "result = cmd.get_distance('ligand and name N1', 'pocket and resi 189 and name OD1')"
```

Look for the setting first with `setting --prefix`, then fall back to `cmd`.
