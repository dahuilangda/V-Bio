# Mapping Command Builder to a job

The Skill generates the submission files. The client accepts one internal JSON manifest with `workflow`, `fields`, and `files`. Paths under `files` are relative to the manifest directory or absolute. Form names correspond to the Builder's `-F` entries. Put text, numbers, and booleans in `fields`. Put file paths in `files` without the Builder's leading `@`. For repeated `template_files`, use a JSON array. Encode JSON-valued form fields as JSON strings. The client supplies the authenticated project, route, and Prediction/Virtual Screening form workflow.

| Project workflow | Builder submission route | Inputs |
| --- | --- | --- |
| Prediction | `POST /predict` | `yaml_file`, optional `template_files` and `custom_ccd_molecules` |
| Virtual Screening | `POST /predict` | Builder-exported `yaml_file` and optional `compounds_file` when the Builder is set to file library mode |
| Affinity | `POST /api/boltz2score` | `protein_file` and the fields and uploads selected for the Builder mode |

Use the backend and priority the Builder shows. The alignment policy belongs to the document: `msa: empty` on a chain runs it single-sequence and goes with `msa_mode=none`; a chain without `msa` is aligned by the MSA server with the search chosen by `msa_mode`. A backend without MSA support sends `use_msa_server=false`. For Virtual Screening, use one library source, either inline in Builder YAML or via `compounds_file`.

The current Builder fixes the Virtual Screening method to its screening backend. Use the deployed Builder's value and target configuration. Prediction methods are selected separately.

For Affinity, carry over `mode`, `compute_ipsae`, `use_msa_server` and `msa_mode` as shown in Submit. Use the Builder output as the source of any mode-specific values, chain selections, pocket inputs and scoring flags. Dock mode uses a ligand SMILES with exactly one pocket definition: center coordinates, residue list, or reference ligand file. Existing-pose modes use a ligand file. Docking and pose evaluation are distinct requests even when the same project exposes both. Keep the user-selected project workflow fixed throughout the request.

## Method selection

Use the requested method or verified project settings when they fit the task. Otherwise select an engine from `capabilities`: its workflows, features and constraints must cover the workflow and every input the job carries. For complexes, ligands, templates, modified or cyclic chains, read the engine's entry instead of assuming support from its name. For Virtual Screening and Affinity, use the project's screening or scoring configuration. Set sequence alignment and priority for the selected method and task. If a decision cannot be made from available information, show it as pending and ask only if it affects the next action.

## Prediction input

Write the document by the [engine input contract](engine-inputs.md). Derive every custom residue with `residues` for the selected backend before it enters the draft and keep the returned definitions unchanged. Preserve the biological features the user requested; when the available information cannot establish support or a faithful representation, leave the affected setting pending.
