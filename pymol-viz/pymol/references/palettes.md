# Publication Color Palettes

Avoid default PyMOL rainbow chains and primary RGB (`red`, `green`, `blue`, `yellow`) that clip in CMYK print and fail color-vision accessibility checks. Define exact low-saturation RGB triplets with `set_color`.

## 1. Nature / NPG (`--palette nature`, default)

Balanced, low-glare tones modeled on Nature Portfolio figures.

| Role | Hex | PyMOL `set_color` RGB | Typical assignment |
| --- | --- | --- | --- |
| Deep Slate Blue | `#3C5488` | `[0.235, 0.329, 0.533]` | Chain A / primary domain |
| Teal | `#00A087` | `[0.000, 0.627, 0.529]` | Chain B / designed peptide |
| Coral Red | `#E64B35` | `[0.902, 0.294, 0.208]` | Ligand carbon / catalytic motif |
| Sky Cyan | `#4DBBD5` | `[0.302, 0.733, 0.835]` | Chain C / cofactor / nucleic strand |
| Warm Apricot | `#F39B7F` | `[0.953, 0.608, 0.498]` | Non-natural residue / mutation site |
| Muted Receptor Gray | `#C7D0D8` | `[0.780, 0.816, 0.847]` | Background receptor cartoon / surface |
| Pocket Side-Chain C | `#7F8F9F` | `[0.498, 0.561, 0.624]` | Interacting receptor residue carbons |

## 2. Cell Press (`--palette cell`)

Warm desaturated tones suited for multi-subunit assemblies and cryo-EM complexes.

- Mist Blue `#5B8DB8` · Terracotta `#D96B52` · Sage `#6BA38B` · Warm Ochre `#E0B05C` · Lilac `#9B7BB5` · Neutral Context `#CBD2D9`

## 3. Science (`--palette science`)

Crisp, slightly higher contrast for small single-column panels (55 mm).

- Cobalt `#2E6B9E` · Amber Orange `#E07A38` · Forest `#3D8B68` · Plum `#8C5383` · Gold `#D9AE38` · Neutral Context `#C8D1D9`

## 4. Okabe-Ito Colorblind-Safe (`--palette okabe-ito`)

Deuteranopia/protanopia-safe categorical palette recommended across Nature and eLife guidelines.

- Blue `#0072B2` · Orange `#E69F00` · Bluish Green `#009E73` · Vermilion `#D55E00` · Sky Blue `#56B4E9` · Reddish Purple `#CC79A7` · Yellow `#F0E442`

## 5. Monochrome Focus (`--palette monochrome`)

Ideal for inset mechanism zooms and medicinal-chemistry SAR comparisons:

- Entire protein context in neutral cool gray `#D0D7DE`; ligand or focal motif in Deep Teal `#1F6E6C` (or Rust `#C84B31` for a second analog).

## 6. Standard scientific scales

### AlphaFold / Boltz / Protenix pLDDT (4-band official standard)

Always inspect whether the structure stores pLDDT on `0–1` or `0–100`. Never publish an inverted crystallographic B-factor spectrum where high pLDDT appears red.

| Confidence | `0–100` | `0–1` | Hex | PyMOL RGB |
| --- | --- | --- | --- | --- |
| Very high | `> 90` | `> 0.90` | `#0053D6` | `[0.000, 0.325, 0.839]` |
| Confident | `70–90` | `0.70–0.90` | `#65CBF3` | `[0.396, 0.796, 0.953]` |
| Low | `50–70` | `0.50–0.70` | `#FFDB13` | `[1.000, 0.859, 0.075]` |
| Very low | `≤ 50` | `≤ 0.50` | `#FF7D45` | `[1.000, 0.490, 0.271]` |

### APBS electrostatic potential

- Negative `-5 kT/e`: `#C83E37` · Neutral `0 kT/e`: `#FFFFFF` · Positive `+5 kT/e`: `#2B5EA7`

### Softened CPK heteroatoms (on themed carbon backbones)

Keep nitrogen, oxygen, sulfur, halogens, and phosphorus recognizable without harsh neon saturation:

- `N`: `#305BC7` · `O`: `#D64545` · `S`: `#D9B338` · `F`: `#66C2A5` · `Cl`: `#2E9E5B` · `P`: `#E68A2E`

## Recommended biological pairings

| System | Context / Receptor | Focal element | Secondary accent |
| --- | --- | --- | --- |
| Protein + small molecule | Muted gray cartoon + `0.62` transparency | Coral `#E64B35` or Teal `#00A087` ligand | Pocket carbons `#7F8F9F`, H-bonds `#36495E` |
| Receptor + cyclic / designed peptide | Muted gray surface (`0.65` transparency) | Teal `#00A087` peptide cartoon + sticks | Non-natural residues Apricot `#F39B7F` |
| Antibody + antigen | Antigen Slate `#3C5488` | Heavy chain Teal `#00A087`, Light chain Sky `#4DBBD5` | CDR loops Coral `#E64B35` |
| Predicted vs. experimental / template | Reference Gray `#BEC7D0` (`0.35` transparency) | Predicted model Slate `#3C5488` | Ligand / active site Coral `#E64B35` |
| Protein + DNA / RNA | Protein Muted Gray or Slate `#3C5488` | Nucleic backbone Coral `#E64B35` / Amber `#E07A38` | Key binding side chains Teal `#00A087` |
