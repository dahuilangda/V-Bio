# Viewing

Representations, colors, labels and settings. Commands change the session; `render` shows the result.

## Representations

```bash
python3 <skill>/scripts/pymol_ctl.py show cartoon "pred and polymer"
python3 <skill>/scripts/pymol_ctl.py show sticks ligand
python3 <skill>/scripts/pymol_ctl.py show spheres "resn ZN+MG"
python3 <skill>/scripts/pymol_ctl.py show sticks ligand --only
python3 <skill>/scripts/pymol_ctl.py hide lines "pred and polymer"
python3 <skill>/scripts/pymol_ctl.py hide everything pred
```

`show` adds a representation. `--only` turns every other representation of the selection off first. `hide` removes one representation, or all of them with `everything`.

| Representation | Gives |
| --- | --- |
| `cartoon`, `ribbon` | Secondary-structure ribbon for polymers. |
| `sticks`, `lines` | Bonds. `sticks` is thicker. |
| `spheres`, `nb_spheres` | Atoms as spheres; `nb_spheres` is small spheres for non-bonded atoms such as ions and waters. |
| `surface`, `dots`, `mesh` | Molecular surface as a solid sheet, dots or wireframe. |
| `labels` | The text set with `label`. |

Ligands, ions and waters are not polymers, so a cartoon of `polymer` does not show them. Show them separately.

## Colors

```bash
python3 <skill>/scripts/pymol_ctl.py color marine "pred and chain A"
python3 <skill>/scripts/pymol_ctl.py color by-role <object> --palette slate
python3 <skill>/scripts/pymol_ctl.py color by-chain <object> --palette atlas
python3 <skill>/scripts/pymol_ctl.py color by-ss "pred and polymer"
python3 <skill>/scripts/pymol_ctl.py color by-element ligand --carbon palegreen
python3 <skill>/scripts/pymol_ctl.py color atlas_ligand "<object>_lig"
```

| Scheme | Result |
| --- | --- |
| A color name or `0xRRGGBB` | One color. Names are PyMOL's, for example `marine`, `palegreen`, `gray80`, `deepsalmon`. |
| `by-role` | Recolor the whole named complex, pocket or interface while retaining its view and representations. Keep quantitative color scales separate. |
| `by-chain` | Every chain in a palette color, in alphabetical chain order. Identical sequences do not share a color here; `style complex` colors by entity. |
| `by-ss` | The palette’s binder, pocket and surface colors distinguish helices, sheets and other protein residues. |
| `by-element` | Nitrogen blue, oxygen red, sulfur yellow, fluorine green, chlorine dark green, phosphorus orange. Carbons keep their color, or take `--carbon`. |

## Gradients

```bash
python3 <skill>/scripts/pymol_ctl.py spectrum b "pred and polymer" --min 0 --max 100 --palette "gray90 marine"
python3 <skill>/scripts/pymol_ctl.py spectrum count "pred and chain A" --palette "gray90 marine"
python3 <skill>/scripts/pymol_ctl.py spectrum b "pred and polymer" --putty
```

Use `b` for B-factors, `q` for occupancy, `count` for position and `pc` for partial charge. Set the same limits across panels. The default gradient runs from light gray to marine. Use `style confidence` only for known pLDDT values.

## Labels

Residue labels are optional. Select the source object and residues. Use the layer name in the response, usually `<object>_labels`. These are independent operations.

```bash
python3 <skill>/scripts/pymol_ctl.py label "pred and chain B and resi 35A+42"
python3 <skill>/scripts/pymol_ctl.py hide labels pred_labels
python3 <skill>/scripts/pymol_ctl.py show labels pred_labels
python3 <skill>/scripts/pymol_ctl.py label "pred and chain B and resi 35A" --clear
python3 <skill>/scripts/pymol_ctl.py object delete pred_labels
python3 <skill>/scripts/pymol_ctl.py label pred --clear
```

The layer uses the original chain, residue code and residue ID including its insertion code, for example `B:MLE 35A`. Toggle or delete it in the object list. Structure exports omit label anchors. A saved session retains them.

```bash
python3 <skill>/scripts/pymol_ctl.py label "pred and resi 45+102" --text '"%s-%s" % (resn, resi)'
python3 <skill>/scripts/pymol_ctl.py label ligand --every-atom --text name --size -0.5 --color black --outline white
```

`--text` accepts a PyMOL atom expression. `--every-atom` or a selection with no Cα places text directly on atoms. A negative size scales with zoom. `--position x y z` sets a manual offset.

## Settings

```bash
python3 <skill>/scripts/pymol_ctl.py set cartoon_transparency 0.6 "pred and polymer"
python3 <skill>/scripts/pymol_ctl.py set stick_radius 0.2 ligand
python3 <skill>/scripts/pymol_ctl.py set ray_shadows 0
python3 <skill>/scripts/pymol_ctl.py get ray_trace_mode
python3 <skill>/scripts/pymol_ctl.py setting --prefix dash_
python3 <skill>/scripts/pymol_ctl.py setting cartoon_oval_length
python3 <skill>/scripts/pymol_ctl.py unset cartoon_transparency "pred and polymer"
```

`set` takes the value as a number, `on`/`off`, a color, or three numbers for a vector such as `label_position 0,0,1.5`. With a selection the setting applies to those atoms. Settings are read back globally or for one object; values set for a selection cannot be read back. `setting` prints the description from PyMOL's own reference, one setting or a family by prefix.

| Setting | Changes |
| --- | --- |
| `cartoon_transparency`, `stick_transparency`, `sphere_transparency` | Transparency of one representation. `transparency` alone is for surfaces. |
| `cartoon_fancy_helices`, `cartoon_flat_sheets`, `cartoon_oval_length`, `cartoon_tube_radius` | Ribbon shapes. |
| `stick_radius`, `sphere_scale`, `dash_radius`, `dash_gap`, `dash_length`, `dash_width` | Thickness of bonds, atoms and measurements. |
| `label_size`, `label_color`, `label_outline_color`, `label_font_id` | Labels. |
| `ray_trace_mode`, `ray_trace_color`, `ray_trace_gain`, `ray_shadow`, `antialias`, `orthoscopic`, `depth_cue` | The ray-traced look. `render --mode` and `--no-shadows` cover the common cases. |
| `surface_quality`, `transparency_mode`, `two_sided_lighting` | Surfaces. |
| `bg_rgb`, `ray_opaque_background` | Background. `style --series` and `render --transparent` cover the common cases. |
| `cartoon_nucleic_acid_mode`, `cartoon_ring_mode` | Nucleic acid and ring display. |
| `grid_mode`, `grid_slot` | Several objects side by side in one view. |

## Direct PyMOL commands

```bash
python3 <skill>/scripts/pymol_ctl.py cmd "util.chainbow pred"
python3 <skill>/scripts/pymol_ctl.py cmd "h_add lig and pocket; distance hb, lig, pocket, mode=2"
python3 <skill>/scripts/pymol_ctl.py py "result = cmd.get_extent('ligand')"
```

Use the commands above first. `cmd` accepts any PyMOL command line. Statements separated by `;` or a new line run in order and stop at the first that fails; the error names the statement and says how many did not run. `cmd` refuses `python`, `quit` and `reinitialize`, which would break the session. `py` runs Python with `cmd`, `util` and `stored` in scope; assign to `result` to return a value.

PyMOL aborts when `rms`, `rms_cur`, `fit`, `pair_fit`, `intra_rms` or `intra_rms_cur` receive an empty selection. `cmd` checks these selections first and refuses the command.
