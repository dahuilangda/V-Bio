# Publication Figure Style Guide (Nature / Science / Cell / NSMB)

High-impact structural biology figures share disciplined restraint: uncluttered geometry, soft directional lighting, orthoscopic camera, muted structural context, and high-contrast accents reserved strictly for the scientific focus.

## Journal column widths and pixel dimensions

Export at **300 DPI** for composite protein renders and **600 DPI** when fine stick bonds or inline typography remain inside the bitmap.

| Journal family | Single column | 1.5 column | Double column | Suggested PyMOL preset (`300 DPI`) |
| --- | --- | --- | --- | --- |
| Nature / NSMB / Nat. Chem. / Nat. Commun. | 89 mm (`1051 px`) | 120–136 mm (`1417–1606 px`) | 183 mm (`2161 px`) | `--layout single`, `one-half`, `wide` |
| Science / Sci. Adv. | 55 mm (`650 px`) | 120 mm (`1417 px`) | 175 mm (`2067 px`) | `--width 650` / `--layout one-half` / `wide` |
| Cell / Mol. Cell / Immunity | 85 mm (`1004 px`) | 114 mm (`1346 px`) | 174 mm (`2055 px`) | `--layout single`, `one-half`, `wide` |

Use `--transparent` (`set ray_opaque_background, 0`) whenever panels will be arranged in Adobe Illustrator, Inkscape, Figma, or Affinity Designer. Keep labels crisp vector text in the layout tool whenever possible; enable `--labels` in PyMOL when delivering standalone self-contained panels.

## Fixing default PyMOL visual flaws

| Default PyMOL problem | Top-journal standard | Exact PyMOL settings |
| --- | --- | --- |
| Black viewport background | Pure white or alpha transparent | `bg_color white`; `set ray_opaque_background, 0` (transparent) or `1` (white) |
| Perspective foreshortening distorts distances | Orthoscopic camera for accurate visual comparison | `set orthoscopic, 1` |
| Harsh glossy plastic highlights | Soft satin finish with multi-light diffusion | `set ambient, 0.38`; `set direct, 0.60`; `set specular, 0.22`; `set shininess, 15`; `set light_count, 4` |
| Pitch-black shadows obscuring pockets | Soft decaying ambient shadows | `set ray_shadow, 1`; `set ray_shadow_decay_factor, 0.12`; `set ray_shadow_decay_range, 2.0` |
| Unclear depth separation between overlapping chains | Subtle dark-slate silhouette outline | `set ray_trace_mode, 1`; `set ray_trace_color, 0x333B44`; `set ray_trace_gain, 0.10` |
| Foggy grey wash on rear domains | Disable depth fog on clean white figures | `set depth_cue, 0` |
| Jagged edges & coarse helix ribbons | High tessellation + 2× antialiasing | `set antialias, 2`; `set cartoon_fancy_helices, 1`; `set cartoon_smooth_loops, 1`; `set cartoon_sampling, 14`; `set surface_quality, 2` |
| Color bleeding across loop-helix junctions | Discrete secondary-structure transitions + pale inner helix | `set cartoon_discrete_colors, 1`; `set cartoon_highlight_color, 0xE3E7ED` |
| Main-chain atoms cluttering pocket sticks | Side-chain helper hides backbone carbonyls/amides | `set cartoon_side_chain_helper, 1` |
| Cluttered hydrogens & missing double bonds | Strip non-polar H, render aromatic/double bond orders | `remove hydro and (elem C extend 1)`; `set valence, 1` |

## Composition principles

1. **Hierarchy of focus**: Give the receptor or scaffold 60–75% transparency or muted slate-gray (`#C7D0D8`). Reserve saturated color exclusively for the ligand, designed peptide, active-site residues, or mutated motif.
2. **Stick width hierarchy**: Keep ligand sticks slightly bolder (`stick_radius, 0.20`) than surrounding protein side chains (`stick_radius, 0.14–0.15`) so the ligand reads immediately even at single-column print size.
3. **Hydrogen-bond dashes**: Use slender muted slate dashes (`dash_radius, 0.055`, `dash_gap, 0.32`, `dash_length, 0.22`, `color 0x36495E`) rather than thick bright-yellow default dashes (`mode=2` filters polar donor–acceptor geometry).
4. **Matched camera across multi-panel figures**: When showing Panel A (WT) vs. Panel B (mutant) or Panel A (complex) vs. Panel B (pLDDT), capture the camera once with `get_view` and pass the exact 18-number tuple via `--view` to every related panel.
5. **Reproducibility triplet**: Always deliver `.png` (raster art), `.pml` (editable recipe), and `.pse` (interactive session) together so reviewer revisions take seconds.
