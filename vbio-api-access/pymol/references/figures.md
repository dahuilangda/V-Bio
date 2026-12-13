# Figures

A figure is a styled session and a camera. Style once, look at a draft, adjust the camera, render at print size.

## Styles

```bash
python3 <skill>/scripts/pymol_ctl.py style complex pred
python3 <skill>/scripts/pymol_ctl.py style pocket pred --ligand BEN --cavity --labels
python3 <skill>/scripts/pymol_ctl.py style peptide pred --receptor A --binder B --labels
python3 <skill>/scripts/pymol_ctl.py style align pred --target template
python3 <skill>/scripts/pymol_ctl.py style plddt pred --scale 0-100
python3 <skill>/scripts/pymol_ctl.py style surface pred --color-by yrb --surface 0.4
python3 <skill>/scripts/pymol_ctl.py style silhouette pred
python3 <skill>/scripts/pymol_ctl.py style studio --studio-mode silhouette
```

| Style | Produces |
| --- | --- |
| `complex` | Cartoon with chains in palette colors, ligands as sticks, metals as spheres. `--surface 0.5` adds a translucent surface. |
| `pocket` | Transparent receptor, ligand and side chains within `--cutoff` as sticks, polar contacts as dashes. `--cavity` adds a cavity surface, `--labels` residue labels. |
| `peptide` | Receptor as a translucent surface, binder as a cartoon tube with sticks, non-natural residues in an accent color, interface contacts. With two chains the shorter is the binder; set both with `--receptor` and `--binder`. |
| `plddt` | Cartoon in four confidence bands. `--scale 0-1` or `0-100` when the range is ambiguous. |
| `surface` | Solvent surface by chain, or by YRB hydrophobicity. `--surface` sets the transparency. |
| `silhouette` | Flat rendering with black outlines. |
| `align` | Two objects superposed, target gray and transparent, mobile in color, with RMSD. |
| `studio` | Lighting only: `standard`, `surface` or `silhouette`. |

`style` sets lighting for a white background and print size: orthoscopic camera, outlines, soft shadows, smooth ribbons. `--transparent` removes the background and `--palette` changes the colors.

`style` keeps every atom. It hides waters and non-polar hydrogens; show them again with `show`, or delete them with `edit remove-waters`. It creates named selections for the parts it highlights: `pred_lig`, `pred_pocket`, `pred_receptor`, `pred_peptide`, `pred_interface`, `pred_non_natural`. `pocket` and `peptide` also draw dashes as the object `pred_hbonds`. The result reports the names it created.

For a different combination, build it: `select`, `show`, `hide`, `color`, `label`, then `style studio` for the lighting.

## Camera and scenes

```bash
python3 <skill>/scripts/pymol_ctl.py camera zoom "pred_lig or pred_pocket" 3
python3 <skill>/scripts/pymol_ctl.py camera orient ligand
python3 <skill>/scripts/pymol_ctl.py camera center ligand
python3 <skill>/scripts/pymol_ctl.py camera turn y 20
python3 <skill>/scripts/pymol_ctl.py camera move x 5
python3 <skill>/scripts/pymol_ctl.py camera clip near 20
python3 <skill>/scripts/pymol_ctl.py camera get
python3 <skill>/scripts/pymol_ctl.py camera set 0.47,0.86,...
python3 <skill>/scripts/pymol_ctl.py camera reset
python3 <skill>/scripts/pymol_ctl.py scene store pocket --message "Active site"
python3 <skill>/scripts/pymol_ctl.py scene list
python3 <skill>/scripts/pymol_ctl.py scene recall pocket
python3 <skill>/scripts/pymol_ctl.py scene clear pocket
```

`turn` and `move` change the camera, not coordinates. `zoom` takes a buffer in ångström. A scene stores the view, representations and colors, so render every panel from its scene to keep one camera. For panels that are compared, `camera get` once and `camera set` before each render.

## Render

```bash
python3 <skill>/scripts/pymol_ctl.py render draft.png --draft
python3 <skill>/scripts/pymol_ctl.py render fig2a.png --layout single --transparent
python3 <skill>/scripts/pymol_ctl.py render fig2b.png --layout wide --mode mono --no-shadows
python3 <skill>/scripts/pymol_ctl.py render turn_01.png --layout square --views 6 --draft
python3 <skill>/scripts/pymol_ctl.py render state2.png --state 2
```

A draft is 960 px wide at 150 dpi and takes a few seconds. A final render is ray traced at 300 dpi. `--mode` is `plain`, `outline` for colored outlines, `mono` for black outlines on white, or `cartoon` for outlines on the ribbon only. `--shadows` and `--no-shadows` override the session for one image. `--views N` renders N views turned about the vertical axis into `turn_01.png` to `turn_0N.png`, a contact sheet to pick a view from. `--width`, `--height` and `--dpi` override the layout. Render restores the view, the settings and the state afterwards.

The first render in a session loads fonts and shaders and is the slowest. Ray tracing uses up to 16 threads for the time of the render. A transparent cartoon with outlines is the costliest combination: a one-column figure then takes about half a minute, and `--mode plain` renders several times faster. Pass `--timeout` above the default 300 s when a render of a large complex needs more.

| Layout | Pixels | Use |
| --- | --- | --- |
| `single` | 1051×840 | One column, 89 mm. |
| `one-half` | 1417×1063 | One and a half columns. |
| `wide` | 2161×1440 | Two columns, 183 mm. |
| `square` | 1800×1800 | Thumbnail. |
| `tall` | 1440×2000 | Elongated complex. |
| `hd` | 2400×1800 | Slides and screen. Default. |

## Composition

1. One focal element per panel: receptor muted or translucent, ligand or peptide in the accent color.
2. Label only the residues the reader needs. Move labels off the structure with `label --position`.
3. Hide what is not about the panel: `hide everything "pred and resn HOH"`.
4. Open every draft. Framing, clipped surfaces and hidden ligands are invisible in JSON.

## Movies

```bash
python3 <skill>/scripts/pymol_ctl.py style complex pred
python3 <skill>/scripts/pymol_ctl.py movie --frames 90 --out-dir frames --fps 30 --encode turntable.mp4
python3 <skill>/scripts/pymol_ctl.py movie --motion rock --degrees 30 --frames 36
```

`movie` renders a full turn or a rocking swing as `frames/frame_0001.png` onward, with the view restored afterwards. `--encode` needs `ffmpeg` on PATH; without it the result prints the command that encodes the frames. Frames are 960×720 by default and 1920×1440 with `--full`. Ray tracing every frame is slow: try three frames first.

## Export

```bash
python3 <skill>/scripts/pymol_ctl.py save session.pse
python3 <skill>/scripts/pymol_ctl.py save receptor.pdb --selection "pred and polymer"
python3 <skill>/scripts/pymol_ctl.py save ligand.sdf --selection ligand
python3 <skill>/scripts/pymol_ctl.py save models.pdb --selection "ensemble" --state all
python3 <skill>/scripts/pymol_ctl.py save scene.wrl --selection "pred and name CA"
```

A `.pse` holds the whole session and reopens in the PyMOL window with every setting and selection. Structure formats follow the extension: `.pdb`, `.cif`, `.sdf`, `.mol2`, `.pqr`, `.fasta`. Geometry for Blender or other 3D tools: `.wrl`, `.obj`, `.pov`. `--state all` writes every state of a multi-state object.

PyMOL writes PNG only. Convert to TIFF or another format outside PyMOL.
