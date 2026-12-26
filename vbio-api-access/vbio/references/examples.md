# Examples

Minimal manifests for every workflow. Save one as `draft.json` next to its input files and run `submit draft.json --dry-run`. The client adds the project, the route and the Prediction field `workflow`.

File paths are relative to the manifest directory. Except for the design options object, fields are strings, numbers or booleans; a JSON-valued field such as `custom_ccd_molecules` is written as a JSON string.

## Peptide Design

Use a Peptide Design project. The target chain must match the uploaded YAML. The proposer, the mode and the scoring engine are chosen in [Peptide design](peptide-design.md). Both manifests carry the fields the Command Builder sends for the same design, so its curl command and a manifest are interchangeable.

ESM3 designs a head-to-tail macrocycle for permeability and solubility.

```json
{
  "workflow": "peptide_design",
  "fields": {
    "backend": "protenix2dock",
    "priority": "default",
    "use_msa_server": true,
    "msa_mode": "auto",
    "peptide_design_target_chain": "A",
    "peptide_design_options": {
      "peptideDesignMode": "cyclic",
      "peptideChirality": "l",
      "peptideProposerBackend": "esm3",
      "peptideScorerBackend": "protenix2dock",
      "peptideLengthMin": 6,
      "peptideLengthMax": 12,
      "peptideIterations": 6,
      "peptidePopulationSize": 16,
      "peptideEliteSize": 4,
      "peptideOralDelivery": true,
      "peptideSolubility": true
    }
  },
  "files": {"yaml_file": "target.yaml"}
}
```

For bicyclic design set `peptideDesignMode` to `bicyclic`, raise the minimum to 8 and provide `peptideSequenceMask` (e.g. `XXXXXXXXXXXX` for free positions) and either `peptidePocketResidues` in the numbering of the uploaded structure or `peptidePocketCenter`. Allow seven extra residues beyond the fixed seed. Cysteines at linker anchors are handled separately.

The two property switches are independent and default to false. With ESM3 they shape the proposals. With RFD4 they rank the candidates only.

For a fixed custom residue, set `peptideFixedModifications` to `[{"position":3,"ccd":"U123456"}]` and include the corresponding structure in `fields.custom_ccd_molecules`. Positions start at one and must fit the shortest peptide. Keep the residue out of `peptideResiduePool` to restrict it to that position. The CLI also accepts a saved web draft with an inline `custom` object on a fixed modification. It includes the structure once in `custom_ccd_molecules` and rejects conflicting structures.

For a reference, set `peptideUseInitialSequence` to true and provide `peptideInitialSequence`. The permeability profile maps the seed to A V L I F P, trims or pads it to the requested nominal length and can change pinned residues. Review substitutions with the user. The permeability index does not establish activity or oral bioavailability. Omit both flags for standard design.

RFD4 proposes rings against an uploaded target structure, and Protenix scores them. The Command Builder keeps `backend` on `rfd4` and names the scoring engine in `peptideScorerBackend`. The receptor is uploaded, so the MSA server is left out.

```json
{
  "workflow": "peptide_design",
  "fields": {
    "backend": "rfd4",
    "priority": "default",
    "use_msa_server": false,
    "msa_mode": "none",
    "peptide_design_target_chain": "A",
    "peptide_design_options": {
      "peptideDesignMode": "cyclic",
      "peptideChirality": "l",
      "peptideProposerBackend": "rfd4",
      "peptideScorerBackend": "protenix2dock",
      "peptideLengthMin": 16,
      "peptideLengthMax": 20,
      "peptideIterations": 6,
      "peptidePopulationSize": 16,
      "peptideEliteSize": 4,
      "peptideOralDelivery": true,
      "peptideSolubility": true
    }
  },
  "files": {"yaml_file": "target.yaml", "template_files": "target.pdb"}
}
```

RFD4 keeps non-natural residues and designs the standard ones itself. This cyclic peptide fixes a preset at position 3 and a custom residue at position 9, and runs at the single length 14:

```json
{
  "workflow": "peptide_design",
  "fields": {
    "backend": "rfd4",
    "use_msa_server": false,
    "peptide_design_target_chain": "A",
    "peptide_design_options": {
      "peptideDesignMode": "cyclic",
      "peptideProposerBackend": "rfd4",
      "peptideScorerBackend": "protenix2dock",
      "peptideLengthMin": 14,
      "peptideFixedModifications": [
        {"position": 3, "ccd": "MSE"},
        {"position": 9, "ccd": "CHA1",
         "custom": {"ccd": "CHA1", "smiles": "N[C@@H](CC1CCCCC1)C(=O)O", "baseResidue": "L"}}
      ]
    },
    "custom_ccd_molecules": [{"ccd": "CHA1", "smiles": "N[C@@H](CC1CCCCC1)C(=O)O", "baseResidue": "L"}]
  },
  "files": {"yaml_file": "target.yaml", "template_files": "target.pdb"}
}
```

`target.yaml`, as the Command Builder writes it when a template is configured. The first polymer chain of the upload carries the target sequence.

