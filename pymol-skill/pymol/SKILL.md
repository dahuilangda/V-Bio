---
name: pymol
description: Operate a local PyMOL session through scripts/pymol_ctl.py - load PDB, mmCIF, SDF, V-Bio .vbio workspaces or result ZIPs, inspect chains and non-natural residues, measure contacts, pockets, interfaces and SASA, align structures, apply publication styling, render figures, and install or troubleshoot PyMOL (pymol-open-source through conda or mamba). Use when the user asks to visualize or analyze a structure, measure a protein-ligand or peptide interface, superpose models, or make a Nature, Science or Cell style structural figure. Not for submitting V-Bio jobs or downloading their results (use the vbio skill).
compatibility: Requires Python 3.9+ and connections to 127.0.0.1 on the machine that runs the assistant. PyMOL runs in its own conda environment, which the skill locates or installs.
license: Apache-2.0
metadata:
  version: "1.1.0"
---

# PyMOL Operation

Drive PyMOL through [scripts/pymol_ctl.py](scripts/pymol_ctl.py). It talks to a persistent PyMOL session that keeps state between commands, so each step builds on the last: load once, inspect, measure, restyle, re-render. Do not write `.pml` files and do not restart PyMOL per command.

Run the client from the user's working directory by its path relative to this skill directory, written `<skill>` below, on the machine that runs the assistant. The client needs only Python 3.9+. PyMOL runs in its own conda environment, which `doctor` locates and [installation](references/install.md) creates.

## Start with the current request

| Request | Action |
| --- | --- |
| PyMOL missing, broken, a version question, or a session that does not answer | `doctor`. Then [installation](references/install.md). |
| "Show", "visualize", "make a figure of" a structure | `start`, `load`, `inspect`, then pick a `style` and `render`. |
| "What interacts with", "pocket residues", "interface" | `pocket`, `contacts`, `interface`, `sasa`. Read [analysis](references/analysis.md). |
| "Compare", "superpose", "RMSD" | `align`. Alignment moves the mobile object. |
| A figure for a paper or slide | [publication style](references/publication-style.md), [palettes](references/palettes.md) and [recipes](references/recipes.md). |
| A PyMOL feature the commands do not cover | `cmd` for a PyMOL command, `py` for Python with `cmd` in scope. |

## Session lifecycle

```bash
python3 <skill>/scripts/pymol_ctl.py start
python3 <skill>/scripts/pymol_ctl.py load model.cif --name complex
python3 <skill>/scripts/pymol_ctl.py inspect complex
python3 <skill>/scripts/pymol_ctl.py stop
```

`start` launches a headless PyMOL that stays alive, or reuses the one that already runs. `status` reports it and answers while another command is still running. `stop` ends it and returns once the process has exited. A session left idle for 30 minutes exits on its own. State lives in `.pymol-session/` under the working directory; set `PYMOL_CTL_STATE_FILE` to place it elsewhere.

Every command prints JSON on stdout. Exit code `0` is success, `1` an error with its diagnostic on stderr, `2` invalid usage. `--help` lists every command and option. Paths given to `load`, `render` and `save` are relative to the working directory.

`connect --url http://127.0.0.1:9123` attaches to a PyMOL the user already started with `pymol -R`. That transport supports `cmd`, `load`, `align`, `camera`, `render` and `save`. Analysis and styling need `start`.

## The loop that produces good figures

1. `load`, then `inspect`. Read the chain list before writing any selection. Chain IDs, residue names and ligand names come from `inspect`, never from guesswork.
2. Apply a style once. `style` sets lighting, outlines, colors and representation and re-orients the view.
3. Look at the result before refining it. `render out.png --draft` takes a few seconds. Open the PNG, judge framing and occlusion, adjust with `camera turn y 30` or `camera zoom "lig or pocket" 3`, and render a draft again.
4. Render at print size when the draft is right: `render fig2a.png --layout single`. A final render takes longer than a draft; pass `--timeout` when it exceeds 300 s.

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
- A residue bonded to a polymer residue counts as part of its chain, in `inspect`, in `pocket` and `interface`, and in every `style`. PyMOL's own `polymer` selection leaves non-natural residues out.
- `style` removes waters and non-polar hydrogens. Count atoms before styling when the number matters.
- `cmd` runs PyMOL commands. It refuses `python`, which would switch the interpreter into Python mode for good; Python belongs in `py`. It refuses `quit`; `stop` ends the session.
- `contacts` lists N or O atoms on both sides by default. `pocket`, `contacts` and `interface` return JSON tables; report them as tables.
- `save session.pse` holds the whole session, and `load session.pse` restores it.
- A failed command exits with code 1 and prints the diagnostic. Read it before changing anything. An unexpected error also prints a traceback from the session; report it as a defect of the skill.

## V-Bio files

`load` accepts `.vbio` workspaces and `_results.zip` archives and extracts the top-ranked prediction. For a workspace, `--with-template` also loads the receptor template so `align` can compare prediction against template.

```bash
python3 <skill>/scripts/pymol_ctl.py load vbio-results/vbio-<task_id>.vbio --name pred --with-template
python3 <skill>/scripts/pymol_ctl.py inspect
python3 <skill>/scripts/pymol_ctl.py style align pred --target pred_template
```

Download the workspace with the vbio skill first.

## When vision is available

Open every rendered PNG. Framing problems, clipped surfaces and occluded ligands are invisible in JSON. When vision is not available, say that the figure was rendered but not reviewed.
