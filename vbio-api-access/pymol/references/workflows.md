# Workflows

Each workflow starts a session, works, and ends with `stop`. Commands assume a session that is already running. Object names come from `load`, chain and residue names from `inspect`. Names in angle brackets are the ones your session reports.

## Show me this structure

```bash
python3 <skill>/scripts/pymol_ctl.py load <file> --name <object>
python3 <skill>/scripts/pymol_ctl.py inspect
python3 <skill>/scripts/pymol_ctl.py style complex <object>
python3 <skill>/scripts/pymol_ctl.py render overview.png --draft
python3 <skill>/scripts/pymol_ctl.py render overview.png --layout hd
```

A loaded structure is already shown in the default series, so `style complex` is needed only after another motif. Report the chains, ligands and ions from `inspect` with the image.

## The ligand in its pocket, with the residues around it

```bash
python3 <skill>/scripts/pymol_ctl.py style pocket <object> --labels
python3 <skill>/scripts/pymol_ctl.py pocket "<object>_lig" --object <object>
python3 <skill>/scripts/pymol_ctl.py contacts "<object>_lig" "<object>_pocket" --cutoff 3.5
python3 <skill>/scripts/pymol_ctl.py sasa "<object>_lig" --buried-by "<object> and polymer"
python3 <skill>/scripts/pymol_ctl.py render pocket.png --draft
python3 <skill>/scripts/pymol_ctl.py render pocket.png --layout single
```

`style pocket` finds the ligand itself and turns the camera into the pocket. Name the ligand with `--ligand` when `inspect` lists more than one. To show how deeply it is buried, `--cavity` cuts the receptor surface open in front of it. Report the pocket table, the polar contacts and the buried fraction, then the figure.

## A binder on its target

```bash
python3 <skill>/scripts/pymol_ctl.py style interface <object> --hotspot
python3 <skill>/scripts/pymol_ctl.py style interface <object> --receptor "<chains>" --binder "<chains>" --labels
python3 <skill>/scripts/pymol_ctl.py interface "<object>_receptor" "<object>_binder" --cutoff 4.0 --per-residue
python3 <skill>/scripts/pymol_ctl.py sasa "<object>_binder" --buried-by "<object>_receptor"
python3 <skill>/scripts/pymol_ctl.py render interface.png --draft
```

With two chains the shorter is the binder. For an antibody give both sides, heavy and light chains joined with `+`. Report the buried area and the top residues, then the figure.

## Highlight a few residues or a mutation site

```bash
python3 <skill>/scripts/pymol_ctl.py style complex <object>
python3 <skill>/scripts/pymol_ctl.py select site "<object> and chain <chain> and resi <numbers>"
python3 <skill>/scripts/pymol_ctl.py hide cartoon site
python3 <skill>/scripts/pymol_ctl.py show sticks site
python3 <skill>/scripts/pymol_ctl.py color <color> "site and elem C"
python3 <skill>/scripts/pymol_ctl.py label site
python3 <skill>/scripts/pymol_ctl.py camera zoom "site extend 6" 2
```

Take the color from a palette role when the figure has one, so the site and the motif agree.

## Color by confidence, B-factor or chain position

```bash
python3 <skill>/scripts/pymol_ctl.py style confidence <object>
python3 <skill>/scripts/pymol_ctl.py spectrum b "<object> and polymer" --min 20 --max 60 --palette blue_white_red
python3 <skill>/scripts/pymol_ctl.py spectrum count "<object> and chain <chain>" --palette rainbow
```

## Is this interface real

```bash
python3 <skill>/scripts/pymol_ctl.py interface "<object> and chain <receptor>" "<object> and chain <binder>" --cutoff 4.0 --per-residue
python3 <skill>/scripts/pymol_ctl.py measure distance "<atom selection>" "<atom selection>" --name contact_1
```

Report buried area, the top residues by buried area and the measured distances.

## Compare a prediction with a template or the crystal

```bash
python3 <skill>/scripts/pymol_ctl.py load <workspace>.vbio --name pred --with-template
python3 <skill>/scripts/pymol_ctl.py align pred pred_template --rmsd-only
python3 <skill>/scripts/pymol_ctl.py align pred pred_template --method super --per-residue --b-factor --limit 10
python3 <skill>/scripts/pymol_ctl.py style align pred --target pred_template
python3 <skill>/scripts/pymol_ctl.py spectrum b "pred and polymer" --min 0 --max 5 --palette blue_white_red
```

To compare a docked pose with a reference ligand, align the receptors, then measure between the ligand atoms with `measure distance`.

## A figure in the style of a journal, or for slides

```bash
python3 <skill>/scripts/pymol_ctl.py style pocket <object> --series journal --labels
python3 <skill>/scripts/pymol_ctl.py style interface <object> --series slides --hotspot
python3 <skill>/scripts/pymol_ctl.py style complex <object> --series mono --palette okabe-ito
python3 <skill>/scripts/pymol_ctl.py render panel.png --layout single
```

One series for all panels of a figure. The Figures reference describes each series and the Palettes reference each palette.

## A figure from several panels with one camera

```bash
python3 <skill>/scripts/pymol_ctl.py camera orient <selection>
python3 <skill>/scripts/pymol_ctl.py scene store overview
python3 <skill>/scripts/pymol_ctl.py style pocket <object> --labels
python3 <skill>/scripts/pymol_ctl.py scene store pocket
python3 <skill>/scripts/pymol_ctl.py scene recall overview
python3 <skill>/scripts/pymol_ctl.py render panel_a.png --layout single
python3 <skill>/scripts/pymol_ctl.py scene recall pocket
python3 <skill>/scripts/pymol_ctl.py render panel_b.png --layout single
```

## Clean a structure for docking or a simulation

```bash
python3 <skill>/scripts/pymol_ctl.py load <file> --name rec
python3 <skill>/scripts/pymol_ctl.py object extract ligand "<ligand selection>"
python3 <skill>/scripts/pymol_ctl.py edit remove-waters rec
python3 <skill>/scripts/pymol_ctl.py edit remove "<what to drop>"
python3 <skill>/scripts/pymol_ctl.py edit add-hydrogens rec
python3 <skill>/scripts/pymol_ctl.py save receptor_clean.pdb --selection rec
```

`edit remove` deletes atoms for good. Read `inspect` first and name exactly what to remove.

## One object per chain, renumbered

```bash
python3 <skill>/scripts/pymol_ctl.py object split <object>
python3 <skill>/scripts/pymol_ctl.py object rename <object>_<chain> <new name>
python3 <skill>/scripts/pymol_ctl.py edit renumber "<new name> and polymer" 1
```

## A structure from the PDB with its assembly, density or crystal contacts

```bash
python3 <skill>/scripts/pymol_ctl.py load <entry> --name <object>
python3 <skill>/scripts/pymol_ctl.py load <entry> --name assembly --assembly 1
python3 <skill>/scripts/pymol_ctl.py load <entry> --type 2fofc --name density
python3 <skill>/scripts/pymol_ctl.py map mesh density "<selection>" --level 1.0 --carve 1.6
python3 <skill>/scripts/pymol_ctl.py symmetry <object> --cutoff 5 --cell
```

## Something the commands do not cover

```bash
python3 <skill>/scripts/pymol_ctl.py cmd "set cartoon_nucleic_acid_mode, 4"
python3 <skill>/scripts/pymol_ctl.py py "result = cmd.get_distance('<atom selection>', '<atom selection>')"
```

Look for the setting first with `setting --prefix`, then go to `cmd`. Movies and turntables are described in the Figures reference.
