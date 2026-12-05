# Publication Style

Structural figures in Nature, Science and Cell share an orthoscopic camera, soft even lighting, muted context, and saturated color only on the element the panel is about. `style` applies these defaults.

## What `style` sets

| Setting | Value | Reason |
| --- | --- | --- |
| Background | White, or transparent with `--transparent` | Transparent for assembly in Illustrator or Inkscape. |
| Camera | Orthoscopic | No perspective distortion of distances. |
| Edges | `antialias 2`, `cartoon_fancy_helices`, `cartoon_smooth_loops`, `cartoon_sampling 14` | Smooth ribbons at print size. |
| Outline | `ray_trace_mode 1`, color `0x333B44`, gain 0.10 | Separates overlapping chains without a heavy line. |
| Lighting | `ambient 0.38`, `direct 0.60`, `specular 0.22`, `shininess 15`, 4 lights | Satin, not glossy. |
| Shadows | On, decay 0.12 over 2 Å | Depth without black pockets. |
| Depth cue | Off | No gray wash on distant domains. |
| Cartoon | Discrete colors, inner helix `0xE3E7ED` | Clean secondary-structure boundaries. |
| Sticks | Radius 0.16, valence on | Bonds visible at single-column width. |
| Surface | Quality 2, transparency mode 2 | Smooth and correct through transparent surfaces. |

`silhouette` replaces shadows and lighting with a flat outlined look. `surface` raises the light count and lowers specular for a matte surface.

## Layouts

300 dpi. Widths follow Nature's 89 mm single column and 183 mm double column.

| Layout | Pixels | Use |
| --- | --- | --- |
| `single` | 1051×840 | One-column panel. |
| `one-half` | 1417×1063 | 1.5-column panel. |
| `wide` | 2161×1440 | Double-column panel. |
| `square` | 1800×1800 | Square thumbnail. |
| `tall` | 1440×2000 | Vertical complex, elongated assembly. |
| `hd` | 2400×1800 | Slides and screen. Default. |

Science's single column is 55 mm (650 px) and Cell's is 85 mm (1004 px). Pass `--width` and `--height` for those.

## Composition

1. One focal element per panel. Receptor at 60 to 70 percent transparency or in the muted gray; ligand or peptide in the accent color.
2. Ligand sticks slightly thicker than side chains: 0.20 against 0.15.
3. Contact dashes thin and dark: `dash_radius 0.055`, `dash_gap 0.32`, `dash_length 0.22`.
4. The same camera for panels that are compared. `camera get` prints the 18-value view and `camera set` restores it.
5. Residue labels only when the reader needs them: `style pocket --labels`.

## Iteration

Render a draft, open it, change one thing, render again. Three draft cycles cost less than one wrong final render.

```bash
python3 <skill>/scripts/pymol_ctl.py style pocket complex --cavity --transparent
python3 <skill>/scripts/pymol_ctl.py render draft.png --draft
python3 <skill>/scripts/pymol_ctl.py camera turn y 20
python3 <skill>/scripts/pymol_ctl.py render draft.png --draft
python3 <skill>/scripts/pymol_ctl.py render fig2a.png --layout single --transparent
```

## Deliverables

A final `render` gives the PNG. `save session.pse` gives an editable session with every setting and selection. A transparent PNG composites over other artwork without a background to remove.
