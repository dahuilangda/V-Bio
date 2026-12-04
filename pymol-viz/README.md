# PyMOL Structure Visualization Skill

[简体中文](README_zh.md)

Install open-source PyMOL locally and render publication-quality biomolecular figures (Nature / Science / Cell / NSMB aesthetics) directly from PDB, mmCIF, SDF, V-Bio `.vbio` workspaces, or result ZIP archives.

## Capabilities

- **Environment & installation**: Diagnoses local PyMOL installations and installs `pymol-open-source` via `mamba` / `conda` (`-c conda-forge -c schrodinger pymol-open-source`), including headless Linux (`QT_QPA_PLATFORM=offscreen`) and native Apple Silicon notes.
- **Structure inspection**: Automatically reads chains, polymer lengths, small-molecule ligands, metals, non-natural residues, B-factor/pLDDT scale (`0–1` vs. `0–100`), and `.vbio` workspace metadata before rendering.
- **Seven publication presets**: `complex`, `pocket`, `plddt`, `peptide`, `align`, `surface`, and `silhouette`.
- **Five curated journal palettes**: `nature`, `cell`, `science`, `okabe-ito` (colorblind-safe), and `monochrome`.
- **Reproducible outputs**: Every render writes `<out>.png` (ray-traced at 300/600 DPI, optional transparent background), `<out>.pml` (standalone script), and `<out>.pse` (interactive PyMOL session).

## Install the skill

Copy the [`pymol/`](pymol/) directory into your assistant's skill folder:

- **Codex**: `.agents/skills/pymol/` (project) or `~/.agents/skills/pymol/` (user)
- **Claude Code**: `.claude/skills/pymol/` (project) or `~/.claude/skills/pymol/` (user)
- **WorkBuddy**: workspace or user skills directory under `pymol/`

## Install PyMOL locally

```bash
mamba create -n pymol -c conda-forge -c schrodinger pymol-open-source -y
# or
conda create -n pymol -c conda-forge -c schrodinger pymol-open-source -y
```

Verify headless rendering:

```bash
conda run -n pymol pymol -cq -d "print('PyMOL OK')"
```

## Quick usage

```bash
python3 pymol/scripts/pymol_fig.py doctor
python3 pymol/scripts/pymol_fig.py inspect vbio-results/vbio-task.vbio
python3 pymol/scripts/pymol_fig.py render vbio-results/vbio-task.vbio \
  --preset pocket --palette nature --layout single --cavity --transparent \
  --out figures/fig1_pocket
```

## Validate

```bash
python3 -m unittest discover -s pymol-viz/tests
```
