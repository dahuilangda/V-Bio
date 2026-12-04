---
name: pymol
description: Install PyMOL (pymol-open-source via conda or mamba) and operate it directly from the agent through a persistent local session - load PDB, mmCIF, SDF, V-Bio .vbio workspaces or result ZIPs, inspect chains and non-natural residues, measure contacts, pockets, interfaces and SASA, align structures, apply publication styling, render figures. Use whenever the user asks to install or troubleshoot PyMOL, visualize or analyze a structure, measure a protein-ligand or peptide interface, superpose models, or make a Nature, Science or Cell style structural figure.
---

# PyMOL Operation

Drive PyMOL through [pymol_ctl.py](scripts/pymol_ctl.py). It talks to a persistent PyMOL session that keeps state between commands, so each step builds on the last: load once, inspect, measure, restyle, re-render. Do not write `.pml` files and do not restart PyMOL per command.

The client needs only Python 3.9+ on the machine that runs the agent. PyMOL itself runs in its own conda environment and is located automatically.

## Start with the current request

| Request | Action |
| --- | --- |
| PyMOL missing, broken, or a version question | `pymol_ctl.py doctor`. Then follow [installation](references/install.md). |
| "Show", "visualize", "make a figure of" a structure | `start`, `load`, `inspect`, then pick a `style` and `render`. |
| "What interacts with", "pocket residues", "interface" | `pocket`, `contacts`, `interface`, `sasa`. Read [analysis](references/analysis.md). |
| "Compare", "superpose", "RMSD" | `align`. Alignment moves the mobile object. |
| A figure for a paper or slide | [publication style](references/publication-style.md) and [palettes](references/palettes.md). |
| A PyMOL feature the commands do not cover | `cmd` for any PyMOL command, `py` for Python with `cmd` in scope. |

## Session lifecycle

```bash
python3 pymol_ctl.py start
python3 pymol_ctl.py load model.cif --name complex
python3 pymol_ctl.py inspect complex
python3 pymol_ctl.py stop
```

`start` launches a headless PyMOL that stays alive; `status` reports it; `stop` ends it. A session left idle for 30 minutes exits on its own. State lives in `.pymol-session/` under the current directory; set `PYMOL_CTL_STATE_FILE` to place it elsewhere. Every command prints JSON.

`connect --url http://127.0.0.1:9123` attaches to a PyMOL the user already started with `pymol -R`. That transport supports `cmd`, `load`, `align`, `camera`, `render` and `save`. Analysis and styling need `start`.

## The loop that produces good figures

1. `load`, then `inspect`. Read the chain list before writing any selection. Chain IDs, residue names and ligand names come from `inspect`, never from guesswork.
2. Apply a style once. `style` sets lighting, outlines, colors and representation and re-orients the view.
3. Look at the result before refining it. `render out.png --draft` takes about one second. Open the PNG, judge framing and occlusion, adjust with `camera turn y 30` or `camera zoom "lig or pocket" 3`, and render a draft again.
4. Render at print size when the draft is right: `render fig2a.png --layout single`.

A draft is 960 px wide. Final sizes are 300 dpi: `single` 1051×840 (89 mm), `one-half` 1417×1063, `wide` 2161×1440 (183 mm), `square` 1800×1800, `tall` 1440×2000, `hd` 2400×1800.

## Styles

| Style | Produces |
| --- | --- |
| `complex` | Whole assembly, chains in palette colors, ligands as sticks, metals as spheres. |
| `pocket` | Transparent receptor, ligand and 4.5 Å side chains as sticks, polar contacts as dashes, optional cavity surface. |
| `plddt` | Confidence coloring in four bands. Refuses when the file carries no per-atom values. |
| `peptide` | Receptor surface, peptide cartoon and sticks, non-natural residues in an accent color, interface contacts. |
| `surface` | Solvent surface by chain, or by YRB hydrophobicity with `--color-by yrb`. |
| `silhouette` | Flat outlined rendering for schematics. |
| `align` | Two objects superposed, target in gray, mobile in color, with RMSD. |
| `studio` | Lighting and rendering settings only. |

Palettes: `nature`, `cell`, `science`, `okabe-ito` (color-vision safe), `monochrome`.

## Rules learned from running PyMOL

- `align` and `style align` move the mobile object onto the target. To keep an unaligned copy, run `cmd "create backup, mobile"` first. `rmsd_before_angstrom` is measured before the move.
- `cealign` matches standard amino-acid backbones. A chain that is mostly non-natural residues fails with "Your target selection is too short". Use `super` or `align` there.
- Object names that are PyMOL selection keywords (`model`, `chain`, `name`, `id`, `all`, `b`, `x`) get an `_obj` suffix on load. Use the object name `load` returns.
- `style` removes waters and non-polar hydrogens. Count atoms before styling when the number matters.
- `pocket`, `contacts` and `interface` return JSON tables. Report them as tables.
- A failed command exits with code 1 and prints PyMOL's diagnostic. Read it before changing anything.

## V-Bio files

`load` accepts `.vbio` workspaces and `_results.zip` archives and extracts the top-ranked prediction. For a workspace, `--with-template` also loads the receptor template so `align` can compare prediction against template.

```bash
python3 pymol_ctl.py load vbio-results/vbio-<task_id>.vbio --name pred --with-template
python3 pymol_ctl.py inspect
python3 pymol_ctl.py style align pred --target pred_template
```

## When vision is available

Open every rendered PNG. Framing problems, clipped surfaces and occluded ligands are invisible in JSON. When vision is not available, say that the figure was rendered but not reviewed.
