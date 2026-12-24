# Figures

A figure is a series, a motif and a camera. Pick the series for where the figure goes, the motif for the question it answers, and adjust the live view. Render only for a requested export.

## Series

```bash
python3 <skill>/scripts/pymol_ctl.py style complex <object> --series atlas
python3 <skill>/scripts/pymol_ctl.py style pocket <object> --series journal
python3 <skill>/scripts/pymol_ctl.py style interface <object> --series slides --hotspot
python3 <skill>/scripts/pymol_ctl.py style complex <object> --series mono --palette okabe-ito
```

| Series | Background | Shading | Palette | Choose when |
| --- | --- | --- | --- | --- |
| `atlas` | White | Soft directional light, smooth ribbons, rounded sticks | `atlas` | Default for assemblies and close-ups. |
| `journal` | White | Matte with fine dark outlines | `npg` | Small panels that are read at a reduced size. |
| `slides` | Near black | Matte, saturated colors, larger labels | `tableau` | Dark slides and dark documents. |
| `mono` | White | Strong outlines, three colors only | `mono` | Posters, teaching, grayscale print. |

A series fixes the background, the light, the outlines, the ribbon shape, the stick and dash thickness, the label font and a default palette. `--palette` uses another palette for that one motif. `--transparent` keeps the look and removes the background.

## Motifs

```bash
python3 <skill>/scripts/pymol_ctl.py style studio
python3 <skill>/scripts/pymol_ctl.py style complex <object> --surface 0.6
python3 <skill>/scripts/pymol_ctl.py style pocket <object>
python3 <skill>/scripts/pymol_ctl.py style pocket <object> --ligand "<residue name>" --cutoff 5 --labels --label-limit 6
python3 <skill>/scripts/pymol_ctl.py style pocket <object> --cavity
python3 <skill>/scripts/pymol_ctl.py style interface <object>
python3 <skill>/scripts/pymol_ctl.py style interface <object> --receptor "<chains>" --binder "<chains>" --hotspot --labels
python3 <skill>/scripts/pymol_ctl.py style confidence <object>
python3 <skill>/scripts/pymol_ctl.py style confidence <object> --scale 0-1
python3 <skill>/scripts/pymol_ctl.py style surface <object> --color-by yrb
python3 <skill>/scripts/pymol_ctl.py style align <mobile> --target <target> --align-method cealign
```

| Motif | Shows | Options |
| --- | --- | --- |
| `studio` | Nothing new. Applies the series to what is shown. | `--series`, `--palette`, `--transparent` |
| `complex` | The whole object: cartoon by chain, ligands, non-natural residues, ions. | `--surface t` adds a chain-colored surface |
| `pocket` | A ligand in front, the side chains around it, polar contacts. The camera looks into the pocket. | `--ligand`, `--cutoff`, `--cavity`, `--surface t`, `--labels`, `--label-limit` |
| `interface` | The binder as a cartoon on the receptor surface with polar contacts. The camera looks at the interface from the binder. | `--receptor`, `--binder`, `--cutoff`, `--hotspot`, `--side-chains`, `--surface t`, `--labels`, `--label-limit` |
| `confidence` | Cartoon in four pLDDT bands. | `--scale auto`, `0-1`, `0-100` |
| `surface` | Polymer surface by chain, or by YRB hydrophobicity. | `--color-by chain`, `yrb`; `--surface t` |
| `align` | Target as a gray ghost, mobile in color, RMSD reported. | `--target`, `--align-method align`, `super`, `cealign` |

| Question | Motif |
| --- | --- |
| What does the complex look like | `complex` |
| How does a small molecule or a peptide sit in its pocket | `pocket`, with `--labels` for the residues |
| How deeply is the ligand buried | `pocket --cavity` |
| How does a binder dock onto a target, and which part of the target it touches | `interface --hotspot` |
| Which parts of a prediction to trust | `confidence` |
| Is a surface hydrophobic or charged | `surface --color-by yrb` |
| Did a prediction reproduce a template | `align` |

Rules the motifs follow:

- A ligand is every non-polymer, non-ion residue. Name it with `--ligand` when the file holds more than one.
- `interface` takes the shortest chain as the binder and the chains it touches as the receptor. Give both when the complex has more chains. `inspect` reports a blank chain ID as `_`, and `--receptor _` names it.
- `--hotspot` colors the receptor surface within 4 Å of the binder. `--side-chains` adds the side chains of the binder at the interface; they are left out by default so the surface stays clean.
- `--cavity` cuts the receptor surface open just in front of the ligand, in place of the cartoon. `--surface t` sets the transparency of that surface.
- `--labels` ranks contacting residues. In `atlas`, standard amino acids use one letter and the original residue number. Modified residues retain their codes. Duplicate names get a chain prefix. The label is a white box placed near the Cα without a pointer. `--label-limit` caps the count. Check the labels in the window after a change of angle.
- `atlas` uses cylindrical helices for overviews of objects with at least 600 polymer residues and ribbons for smaller objects. Pass `--keep-view` to preserve the current camera. In pockets and interfaces with side chains, the ribbon follows the backbone more closely. Ligand sticks are thicker than side chains. Use `set valence 1` after styling to show bond orders or `render --mode outline` for contours. Other series retain leader lines.
- Every motif keeps all atoms, hides waters and non-polar hydrogens, and replaces what an earlier `style` built for the same object.

`style` names what it creates and reports the names. Selections: `<object>_lig`, `<object>_pocket`, `<object>_receptor`, `<object>_binder`, `<object>_interface`, `<object>_binder_interface`. Objects: `<object>_receptor_surface` for a receptor surface, `<object>_hbonds` for the dashes, `<object>_labels_leaders` for series with leader lines. Use them in later selections: `camera zoom "<object>_pocket" 3`.

