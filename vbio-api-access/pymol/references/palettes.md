# Palettes

Choose a palette for the requested view. Preserve the current colors when the user asks for something else. For related panels keep each component in the same role.

| Palette | Use |
| --- | --- |
| `atlas` | Powder blue and clay. General peptide overview on white. |
| `slate` | Light gray and deep blue. Strong value contrast in small panels. |
| `sage` | Muted green and plum. Surface views with a distinct binder. |
| `sand` | Warm neutral and teal. Interfaces on a light background. |

```bash
python3 <skill>/scripts/pymol_ctl.py color by-role pred --palette slate
python3 <skill>/scripts/pymol_ctl.py style interface pred --receptor A --binder B --palette sage
```

The first command changes role colors in place. The second builds an interface view. Use a single command for the requested operation. For a named component use `color` on that selection.

## Catalog

| Palette | Receptor | Binder | Surface | Ligand | Pocket | Contact | Hotspot | Modified |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `atlas` | `#AEC6D0` | `#93503F` | `#D3DFE1` | `#EDAB73` | `#5C8CA1` | `#393541` | `#90B2B8` | `#B75D7B` |
| `slate` | `#B9C3CD` | `#355E76` | `#DBE0E5` | `#537B90` | `#84909C` | `#455466` | `#A2B0BE` | `#947282` |
| `sage` | `#ACC2B5` | `#785675` | `#DCE5DF` | `#865B73` | `#6C9087` | `#4B5C57` | `#98B3A6` | `#95655C` |
| `sand` | `#CCBFAD` | `#226965` | `#E9E4DB` | `#347976` | `#9C8F7B` | `#5D554B` | `#C6B79D` | `#915C53` |
| `npg` | `#C7D0D8` | `#00A087` | `#DDE3EA` | `#F39B7F` | `#7F8F9F` | `#36495E` | `#E64B35` | `#7E6148` |
| `lancet` | `#CBD5DF` | `#0099B4` | `#DCE4EC` | `#FDAF91` | `#7D8FA3` | `#2C3E50` | `#ED0000` | `#925E9F` |
| `nejm` | `#CBD3DB` | `#0072B5` | `#DDE3EA` | `#E18727` | `#8494A6` | `#34495E` | `#BC3C29` | `#EE4C97` |
| `jama` | `#C9D1D8` | `#00A1D5` | `#DAE0E6` | `#DF8F44` | `#7C8A96` | `#2F3E4E` | `#B24745` | `#B24745` |
| `aaas` | `#C8D0DA` | `#008B45` | `#D9E0E8` | `#008280` | `#7A8899` | `#2B3648` | `#EE0000` | `#631879` |
| `okabe-ito` | `#CED4DA` | `#0072B2` | `#DEE3E8` | `#E69F00` | `#7C8792` | `#344454` | `#D55E00` | `#CC79A7` |
| `tableau` | `#C9D2DC` | `#76B7B2` | `#DCE2E9` | `#F28E2B` | `#7F8C9C` | `#33475B` | `#E15759` | `#B07AA1` |
| `tol-muted` | `#CCD4DB` | `#44AA99` | `#DCE2E8` | `#AA4499` | `#7D8996` | `#2F3E4E` | `#CC6677` | `#CC6677` |
| `mono` | `#C8D1D9` | `#C84B31` | `#D8DEE4` | `#1F6E6C` | `#8C96A0` | `#2F3E4E` | `#C84B31` | `#C84B31` |

The built-in role combinations are design choices. Journal names identify color families and imply no publisher endorsement. Use categorical hues for distinct components and ordered scales for measurements. Check contrast in grayscale at the final size, especially on shaded surfaces. Reinforce differences with shape or representation.

Design references include [Paul Tol](https://sronpersonalpages.nl/~pault/), [ColorBrewer](https://colorbrewer2.org/learnmore/schemes_full.html) and [Scientific colour maps](https://www.fabiocrameri.ch/colourmaps/).

## Element colors

All palettes share softened CPK colors: N `#406EC5`, O `#C1514D`, S `#DDB961`, F `#67B896`, Cl `#519160`, P `#CE884F`. Carbon takes the role color. `color by-element` applies them.

## Confidence

The pLDDT bands match the AlphaFold Database: above 90 `#0053D6`, 70 to 90 `#65CBF3`, 50 to 70 `#FFDB13`, 50 and below `#FF7D45`. V-Bio predictions store pLDDT on a 0 to 100 scale. `style confidence --scale 0-1` switches for files that use 0 to 1.

## Custom colors

```bash
python3 <skill>/scripts/pymol_ctl.py cmd "set_color lab_teal, [0.1, 0.55, 0.5]"
python3 <skill>/scripts/pymol_ctl.py color lab_teal "<object> and chain <chain>"
python3 <skill>/scripts/pymol_ctl.py color 0x1F6E6C "<object> and chain <chain>"
python3 <skill>/scripts/pymol_ctl.py color atlas_hotspot "<object>_interface"
```

Colors registered by a palette are named `<palette>_<role>` and `<palette>_chain_<n>`. They stay available after the `style` that registered them, so a custom selection can reuse a role color.
