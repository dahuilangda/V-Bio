---
name: pymol
description: Install PyMOL (pymol-open-source via conda/mamba from conda-forge and schrodinger) and render publication-grade biomolecular figures from PDB, mmCIF, SDF, V-Bio .vbio workspaces, or result ZIPs. Use whenever the user asks to install or troubleshoot PyMOL, visualize proteins, peptides, cyclic peptides, non-natural residues, ligands, binding pockets, hydrogen bonds, pLDDT confidence, structural alignments/RMSD, molecular surfaces, electrostatic maps, or produce Nature/Science/Cell-style structural figures and .pse/.pml sessions.
---

# PyMOL Structure Visualization

Run [the bundled figure builder](scripts/pymol_fig.py) on the user's machine from the current workspace. Every render produces three reproducible artifacts side by side: a ray-traced PNG, a standalone `.pml` script, and an editable `.pse` session.

## Start with the current request

| Request | Start here |
| --- | --- |
| PyMOL is missing, broken, or needs headless setup | Run `doctor`. Follow [installation setup](references/install.md) (`conda` / `mamba` with `-c conda-forge -c schrodinger pymol-open-source`). |
| Inspect chains, ligands, modified residues, or pLDDT scale | Run `inspect <file.cif\|.pdb\|.zip\|.vbio>` before choosing a view. |
| Render a figure for a paper, slide, or review | Choose a preset and palette below; read [publication style](references/publication-style.md) and [palettes](references/palettes.md). |
| Custom interactions, APBS electrostatics, cryo-EM density, or movies | Read [advanced recipes](references/recipes.md) and extend the generated `.pml` script. |

## Recommended workflow

1. **Check the environment once** with `python3 <skill>/scripts/pymol_fig.py doctor`. If `pymol` is absent, give the exact `mamba` or `conda` install command using `-c conda-forge -c schrodinger pymol-open-source`, wait for installation or install when authorized, and verify with `pymol -cq`.
2. **Inspect the structure first** with `inspect <input>`. Never guess chain IDs, ligand residue names, or whether B-factors hold pLDDT on a `0–1` or `0–100` scale. For `.vbio` archives, `inspect` reads `workspace.json`, locates the top-ranked model inside `results.zip`, and notes any bundled receptor template in `evidence/`.
3. **Select preset, palette, and journal layout**:
   - `complex` — overall protein/complex architecture with low-saturation chain colors, fancy helices, smooth loops, and soft occlusion lighting.
   - `pocket` — binding-site close-up: semi-transparent receptor cartoon, 4.5 Å side-chain sticks (`cartoon_side_chain_helper`), element-colored ligand with themed carbon, polar contacts (`mode=2`), optional cavity surface (`--cavity`), and outlined residue labels.
   - `plddt` — AlphaFold/Boltz/Protenix four-band confidence map (`#0053D6` >90, `#65CBF3` 70–90, `#FFDB13` 50–70, `#FF7D45` ≤50), auto-scaled for `0–1` or `0–100` B-factors.
   - `peptide` — receptor with soft surface contour, highlighted peptide/cyclic chain, automatic detection and stick emphasis for non-natural residues, and interface polar contacts.
   - `align` — structural superposition (`align` / `super` / `cealign`) against `--reference` (or auto-discovered template from `.vbio`), muted reference gray vs. high-contrast model, printing alignment RMSD.
   - `surface` — high-quality solvent surface (`surface_quality=2`) with diffuse lighting, optional hydrophobicity or chain coloring, and inset stick ligand.
   - `silhouette` — flat editorial illustration (`ray_trace_mode=1`, shadowless soft outline) for graphical abstracts and mechanism schematics.
4. **Render and inspect the output**:
   ```bash
   python3 <skill>/scripts/pymol_fig.py render model.cif \
     --preset pocket --palette nature --layout single --transparent \
     --out figures/fig2a
   ```
   Open or inspect the rendered PNG when vision is available. If the ligand or interface is occluded, refine orientation via `--rotate x,90` or lock a shared camera matrix with `--view` across related panels, then re-render from the `.pml` script.

## Publication defaults enforced by the script

- Orthoscopic projection (`orthoscopic=1`), crisp anti-aliasing (`antialias=2`), and clean white or transparent background (`ray_opaque_background=0` with `--transparent` for Illustrator/Inkscape composition).
- Balanced four-light studio setup (`ambient=0.38`, `direct=0.60`, `specular=0.22`, `shininess=15`, `light_count=4`, soft `ray_shadow_decay_factor=0.12`) paired with dark-slate contours (`ray_trace_mode=1`, `ray_trace_color=0x333333`) instead of default harsh black outlines or glossy plastic highlights.
- Journal-accurate pixel sizes at 300 DPI (`single` 89 mm → `1051×840`, `wide` 183 mm → `2161×1440`, `square` → `1800×1800`, `tall` → `1440×2000`), overridable via `--width`, `--height`, and `--dpi`.
- Non-polar hydrogens hidden (`remove hydro and (elem C extend 1)`), double bonds enabled on organic ligands (`valence=1`), and never using inverted crystallographic B-factor rainbow ramps for pLDDT.

## Pairing with V-Bio

Accepts V-Bio `.vbio` workspaces and raw `_results.zip` downloads directly:

```bash
python3 <skill>/scripts/pymol_fig.py inspect vbio-results/vbio-<task_id>.vbio
python3 <skill>/scripts/pymol_fig.py render vbio-results/vbio-<task_id>.vbio \
  --preset complex --palette nature --out figures/complex
```

When comparing a prediction against its uploaded receptor template, `--preset align` automatically picks up `evidence/template_*.pdb|.cif` from a `.vbio` archive unless `--reference` is passed explicitly.
