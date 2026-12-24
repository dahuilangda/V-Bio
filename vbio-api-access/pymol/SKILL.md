---
name: pymol
description: Operate PyMOL for the user in a window they can watch. Load PDB, mmCIF, SDF, V-Bio workspaces or PDB entries; select, show, color and label; measure contacts, pockets, interfaces, SASA and RMSD; apply figure series and render figures and turntables. Use when the user asks to show, analyze, compare or make a figure of a structure. Not for submitting V-Bio jobs (use the vbio skill).
license: Apache-2.0
metadata:
  version: "3.1.0"
---

# PyMOL Operation

Work in a visible PyMOL window on the user's desktop. In WorkBuddy, run `python3 <skill>/scripts/pymol_ctl.py <command>` from the project directory. Keep the same directory across turns or pass `--session <absolute-state-file>` before every command using the path returned by `start`.

1. Run `start` to open or reuse the window. Confirm `mode` is `window`. If a background job owns the state file, leave it running and use `--session .pymol-session/window.json start`. If the desktop is unavailable, report the blocker. Use `start --headless` only for an explicit background request.
2. On follow-ups, check `status` and inspect the current objects and selections as needed. The user may have rotated, zoomed, selected or edited the model. Apply only the requested change in this window. Avoid reloading or replacing an existing scene.
3. Leave the window open for the next edit. Use `stop` only when asked to close it. Export files only on request, even when the user asks for publication styling.

Every command prints JSON. Exit code `1` carries the diagnostic on stderr, `2` marks a usage error. `--help` on any command lists its options. Commands marked read-only change nothing. The client needs Python 3.9+; PyMOL runs in its own conda environment, which `doctor` locates.

## Start with the current request

| The user says | Do this | Read |
| --- | --- | --- |
| "Show this structure" | `load` once, then `inspect`. The overview appears automatically. | [Viewing](references/viewing.md) |
| "Keep this angle" | Use targeted edits or add `--keep-view` to `style` | [Figures](references/figures.md) |
| "Export this view" | `render` the current scene without restyling | [Figures](references/figures.md) |
| "What interacts with", "pocket", "interface", "buried", "RMSD" | `contacts`, `pocket`, `interface`, `sasa`, `align` | [Analysis](references/analysis.md) |
| "Show only", "color by", "label", "hide", "make it transparent" | `select`, `show`, `hide`, `color`, `spectrum`, `label`, `set` | [Viewing](references/viewing.md) |
| "Remove waters", "renumber", "rename a chain", "split", "prepare for docking" | `edit`, `object`, `save` | [Selections](references/selections.md) |
| "Fetch a PDB entry", "biological assembly", "density map", "electrostatics" | `load`, `symmetry`, `map`, `electrostatics` | [Analysis](references/analysis.md) |
| "Movie", "turntable", "same view for every panel" | `movie`, `scene`, `camera` | [Figures](references/figures.md) |
| "Save as", "export", "give me the session" | `save` | |
| PyMOL is missing, a session does not answer, a command fails | `doctor`, `status` | [Troubleshooting](references/troubleshooting.md) |
| "Show my V-Bio result", "open the task I ran" | Download it with the `vbio` skill when needed, then `load` the `.zip` or `.vbio` | [Figures](references/figures.md) |
| "Journal style", "for slides", "print-friendly", "color-blind safe" | `style --series`, `style --palette` | [Figures](references/figures.md), [Palettes](references/palettes.md) |

Ask only for missing inputs: which file or entry, which chains, what to highlight. Choose the series, motif, framing and render settings yourself.

## Figure defaults

The default `atlas` overview shows helices as ribbons below 600 polymer residues per object and cylinders from 600 up. Close-ups use ribbons and finer side chains. Use `style complex <object>` to return to the overview. Keep the same component colors and viewing direction across related panels. Preserve numerical color scales for confidence and electrostatics.

For close-ups use `style pocket` or `style interface` with `--labels --label-limit 4`. Expect small white boxes near the residues, such as W394. Check them at publication size. If a requested residue cannot fit, change the view or make a second panel.

Read [Figures](references/figures.md) for framing and export. Open [Palettes](references/palettes.md) only to change colors or match panels. Use [Workflows](references/workflows.md) for multi-step examples.

## Commands