```yaml
version: 1
sequences:
  - protein:
      id: A
      sequence: MVLSPADKTNVKAAWGKVGAHAGEYGAEALERMFLSFPTTKTYFPHFDLSHGSAQVKGHGKKVADALTNAVAHVDMPMLSALSDLHAHKLRVDPVNFKLLSHCLLVTLAAHLPAEFTPAVHASLDKFLASVSTVLTSKYR
templates:
  - pdb: target.pdb
    chain_id: A
    template_id: A
```

## Prediction

`draft.json`

```json
{
  "workflow": "prediction",
  "fields": {"backend": "boltz"},
  "files": {"yaml_file": "input.yaml"}
}
```

`input.yaml`, a protein with a ligand

```yaml
version: 1
sequences:
  - protein:
      id: A
      sequence: MQIFVKTLTGKTITLEVEPSDTIENVKAKIQDKEGIPPDQQRLIFAGKQLEDGRTLSDYNIQKESTLHLVLRLRGG
  - ligand:
      id: L
      smiles: "CC(=O)Oc1ccccc1C(=O)O"
```

A single chain runs without a ligand entry. The same document with `msa: empty` on a chain runs that chain as a single sequence:

```yaml
version: 1
sequences:
  - protein:
      id: A
      sequence: MQIFVKTLTGKTITLEVEPSDTIENVKAKIQDKEGIPPDQQRLIFAGKQLEDGRTLSDYNIQKESTLHLVLRLRGG
      msa: empty
```

## Prediction with a cyclic chain and a custom residue

The residue is derived first, so its code and backbone come from the platform:

```bash
echo '[{"smiles": "N[C@@H](Cc1ccccc1)C(=O)O", "base_residue": "F"}]' > residues.json
python3 <skill>/scripts/vbio.py residues residues.json --backend boltz
```

`draft.json` carries the returned definition unchanged as a JSON string.

```json
{
  "workflow": "prediction",
  "fields": {
    "backend": "boltz",
    "custom_ccd_molecules": "[{\"ccd\": \"U6B44E61\", \"smiles\": \"N[C@@H](Cc1ccccc1)C(=O)O\", \"base_residue\": \"F\", \"kind\": \"residue\", \"backbone\": {\"n\": 0, \"ca\": 1, \"c\": 9, \"o\": 10, \"oxt\": 11}}]"
  },
  "files": {"yaml_file": "input.yaml"}
}
```

`input.yaml`, a ten-residue ring closed head to tail with one modified residue

```yaml
version: 1
sequences:
  - protein:
      id: A
      sequence: "GSGFSGSGSG"
      cyclic: true
      modifications:
        - {position: 4, ccd: "U6B44E61"}
```

Whether the engine takes a ring, and how it closes it, is reported by `capabilities` as `features.cyclic` and `cyclic_mode`.

## Virtual Screening

The target is a Prediction document without a ligand. The library is either a `compounds_file` or an inline list, never both.

`draft.json`

```json
{
  "workflow": "virtual_screening",
  "fields": {"backend": "<engine fixed by the Command Builder>"},
  "files": {"yaml_file": "target.yaml", "compounds_file": "library.smi"}
}
```

`target.yaml`

```yaml
version: 1
sequences:
  - protein:
      id: A
      sequence: MQIFVKTLTGKTITLEVEPSDTIENVKAKIQDKEGIPPDQQRLIFAGKQLEDGRTLSDYNIQKESTLHLVLRLRGG
```

`library.smi`, one `SMILES name` pair per line. A header row, a CSV or TSV file, and FASTA-style `>name` records are accepted too.

```text
CCO            ethanol
CC(=O)Oc1ccccc1C(=O)O  aspirin
```

## Docking

Docking appears as the `affinity` workflow.

Pocket-guided docking with `boltz`, with a box around the pocket centre

```json
{
  "workflow": "affinity",
  "fields": {
    "backend": "boltz",
    "mode": "dock",
    "ligand_smiles": "CC(=O)Oc1ccccc1C(=O)O",
    "center_x": 10.2,
    "center_y": 12.5,
    "center_z": -3.1,
    "size_x": 22,
    "size_y": 22,
    "size_z": 22
  },
  "files": {"protein_file": "protein.pdb"}
}
```

`boltz` takes exactly one pocket definition: the three centre coordinates with an optional box, `pocket_residues`, or a `pocket_ligand` file.

Blind docking with a Protenix engine, which searches the whole surface and takes no pocket field

```json
{
  "workflow": "affinity",
  "fields": {"backend": "protenix", "mode": "dock", "ligand_smiles": "CC(=O)Oc1ccccc1C(=O)O"},
  "files": {"protein_file": "protein.pdb"}
}
```

Scoring a pose that is already in the structure

```json
{
  "workflow": "affinity",
  "fields": {"backend": "boltz", "mode": "score"},
  "files": {"protein_file": "complex.pdb", "ligand_file": "ligand.sdf"}
}
```

`score` also takes the ligand as `ligand_smiles`. `pose`, `refine` and `interface` need a `ligand_file`.
