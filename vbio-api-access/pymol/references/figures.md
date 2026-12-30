# Figures

Choose one motif for the requested view. The examples below are alternatives. Render only for a requested export.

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
python3 <skill>/scripts/pymol_ctl.py style complex <object> --palette slate
python3 <skill>/scripts/pymol_ctl.py style pocket <object>
python3 <skill>/scripts/pymol_ctl.py style pocket <object> --ligand "<residue name>" --cutoff 5 --labels --label-limit 6
python3 <skill>/scripts/pymol_ctl.py style pocket <object> --cavity
python3 <skill>/scripts/pymol_ctl.py style interface <object>
python3 <skill>/scripts/pymol_ctl.py style interface <object> --receptor A --binder B --palette sage --side-chains
python3 <skill>/scripts/pymol_ctl.py style confidence <object>
python3 <skill>/scripts/pymol_ctl.py style confidence <object> --scale 0-1
python3 <skill>/scripts/pymol_ctl.py style surface <object> --color-by yrb
python3 <skill>/scripts/pymol_ctl.py style align <mobile> --target <target> --align-method cealign
```

| Motif | Shows | Options |
| --- | --- | --- |
| `studio` | Nothing new. Applies the series to what is shown. | `--series`, `--palette`, `--transparent` |
| `complex` | The whole object: cartoon by chain, ligands, non-natural residues, ions. | `--surface t` adds a chain-colored surface |
| `pocket` | Ligand and surrounding side chains. | `--ligand`, `--cutoff`, `--cavity`, `--surface t`, `--contacts`, `--labels`, `--label-limit` |
| `interface` | Binder on the receptor surface. | `--receptor`, `--binder`, `--cutoff`, `--hotspot`, `--side-chains`, `--surface t`, `--contacts`, `--labels`, `--label-limit` |
| `confidence` | Cartoon in four pLDDT bands. | `--scale auto`, `0-1`, `0-100` |
| `surface` | Polymer surface by chain, or by YRB hydrophobicity. | `--color-by chain`, `yrb`; `--surface t` |
| `align` | Target as a gray ghost, mobile in color, RMSD reported. | `--target`, `--align-method align`, `super`, `cealign` |

## Peptides and ligands

- Read the chain types and `secondary_structure` from `inspect`. For a peptide on a protein, choose `complex` for an overview or `interface` for a binding surface. Give chain IDs explicitly for repeated complexes. Use `+` for grouped chains and `_` for a blank ID.
- The viewer keeps existing helices and sheets. An unassigned all-D chain with at least three consistent stereocenters can be assigned by DSS on a temporary mirrored copy of state 1. Only H/S assignments are copied back. Check `inferred_d_residues` in the load result. A missing or mixed-chirality trace may stay unassigned.
- Use ribbons for structured peptides and sticks to show short loops, closures or linkers. Do not invent helices. Check the original bonds when the file lacks a connection. Use `show cartoon` or `show sticks` for a targeted override.
- `--side-chains` shows binder side chains at the interface. `--hotspot` tints receptor surface within 4 Å. For a small molecule use `pocket` and name the ligand with `--ligand`. Add `--cavity` only for a cutaway.
- Contacts and labels are opt-in. `--contacts` shows N/O pairs within 3.5 Å. Use `plip` for chemical categories. `--labels` ranks residues by nearby partner atoms and labels up to four by default. Set `--label-limit` for another count.
- `--keep-view` preserves the current camera. For just a palette change use `color by-role <object> --palette sand`.
- Read the returned selections before further edits. The surface, distance dashes and any residue labels are separate objects. Delete a label object by its returned name. A new motif replaces the previous motif's selections and surface.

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

A draft is 960 px wide at 150 dpi and takes a few seconds. The default output metadata is 300 dpi. Set pixel dimensions for the final print size. `--mode` is `plain`, `outline` for colored outlines, `mono` for black outlines on white, or `cartoon` for outlines on the ribbon only; it overrides the series for one image. `--shadows` and `--no-shadows` override the shadows for one image. `--views N` renders N views turned about the vertical axis into `turn_01.png` to `turn_0N.png`. `--width`, `--height` and `--dpi` override the layout. Render restores the view, the settings, the labels and the state afterwards.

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
2. If labels were requested, check the original numbering and legibility at the intended print size.
3. Hide what the panel is not about: `hide everything "<object> and chain <chain>"`.
4. Keep one series for all panels of a figure, and one palette when the panels share chains.
5. Check the requested output for clipping and hidden partners.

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
