---
name: pymol
description: Use when the user asks to view, edit, compare, measure or illustrate molecular structures in PyMOL. Supports PDB, mmCIF, SDF, V-Bio results, peptide complexes, local PLIP analysis, sessions and figure export. Not for submitting V-Bio jobs.
license: Apache-2.0
metadata:
  version: "3.2.0"
---

# PyMOL

## Start with the current request

Keep the user's PyMOL window, edits and camera. Make the smallest change that answers the request. A request for one view gets one view. Add labels, contact lines, surfaces, extra panels and files only when requested.

Run `python3 <skill>/scripts/pymol_ctl.py <command>` from the project directory. Use `status` on follow-ups. Use `start` to open or reuse the desktop window and verify `mode` is `window`. Keep the directory or pass `--session <absolute-state-file>` before the command. If a background session owns that file, use `--session .pymol-session/window.json start`. Use `--headless` only on request. Leave the window open.

For installation or a missing runtime, run `doctor` and read [setup](references/troubleshooting.md). Read only the reference needed for the next operation. Use command `--help` for exact parameters.

| Request | Action | Details |
| --- | --- | --- |
| Open a structure or V-Bio result | Reuse a loaded object. Otherwise `load` once, then `inspect`. Loading a structure provides an overview. Use the `vbio` skill if a result needs downloading. | [Viewing](references/viewing.md) |
| Select, edit, split, copy or save | Scope the operation to a named object. Check the selection before editing. | [Selections](references/selections.md) |
| Change representation, color or labels | Edit the selection directly. Use `color by-role` for a palette change on a complex, pocket or interface. | [Viewing](references/viewing.md) |
| Choose colors | Prefer muted roles on white. Keep component colors consistent across comparisons. | [Palettes](references/palettes.md) |
| Measure or identify interactions | Use `contacts` for distances and `plip` for interaction types. Draw only with an explicit `--show` request. | [Analysis](references/analysis.md) |
| Style a figure, adjust the view or export | Choose one motif. Use `style studio` for lighting alone. Export the current view directly with `render` when requested. | [Figures](references/figures.md) |
| Combine several requested edits | Pick the matching example and skip unrelated steps. | [Workflows](references/workflows.md) |
| Resolve a missing tool or failed command | Read the diagnostic, check `doctor` and `status`, then correct the failed step. | [Troubleshooting](references/troubleshooting.md) |

## Commands

| Scope | Commands |
| --- | --- |
| Session | `doctor`, `status`, `start`, `connect`, `history`, `stop` |
| Data | `load`, `save`, `inspect`, `sequence` |
| Selections and edits | `select`, `atoms`, `object`, `states`, `edit` |
| Display | `show`, `hide`, `color`, `spectrum`, `label`, `set`, `get`, `unset`, `setting` |
| Analysis | `measure`, `contacts`, `plip`, `pocket`, `interface`, `sasa`, `align` |
| Maps | `map`, `electrostatics`, `symmetry` |
| Figures | `style`, `camera`, `scene`, `render`, `movie` |
| Other operations | `cmd` for PyMOL commands, `py` for Python with `cmd`, `util` and `stored` |

## Rules learned from running PyMOL

- Read the returned object names, chains, linked residues, states and counts. Use only the relevant assembly copy. Confirm ambiguous partners when the file and request leave a real choice.
- Preserve supplied helices and sheets. Use `edit recompute-ss` only for an explicit reassignment. Check the backbone, ring closures and any linker before choosing a representation.
- A full `style` replaces the motif. Use `--keep-view` to keep the camera. Preserve quantitative colors such as pLDDT and electrostatics.
- Residue numbers are off by default. Keep requested residue labels in their own object. Use its returned name to hide or delete it.
- `align` and `style align` move the mobile structure. Use `align --rmsd-only` for a measurement without moving it. Copy first if the original pose must remain available.
- Verify the result in the live window or requested export. Report measured units and any inferred assignments. Check zero matches before interpreting a result.
- Commands return JSON. Exit codes 1 and 2 mean execution and usage errors respectively. A failed command sequence may have partially run. Inspect the session before retrying. Close it only on request.