For a combination the motifs do not cover, build it: `select`, `show`, `hide`, `color`, `label`, then `style studio` for the series.

## Camera and scenes

```bash
python3 <skill>/scripts/pymol_ctl.py camera face "<selection>" "<context>"
python3 <skill>/scripts/pymol_ctl.py camera zoom "<selection>" 3
python3 <skill>/scripts/pymol_ctl.py camera orient "<selection>"
python3 <skill>/scripts/pymol_ctl.py camera center "<selection>"
python3 <skill>/scripts/pymol_ctl.py camera turn y 20
python3 <skill>/scripts/pymol_ctl.py camera move x 5
python3 <skill>/scripts/pymol_ctl.py camera get
python3 <skill>/scripts/pymol_ctl.py camera set 0.47,0.86,-0.2,-0.5,0.6,-0.6,0.7,0.4,0.5,-5,3,40,-1,2,1,25,80,20
python3 <skill>/scripts/pymol_ctl.py camera reset
python3 <skill>/scripts/pymol_ctl.py scene store <scene> --message "Active site"
python3 <skill>/scripts/pymol_ctl.py scene list
python3 <skill>/scripts/pymol_ctl.py scene recall <scene>
python3 <skill>/scripts/pymol_ctl.py scene clear <scene>
```

`face` turns the scene so that the selection is in front and the context behind it: a ligand in front of its protein, a binder in front of its receptor. Without a context the rest of the scene is the context. `turn` and `move` change the camera, not coordinates. `zoom` takes a buffer in ångström. A scene stores the view, representations and colors, so render every panel from its scene to keep one camera.

## Render

```bash
python3 <skill>/scripts/pymol_ctl.py render draft.png --draft
python3 <skill>/scripts/pymol_ctl.py render figure.png --layout single --transparent
python3 <skill>/scripts/pymol_ctl.py render figure.png --layout wide --mode mono --no-shadows
python3 <skill>/scripts/pymol_ctl.py render figure.png --layout slide
python3 <skill>/scripts/pymol_ctl.py render turn_01.png --layout square --views 6 --draft
python3 <skill>/scripts/pymol_ctl.py render figure.png --width 1200 --height 600
```

A draft is 960 px wide at 150 dpi and takes a few seconds. A final render is ray traced at 300 dpi. `--mode` is `plain`, `outline` for colored outlines, `mono` for black outlines on white, or `cartoon` for outlines on the ribbon only; it overrides the series for one image. `--shadows` and `--no-shadows` override the shadows for one image. `--views N` renders N views turned about the vertical axis into `turn_01.png` to `turn_0N.png`. `--width`, `--height` and `--dpi` override the layout. Render restores the view, the settings, the labels and the state afterwards.

The first render in a session loads fonts and shaders and is the slowest. Ray tracing uses up to 16 threads for the time of the render. A transparent cartoon with outlines is the costliest combination: a one-column figure then takes about half a minute, and `--mode plain` renders several times faster. Pass `--timeout` above the default 300 s when a render of a large complex needs more.

| Layout | Pixels | Use |
| --- | --- | --- |
| `single` | 1051×840 | One column, 89 mm. |
| `one-half` | 1417×1063 | One and a half columns. |
| `wide` | 2161×1440 | Two columns, 183 mm. |
| `square` | 1800×1800 | Thumbnail. |
| `tall` | 1440×2000 | Elongated complex. |
| `hd` | 2400×1800 | Screen and slides. Default. |
| `slide` | 2400×1350 | A 16:9 slide at 150 dpi. |

## Composition

1. One focal element per panel. The motifs already mute the context: a light receptor, a colored ligand or binder.
2. Start with three or four labels. If a site is crowded, rotate the camera or split the detail across panels.
3. Hide what the panel is not about: `hide everything "<object> and chain <chain>"`.
4. Keep one series for all panels of a figure, and one palette when the panels share chains.
5. Open every draft. Framing, clipped surfaces and hidden ligands are invisible in JSON.

## Movies

```bash
python3 <skill>/scripts/pymol_ctl.py movie --frames 90 --out-dir frames --fps 30 --encode turntable.mp4
python3 <skill>/scripts/pymol_ctl.py movie --motion rock --degrees 30 --frames 36
python3 <skill>/scripts/pymol_ctl.py movie --full --encode turntable.mp4
```

`movie` renders a full turn or a rocking swing as `frames/frame_0001.png` onward, with the view restored afterwards. `--encode` needs `ffmpeg` on PATH; without it the result prints the command that encodes the frames. Frames are 960×720 by default and 1920×1440 with `--full`. Ray tracing every frame is slow: try three frames first.

## Export

```bash
python3 <skill>/scripts/pymol_ctl.py save session.pse
python3 <skill>/scripts/pymol_ctl.py save receptor.pdb --selection "<object> and polymer"
python3 <skill>/scripts/pymol_ctl.py save ligand.sdf --selection "<object>_lig"
python3 <skill>/scripts/pymol_ctl.py save models.pdb --selection <ensemble> --state all
```

A `.pse` holds the whole session and reopens in the PyMOL window with every setting and selection. Structure formats follow the extension: `.pdb`, `.cif`, `.sdf`, `.mol2`, `.pqr`, `.fasta`. Geometry for other 3D tools: `.wrl`, `.obj`, `.pov`. `--state all` writes every state of a multi-state object.

PyMOL writes PNG only. Convert to TIFF or another format outside PyMOL.
