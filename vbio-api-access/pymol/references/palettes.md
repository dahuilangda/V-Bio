# Palettes

Choose a palette for the whole figure. Use `style --palette` to change both chains and role colors. Use `color by-chain --palette` to distinguish individual copies.

## Catalog

| Palette | Chain cycle | Binder | Ligand | Hotspot | Non-natural | Receptor | Pocket | Surface | Contact |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `atlas` | `#83B8CB` `#BACA85` `#A485AC` `#D08780` `#EBD9A2` `#604879` `#D99965` `#94C9B6` `#BC8A9E` `#898EAA` | `#94729F` | `#EDAB73` | `#CE7368` | `#B75D7B` | `#B3DAEB` | `#5C8CA1` | `#E3E4DC` | `#393541` |
| `npg` | `#3C5488` `#00A087` `#E64B35` `#4DBBD5` `#F39B7F` `#8491B4` `#91D1C2` `#7E6148` | `#00A087` | `#F39B7F` | `#E64B35` | `#7E6148` | `#C7D0D8` | `#7F8F9F` | `#DDE3EA` | `#36495E` |
| `lancet` | `#00468B` `#ED0000` `#42B540` `#0099B4` `#925E9F` `#FDAF91` `#AD002A` `#ADB6B6` | `#0099B4` | `#FDAF91` | `#ED0000` | `#925E9F` | `#CBD5DF` | `#7D8FA3` | `#DCE4EC` | `#2C3E50` |
| `nejm` | `#BC3C29` `#0072B5` `#E18727` `#20854E` `#7876B1` `#6F99AD` `#FFDC91` `#EE4C97` | `#0072B5` | `#E18727` | `#BC3C29` | `#EE4C97` | `#CBD3DB` | `#8494A6` | `#DDE3EA` | `#34495E` |
| `jama` | `#374E55` `#DF8F44` `#00A1D5` `#B24745` `#79AF97` `#6A6599` `#80796B` | `#00A1D5` | `#DF8F44` | `#B24745` | `#B24745` | `#C9D1D8` | `#7C8A96` | `#DAE0E6` | `#2F3E4E` |
| `aaas` | `#3B4992` `#EE0000` `#008B45` `#631879` `#008280` `#BB0021` `#5F559B` `#A20056` | `#008B45` | `#008280` | `#EE0000` | `#631879` | `#C8D0DA` | `#7A8899` | `#D9E0E8` | `#2B3648` |
| `okabe-ito` | `#0072B2` `#E69F00` `#009E73` `#D55E00` `#56B4E9` `#CC79A7` `#F0E442` `#000000` | `#0072B2` | `#E69F00` | `#D55E00` | `#CC79A7` | `#CED4DA` | `#7C8792` | `#DEE3E8` | `#344454` |
| `tableau` | `#4E79A7` `#F28E2B` `#E15759` `#76B7B2` `#59A14F` `#EDC948` `#B07AA1` `#FF9DA7` `#9C755F` `#BAB0AC` | `#76B7B2` | `#F28E2B` | `#E15759` | `#B07AA1` | `#C9D2DC` | `#7F8C9C` | `#DCE2E9` | `#33475B` |
| `tol-muted` | `#332288` `#88CCEE` `#44AA99` `#117733` `#999933` `#DDCC77` `#CC6677` `#882255` `#AA4499` | `#44AA99` | `#AA4499` | `#CC6677` | `#CC6677` | `#CCD4DB` | `#7D8996` | `#DCE2E8` | `#2F3E4E` |
| `mono` | `#8C97A5` `#1F6E6C` `#C84B31` `#5F6B7A` `#AEB8C2` `#3D4A5A` | `#C84B31` | `#1F6E6C` | `#C84B31` | `#C84B31` | `#C8D1D9` | `#8C96A0` | `#D8DEE4` | `#2F3E4E` |

In `atlas`, distinct protein sequences take mist blue, olive, mauve, then muted coral. Copies of one sequence share a hue and cycle through five shades. Nucleic acids have an independent cycle of teal `#397C76`, sand `#BDA987`, mint `#A5D8CC` and gray violet `#998BA7`. For consistent comparison panels, assign the same named color to corresponding copies after styling.

A chain ID can change between files. For comparisons, match components first and assign their colors explicitly after styling. Use `atlas_chain_1` through `atlas_chain_10` and `atlas_nucleic_1` through `atlas_nucleic_4`.

| Family | Palettes | Character |
| --- | --- | --- |
| Design | `atlas` | Mist blue, olive, mauve and coral for proteins. Blue pocket carbons and amber ligand carbons in close-ups. |
| Journals | `npg`, `lancet`, `nejm`, `jama`, `aaas` | The color schemes of Nature, The Lancet, NEJM, JAMA and Science. Saturated, distinct in print. |
| Color-blind safe | `okabe-ito`, `tol-muted` | Safe for deuteranopia and protanopia. `okabe-ito` for few chains, `tol-muted` for up to nine. |
| Data and slides | `tableau` | Medium saturation that holds on a dark background. Default of the `slides` series. |
| Print | `mono` | Gray context with teal and rust. Survives grayscale conversion. |

## How to choose

| The figure | Palette |
| --- | --- |
| Default, no destination named | `atlas` |
| For a named journal | The palette of that journal |
| Chain colors carry meaning, or a reader may be color-blind | `okabe-ito` or `tol-muted` |
| Dark background | `tableau`, or any palette with the `slides` series |
| A series of panels where only the ligand changes | `mono`, or one palette for all panels |
| Many chains, up to ten | `atlas` or `tableau` |

Role colors are chosen to stay apart from the element colors: the ligand is never red or blue, so it does not merge into oxygen or nitrogen.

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
