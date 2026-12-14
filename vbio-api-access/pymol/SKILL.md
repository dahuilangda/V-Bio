---
name: pymol
description: Operate PyMOL for the user in a window they can watch. Load PDB, mmCIF, SDF, V-Bio workspaces or PDB entries; select, show, color and label; measure contacts, pockets, interfaces, SASA and RMSD; apply publication styles, and render figures and turntables. Use when the user asks to show, analyze, compare or make a figure of a structure. Not for submitting V-Bio jobs (use the vbio skill).
license: Apache-2.0
metadata:
  version: "2.0.0"
---

# PyMOL Operation

Drive PyMOL through [scripts/pymol_ctl.py](scripts/pymol_ctl.py), written `<ctl>` below. Run it from the user's working directory by its path relative to this skill directory: `python3 <skill>/scripts/pymol_ctl.py <command>`. One PyMOL window keeps state between commands, so each step builds on the last and the user watches every change. `start` opens it. On a machine with no desktop session, `start --headless` runs the same commands without a window. Do not write `.pml` files and do not restart PyMOL per command.

Every command prints JSON. Exit code `1` carries the diagnostic on stderr, `2` marks a usage error. `--help` on any command lists its options. Commands marked read-only change nothing. The client needs Python 3.9+; PyMOL runs in its own conda environment, which `doctor` locates.

## Start with the current request

| The user says | Do this | Read |
| --- | --- | --- |
| "Show", "visualize", "make a figure of" a structure | `start`, `load`, `inspect`, a `style`, `render` | [Figures](references/figures.md) |
| "What interacts with", "pocket", "interface", "buried", "RMSD" | `contacts`, `pocket`, `interface`, `sasa`, `align` | [Analysis](references/analysis.md) |
| "Show only", "color by", "label", "hide", "make it transparent" | `select`, `show`, `hide`, `color`, `spectrum`, `label`, `set` | [Viewing](references/viewing.md) |
| "Remove waters", "renumber", "rename a chain", "split", "prepare for docking" | `edit`, `object`, `save` | [Selections](references/selections.md) |
| "Fetch 3PTB", "biological assembly", "density map", "electrostatics" | `load`, `symmetry`, `map`, `electrostatics` | [Analysis](references/analysis.md) |
| "Movie", "turntable", "same view for every panel" | `movie`, `scene`, `camera` | [Figures](references/figures.md) |
| "Save as", "export", "give me the session" | `save` | |
| PyMOL is missing, a session does not answer, a command fails | `doctor`, `status` | [Troubleshooting](references/troubleshooting.md) |
| "Show my V-Bio result", "open the task I ran" | Download it with the `vbio` skill when needed, then `load` the `.zip` or `.vbio` | [Figures](references/figures.md) |

Ask only for missing inputs: which file or entry, which chains, what to highlight. Choose colors, sizes, framing and render settings yourself.

## Commands

| Group | Command and purpose |
| --- | --- |
| Session | `doctor` check the installation · `start` launch or reuse a session · `stop` end it · `status` report it (read-only) · `connect` attach to a PyMOL started with `pymol -R` · `history` list operations (read-only) |
| Data | `load` a structure, result ZIP, `.vbio`, map, saved session or PDB entry · `save` a `.pse`, structure, FASTA or 3D geometry file · `inspect` objects, chains, ligands, ions, states, B-factors (read-only) · `sequence` FASTA per chain (read-only) |
| Selections and objects | `select` name, report, list or delete a selection · `atoms` list atoms with B-factor and coordinates (read-only) · `object` list, create, extract, copy, rename, delete, split by chain · `states` split or join states |
| Editing | `edit` add or remove hydrogens, remove waters or atoms, rename a chain, renumber residues, recompute secondary structure |
| View | `show` and `hide` a representation · `color` one color, by chain, secondary structure or element · `spectrum` a gradient of B-factor, occupancy or chain position · `label` residues or atoms · `set`, `get`, `unset` a setting · `setting` describe settings (read-only) |
| Style | `style` studio, complex, pocket, plddt, peptide, surface, silhouette or align: lighting and representation in one step |
| Analysis | `measure` distance, angle, dihedral, center, extent or overlap · `contacts` N/O or heavy-atom pairs · `pocket` residues around a ligand · `interface` residues and buried area · `sasa` area, per-residue exposure, burial · `align` superpose and report RMSD |
| Maps and fields | `map` info, mesh, surface, level, color, delete · `electrostatics` vacuum potential surface of a copy · `symmetry` crystal mates |
| Figures | `camera` get, set, orient, zoom, center, turn, move, clip, reset · `scene` store, recall, rename, clear, list · `render` PNG in six layouts, outline modes, several views · `movie` turntable frames |
| Escape hatch | `cmd` one or more PyMOL commands · `py` Python with `cmd`, `util` and `stored` in scope |

## The loop that produces good results

1. `load`, then `inspect`. Take chain IDs, residue names and ligand names from `inspect`, never from guesswork. Name the object in every selection when several are loaded: `pred and chain A`.
2. Change the view with the commands above, then `render out.png --draft` and open the PNG. Judge framing and occlusion, adjust with `camera` or `select`, render a draft again.
3. Render at print size when the draft is right: `render fig2a.png --layout single`. The first render in a session is the slowest.
4. Report analysis results as tables and state what was measured.

A draft is 960 px wide. Final sizes are 300 dpi: `single` 1051×840 (89 mm), `one-half` 1417×1063, `wide` 2161×1440 (183 mm), `square` 1800×1800, `tall` 1440×2000, `hd` 2400×1800.

## Rules learned from running PyMOL

- A selection that matches nothing is an error, not an empty result. Read the diagnostic before changing anything.
- `align` and `style align` move the mobile object. `align --rmsd-only` measures without moving. Copy first when the original pose matters: `object copy backup mobile`.
- `align` suits sequences above 30 percent identity, `super` lower identity, `cealign` remote homologs.
- A residue bonded to a polymer residue counts as part of its chain in `inspect`, `pocket`, `interface` and every `style`. PyMOL's own `polymer` selection leaves non-natural residues out.
- Object names that are PyMOL selection keywords get an `_obj` suffix on load. Use the name `load` returns.
- `style` hides waters and non-polar hydrogens and keeps them. `edit remove-waters` deletes them.
- `cmd` refuses `python`, `quit` and `reinitialize`, which would break the session. Use `py` and `stop`. Statements run in order and stop at the first error.
- `contacts` lists N or O atoms on both sides within the cutoff. It is a geometric contact, not proof of a hydrogen bond.
- Surface areas come from a temporary copy, so they are correct for ligands and for sides in different objects.
- `render` and `movie` restore the view and settings afterwards.
- When vision is available, open every rendered PNG. When it is not, say that the figure was rendered but not reviewed.

## References

| Open | When |
| --- | --- |
| [Selections](references/selections.md) | Writing a selection: objects, chains, residues, atoms, distances, common groups. |
| [Viewing](references/viewing.md) | Representations, colors, labels, settings, and what `cmd` accepts. |
| [Analysis](references/analysis.md) | Measuring contacts, pockets, interfaces, areas, RMSD, maps, electrostatics. |
| [Figures](references/figures.md) | Styles, camera, scenes, layouts, render modes, movies. |
| [Palettes](references/palettes.md) | Choosing colors for chains, ligands and journals. |
| [Workflows](references/workflows.md) | A whole task from the user's words to the deliverable. |
| [Troubleshooting](references/troubleshooting.md) | Installation, errors, sandbox limits, what open-source PyMOL cannot do. |
