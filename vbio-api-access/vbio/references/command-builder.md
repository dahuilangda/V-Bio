# Mapping Command Builder to a job

The Command Builder produces the same fields that the manifest carries. The manifest is one JSON object with `workflow`, `fields`, and `files`. [Examples](examples.md) holds a minimal manifest for every workflow.

- `workflow` is `prediction`, `peptide_design`, `virtual_screening` or `affinity`. The last is the Docking workflow; `affinity` is its API name.
- `fields` holds text, numbers and booleans under the form field names. Supply `peptide_design_options` as a JSON object. Encode other JSON-valued fields as JSON strings. `backend` is required in every workflow.
- `files` holds paths, relative to the manifest directory or absolute, without the Command Builder's leading `@`. Use a JSON array for repeated `template_files`.

The client adds the project, the route and the Prediction form field `workflow`. It rejects a key outside the lists below before any network call. The platform accepts a few further form fields, such as `notify_email`, `properties` and `template_meta`; a manifest that needs one of them is sent with the Command Builder's `curl` command instead.

| Workflow | Route | Required | Optional |
| --- | --- | --- | --- |
| Prediction | `POST /predict` | `yaml_file` | `template_files`, `custom_ccd_molecules`, `low_vram`, `seed`, [`protenix2dock_mode`](engine-inputs.md#scaffold-prediction) |
| Peptide Design | `POST /predict` | `yaml_file`, `peptide_design_target_chain`, `peptide_design_options` | `template_files`, `custom_ccd_molecules` |
| Virtual Screening | `POST /predict` | `yaml_file` | `template_files`, `compounds_file` |
| Docking | `POST /api/boltz2score` | `protein_file` | `ligand_file`, `pocket_ligand`, and the mode fields below |

Besides `backend`, every workflow accepts `priority`, `task_name`, `task_summary`, `use_msa_server` and `msa_mode` in `fields`.

## Prediction and Virtual Screening

Write the document by the [engine input contract](engine-inputs.md). Derive every custom residue with `residues` for the selected engine, and keep the returned definitions unchanged.

The Command Builder fixes the Virtual Screening engine to the project's screening configuration. Use its value. For Prediction, select the engine as described below.

Alignment is part of the document: `msa: empty` on a chain runs it single-sequence, and a chain without `msa` is aligned by the MSA server with the search that `msa_mode` selects. An engine without MSA support sends `use_msa_server=false`.

Virtual Screening takes one compound library: inline in the document, or `compounds_file` when the Command Builder is in file library mode.

## Peptide Design

The Command Builder sends `backend` with the scoring engine, or with `rfd4` when the design strategy is RFD4, and `peptide_design_options` with `peptideDesignMode`, `peptideChirality`, `peptideProposerBackend` and `peptideScorerBackend`. A target structure goes in `template_files` and is declared in the document's `templates` list. [Peptide design](peptide-design.md) describes the choices, and [Examples](examples.md#peptide-design) carries manifests with exactly these fields.

## Docking

`mode` is one of `score`, `pose`, `refine`, `interface` or `dock`.

- `dock` places a ligand given as `ligand_smiles` and rejects `ligand_file`. With `backend` `boltz` it needs exactly one pocket definition: `center_x`, `center_y` and `center_z` together, optionally with a positive `size_x`, `size_y` and `size_z` box; or `pocket_residues`; or a `pocket_ligand` file. With `backend` `protenix` it is blind and takes no pocket field.
- `score`, `pose`, `refine` and `interface` evaluate a structure that already contains the ligand. `score` takes the ligand as `ligand_smiles` or a `ligand_file`; the other three need `ligand_file`.

The client checks these rules before any network call, with the same outcome as the platform. Take chain selections, pocket inputs and scoring flags from the Command Builder output for the selected mode. Docking and pose evaluation are separate requests, even when one project offers both.

## Engine selection

Use the engine the user asked for, or the project's configured engine. Otherwise select one from `capabilities` whose workflows, features and constraints cover the workflow and every input in the job. Read the engine's entry for complexes, ligands, templates, modified residues and cyclic chains instead of inferring support from its name. For Docking, use the `backend` the Command Builder shows for the selected mode, because engine `workflows` do not list `affinity`. When the information at hand cannot settle a choice, leave that setting pending in the draft and ask only if it blocks the next action.

### Non-natural residues in permeability design

Use `fields.custom_ccd_molecules` as a JSON array of residue objects with CCD, SMILES and, when necessary, backbone atom indices. In `peptide_design_options`, select these codes through `peptideResiduePool` using kind `custom` or select built-in codes using kind `preset`. Set `peptideFixedModifications` to a list of objects with `position` (one-based) and `ccd`. Positions must exist at all requested lengths and avoid linker anchors. A fixed custom residue keeps its full CCD code through scoring and refinement. The `peptideNonNaturalMin` and `peptideNonNaturalMax` range governs additional substitutions only. Use zero for both to keep only the fixed modifications. The model proposes a standard base sequence. Structure scoring uses the modified product. Terminal-only residues and unsupported backbones cannot be used.

The same fields apply with RFD4 as the proposer: any preset or custom residue in `peptideFixedModifications` is kept at its position in linear, cyclic and bicyclic design, and RFD4 designs the standard residues around it.
