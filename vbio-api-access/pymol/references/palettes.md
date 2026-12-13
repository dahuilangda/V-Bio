# Palettes

Five palettes ship with `style --palette` and `color by-chain --palette`. Each defines muted receptor and pocket colors, an accent for the ligand and the peptide, a non-natural residue accent, a contact color, and a chain cycle.

## nature

| Role | Hex |
| --- | --- |
| Chain 1, slate blue | `#3C5488` |
| Chain 2, teal | `#00A087` |
| Chain 3, coral | `#E64B35` |
| Chain 4, sky | `#4DBBD5` |
| Chain 5, apricot | `#F39B7F` |
| Ligand carbon | `#E64B35` |
| Peptide | `#00A087` |
| Non-natural residue | `#F39B7F` |
| Receptor | `#C7D0D8` |
| Pocket side chain | `#7F8F9F` |
| Contacts | `#36495E` |

## cell

Mist blue `#5B8DB8`, terracotta `#D96B52`, sage `#6BA38B`, ochre `#E0B05C`, lilac `#9B7BB5`. Warmer, for multi-subunit complexes.

## science

Cobalt `#2E6B9E`, amber `#E07A38`, forest `#3D8B68`, plum `#8C5383`, gold `#D9AE38`. Higher contrast for small panels.

## okabe-ito

Blue `#0072B2`, orange `#E69F00`, bluish green `#009E73`, vermilion `#D55E00`, sky `#56B4E9`, reddish purple `#CC79A7`. Safe for deuteranopia and protanopia. Use it when a figure encodes meaning in chain colors.

## monochrome

Gray context `#C8D1D9`, teal `#1F6E6C`, rust `#C84B31`. For SAR series where only the ligand changes.

## Element colors

All palettes share softened CPK colors: N `#305BC7`, O `#D64545`, S `#D9B338`, F `#66C2A5`, Cl `#2E9E5B`, P `#E68A2E`. Carbon takes the role color. `color by-element` applies them.

## Confidence

The pLDDT bands match the AlphaFold Database: above 90 `#0053D6`, 70 to 90 `#65CBF3`, 50 to 70 `#FFDB13`, 50 and below `#FF7D45`. V-Bio predictions store pLDDT on a 0 to 100 scale. `style plddt --scale 0-1` switches for files that use 0 to 1.

## Pairings

| System | Context | Focus | Accent |
| --- | --- | --- | --- |
| Protein and small molecule | Muted receptor, 62 percent transparent | Ligand in coral | Pocket carbons gray-blue |
| Receptor and designed peptide | Muted receptor surface, 65 percent transparent | Peptide in teal | Non-natural residues apricot |
| Antibody and antigen | Antigen slate | Heavy chain teal, light chain sky | CDR loops coral |
| Prediction against template | Template gray, 35 percent transparent | Model slate | Ligand coral |
| Protein and nucleic acid | Protein muted or slate | Nucleic chain coral | Binding side chains teal |

## Custom colors

```bash
python3 <skill>/scripts/pymol_ctl.py cmd "set_color lab_teal, [0.1, 0.55, 0.5]"
python3 <skill>/scripts/pymol_ctl.py color lab_teal "pred and chain B"
python3 <skill>/scripts/pymol_ctl.py color 0x1F6E6C "pred and chain B"
```