| Group | Command and purpose |
| --- | --- |
| Session | `doctor` check the installation · `start` launch or reuse a session · `stop` end it · `status` report it (read-only) · `connect` attach to a PyMOL started with `pymol -R` · `history` list operations (read-only) |
| Data | `load` a structure, result ZIP, `.vbio`, map, saved session or PDB entry · `save` a `.pse`, structure, FASTA or 3D geometry file · `inspect` objects, chains, ligands, ions, states, B-factors (read-only) · `sequence` FASTA per chain (read-only) |
| Selections and objects | `select` name, report, list or delete a selection · `atoms` list atoms with B-factor and coordinates (read-only) · `object` list, create, extract, copy, rename, delete, split by chain · `states` split or join states |
| Editing | `edit` add or remove hydrogens, remove waters or atoms, rename a chain, renumber residues, recompute secondary structure |
| View | `show` and `hide` a representation · `color` one color, by chain, secondary structure or element · `spectrum` a gradient of B-factor, occupancy or chain position · `label` residues or atoms · `set`, `get`, `unset` a setting · `setting` describe settings (read-only) |
| Style | `style` studio, complex, pocket, interface, confidence, surface or align: a figure series and a motif in one step |
| Analysis | `measure` distance, angle, dihedral, center, extent or overlap · `contacts` N/O or heavy-atom pairs · `pocket` residues around a ligand · `interface` residues and buried area · `sasa` area, per-residue exposure, burial · `align` superpose and report RMSD |
| Maps and fields | `map` info, mesh, surface, level, color, delete · `electrostatics` vacuum potential surface of a copy · `symmetry` crystal mates |
| Figures | `camera` get, set, orient, zoom, center, turn, move, clip, face, reset · `scene` store, recall, rename, clear, list · `render` PNG in seven layouts, outline modes, several views · `movie` turntable frames |
| Escape hatch | `cmd` one or more PyMOL commands · `py` Python with `cmd`, `util` and `stored` in scope |

## Editing and export

Use object names from `status` and residue identifiers from `inspect`. Scope selections to the object, for example `pred and chain A`. For a color change use `color`. A full `style` rebuilds the representation. Pocket and interface styles also reframe the scene unless given `--keep-view`.

For a requested PNG, use `render fig2a.png --layout single` or the requested size. Check framing and label placement with `render out.png --draft` if needed. Preserve the user's chosen camera. Report measurements with units.

## Rules learned from running PyMOL

- A selection that matches nothing is an error, not an empty result. Read the diagnostic before changing anything.
- `align` and `style align` move the mobile object. `align --rmsd-only` measures without moving. Copy first when the original pose matters: `object copy backup mobile`.
- `align` suits sequences above 30 percent identity, `super` lower identity, `cealign` remote homologs.
- A residue bonded to a polymer residue counts as part of its chain in `inspect`, `pocket`, `interface` and every `style`. PyMOL's own `polymer` selection leaves non-natural residues out.
- Object names that are PyMOL selection keywords get an `_obj` suffix on load. Use the name `load` returns.
- `style` hides waters and non-polar hydrogens and keeps them. `edit remove-waters` deletes them.
- `style studio` changes only the look of what is shown. The other motifs rebuild the object and replace what an earlier `style` created for it.
- Residue labels from `style --labels` follow the view. They are laid out again when the scene is turned or zoomed in the window, and for the width and height of every render.
- `cmd` refuses `python`, `quit` and `reinitialize`, which would break the session. Use `py` and `stop`. Statements run in order and stop at the first error.
- `contacts` lists N or O atoms on both sides within the cutoff. It is a geometric contact, not proof of a hydrogen bond.
- Surface areas come from a temporary copy, so they are correct for ligands and for sides in different objects.
- `render` and `movie` restore the view, the settings and the state afterwards.
- When vision is available, open every rendered PNG. When it is not, say that the figure was rendered but not reviewed.

## References

| Open | When |
| --- | --- |
| [Selections](references/selections.md) | Writing a selection: objects, chains, residues, atoms, distances, common groups. |
| [Viewing](references/viewing.md) | Representations, colors, labels, settings, and what `cmd` accepts. |
| [Analysis](references/analysis.md) | Measuring contacts, pockets, interfaces, areas, RMSD, maps, electrostatics. |
| [Figures](references/figures.md) | Figure series, motifs, camera, scenes, layouts, render modes, movies. |
| [Palettes](references/palettes.md) | The ten palettes, their role colors, and how to choose one. |
| [Workflows](references/workflows.md) | A whole task from the user's words to the deliverable. |
| [Troubleshooting](references/troubleshooting.md) | Installation, errors, sandbox limits, what open-source PyMOL cannot do. |
