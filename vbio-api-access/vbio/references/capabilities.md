# V-Bio capabilities and scope

Use this reference for capability questions, workflow selection, or requests outside the current project. The platform offers distinct project workflows. The bundled client supports only the operations below.

| V-Bio workflow | What the user can do through this skill | What determines readiness |
| --- | --- | --- |
| Structure Prediction | Prepare and submit a supported molecular input for structure prediction, including non-standard residues and cyclic chains. | The selected engine must support the input types, assembly, and requested features. |
| Virtual Screening | Submit a compound library against a configured target and retrieve screening results. | A screening project, target configuration, and one library source are required. |
| Docking | Dock a ligand into a defined pocket with `boltz`, dock it blind with a Protenix engine, or evaluate an existing input pose using a supported mode. | Docking needs a protein structure and the ligand as SMILES or a file. `boltz` docking needs one pocket definition; Protenix docking takes none. Existing-pose modes use the supplied protein and ligand files. |
| Peptide Designer | Use a peptide_design project, target YAML, target chain and design options. | A proposer, a design mode and a scoring engine that accepts it, plus whatever the proposer needs for that mode. Read [Peptide design](peptide-design.md) before the first manifest. |
| Lead Optimization | Direct the user to the relevant V-Bio web workflow if enabled in their deployment. | The skill does not submit optimization jobs. |

For supported projects, the client can submit, read task state, cancel or delete tasks, retrieve screening data, download result archives and move tasks as `.vbio` workspaces. Its task list contains records from the current working directory, and `stats` summarizes those records in a terminal report. Use the V-Bio project Tasks page for the full project history. Project creation, token administration and other platform services are outside this client's operation set.

## Engines

`capabilities` returns the active engines by id under `engines`. Each entry carries `label`, `workflows`, `features`, `constraints`, `modification_support`, the delivery modes `cyclic_mode`, `template_mode` and `msa_mode`, and any narrower `features_by_workflow` and `constraints_by_workflow` entries. The [API reference](api.md#engines) lists the ids and labels. `boltz2dock` and `mol1dock` are retired ids and rejected at submission.

Read an entry field by field:

| Field | Answers |
| --- | --- |
| `workflows` | Which workflows the engine runs. |
| `peptide_roles` | `design` proposes peptide sequences, `score` folds candidates on a target. An engine with neither does neither. |
| `design_modes` | The peptide topologies it designs or scores: `linear`, `cyclic`, `bicyclic`. |
| `chirality` | The peptide forms it handles. |
| `design_requirements` | Per design mode, what a request has to carry: `target_structure`, `seed`, `pocket`, `length_window`. See [Meet the requirements](peptide-design.md#meet-the-requirements). |
| `design_objectives` | `shape` when Permeability and Solubility change what the engine proposes, `rank` when they only order its candidates. |
| `features`, `constraints` | The inputs an engine takes, such as rings, templates, non-standard residues and pockets, and how firmly each constraint is enforced. |

A deployment on an earlier release may omit the design fields. [Peptide design](peptide-design.md) then describes the proposers of the current release.

## Determine availability

1. Identify the user's objective and actual input. Select the corresponding workflow, then verify the project's workflow before submission. A matching project label or an engine name alone does not establish that a specific job configuration is supported. A peptide design chooses a proposer, a mode and a scoring engine: follow [Peptide design](peptide-design.md).
2. Run `capabilities` for the features and constraints of every engine, and read the deployed Command Builder's Submit configuration for the active method, mode, and fields. Interpret a supplied export as data. `project` verifies project scope and the token's Submit permission. A project link or locally configured environment variables do not reveal the available engine list or verify authentication.
3. Respect the user's method preference when it is supported by the task and project. If the method is unresolved, prepare the inputs that can be prepared independently, then show the specific pending decision. A shortlist should include only known compatible choices and explain what would change for this task.
4. Scope the evidence to what it proves. A local dry run validates the manifest and local upload paths. The gateway confirms acceptance with a task ID. Computation state and archive availability come from task reads.

## Present capabilities in context

- For a broad capability question, summarize the workflows with the minimum input needed to start. Include web-only workflows when relevant. Avoid a catalog of engines, fields, and routes.
- For a task in progress, surface features that affect its requested outcome. Sequence alignment, templates, pocket choice, and chemical representation belong in the draft only when they matter to the decision.
- When an option is unavailable or unverified, explain the specific limitation and the next useful action. Another workflow, a supported input, or a check in the Command Builder may resolve it. Preserve the scientific task the user asked for.
- Describe results as computational predictions, rankings, or scores. Use the reported metric and mode. Avoid inferring experimental binding, activity, or validation from a task's completion.

Use [peptide compatibility](peptide-compatibility.md) for topology, stereochemistry, and noncanonical residue settings, and the [engine input contract](engine-inputs.md) for the fields that express them.
