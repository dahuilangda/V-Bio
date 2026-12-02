# Engine inputs

The contract every structure engine accepts through API Access. The Command Builder produces the same fields and the manifest maps them one to one. The platform validates the whole input when the job is submitted: anything the engine cannot use is rejected with HTTP 400, a `backend` field and the reason, and no task is created.

## Document

A Prediction input is a YAML document with `version: 1` and a `sequences` list. Each list item holds exactly one entity under one key: `protein`, `dna`, `rna`, `ligand` or `ion`.

- `id` is the chain label other fields refer to; every entity needs one and each label is used once. A list of labels requests identical copies, one per label. An engine may restrict the form of a label, stated in `capabilities` as `chain_id_requirement`; a label that breaks it is rejected at submission.
- A protein, DNA or RNA entity carries a `sequence`. Protein sequences use the one-letter codes of the twenty standard residues; every other residue is expressed as a modification, never as a non-standard letter.
- A ligand carries either `smiles` or `ccd`, never both. An ion carries its element symbol as `ccd`.
- Any other entity key, an empty list or an item that holds more than one entity is rejected when the document is parsed.
- Optional top-level keys are `constraints` and `properties`. Form fields carry what the document cannot: `custom_ccd_molecules`, `template_files` with `template_meta`.

## Non-standard residues

A modification replaces the residue at one position of a chain with a chemical component.

- `modifications` is a list of `{position, ccd}` under the protein entity. Positions are one-based and must fall inside the chain. A position carries at most one modification; combined changes to one residue belong in one component.
- `ccd` names a component the engine can resolve: a standard CCD code, a platform preset, or a custom residue defined in `custom_ccd_molecules`.

A custom residue is a SMILES definition:

| Field | Meaning |
| --- | --- |
| `ccd` | The code modifications refer to. Unique within the job; letters, digits, `-` and `_`. |
| `smiles` | The complete residue with a free amino group and a terminal carboxyl group. |
| `base_residue` | Required for a chain member: the one-letter code of the standard residue it replaces, normally the sequence letter at its position. |
| `kind` | `residue` for a chain member, `ligand` for a free molecule. |
| `backbone` | Atom slots `n`, `ca`, `c`, `o`, `oxt`. Detected when omitted; supply it only when the user identifies the backbone atoms. |
| `cTerminalAmidated` | The residue ends in an amide instead of a carboxyl. Valid only at the last position of a linear chain. |
| `label` | Display name in V-Bio. |

Compose definitions with `residues`: it assigns the code when omitted, detects the backbone, validates every definition for the selected engine and returns the definitions for `custom_ccd_molecules`. Use the returned objects unchanged; a modification must reference the code of a definition shipped in the same job.

Rules that hold for every engine:

- A chain member needs a peptide-linkable nitrogen and a terminal carboxyl group. Stereochemistry is what the SMILES states.
- A component used in several chains is defined once.
- V-Bio shows a custom residue as a custom residue with its SMILES, so the user can review or redraw it in the web editor after an API submission.

## Chain topology

`cyclic: true` on a protein entity closes the chain head to tail: the amino nitrogen of the first residue bonds to the carbonyl carbon of the last. The chain needs at least two residues and no amidated residue. Only protein chains can be closed.

Each engine closes the ring its own way; `capabilities` reports the mechanism as `cyclic_mode`:

| Mode | What the platform does | Consequence for the input |
| --- | --- | --- |
| `native` | Passes the flag to the engine. | None. |
| `bond` | Adds the closure bond as a covalent constraint. | None. |
| `molecule` | Assembles the whole ring into one complete molecule for the engine. | Every residue must be a standard residue, a custom SMILES residue or a platform preset. The ring chain cannot take another covalent bond. |

An engine whose `features.cyclic` is false rejects a cyclic chain at submission.

Other covalent links are `constraints` entries of the form `bond: {atom1: [chain, residue, atom], atom2: [chain, residue, atom]}`, for links that are not the chain backbone: side chains, linkers, a ligand to a protein. `capabilities` lists the constraint types each engine accepts and how firmly each is enforced.

## Pocket constraints

A `pocket` entry tells the engine where a binder belongs: `binder` names the chain it applies to, `contacts` the `[chain, residue]` pairs the binder has to reach and `max_distance` how far, in Å, the binder may sit from each of them (8 when omitted, 4.5 at the least). One prediction takes one pocket. The residues must lie on protein chains other than the binder.

## Structural templates

A template is an uploaded structure whose coordinates guide the engine for the chains it names.

| Field | Meaning |
| --- | --- |
| `template_files` | The structure files, one upload each, in PDB or mmCIF. |
| `template_meta` | JSON list with one entry per file: `file_name`, `format` (`pdb` or `cif`), `template_chain_id` (the chain used; the first protein chain when omitted) and `target_chain_ids` (the document chains it applies to). |

- `capabilities` reports whether an engine takes templates as `features.template`, and how the platform delivers one as `template_mode`: `document` writes it into the engine input, `payload` hands the engine the mmCIF with its residue mapping, `none` rejects it at submission. A supplied template is never filtered by the engine.
- An engine may narrow its abilities for one workflow: read `features_by_workflow` and `constraints_by_workflow` for the workflow you submit, not the top-level `features` and `constraints`.
- One template entry carries one protein chain. A structure with several chains needs one entry per chain used.
- Every target chain must be a protein chain of the document. A target without a sequence receives the template sequence; otherwise the template is aligned to the target.
- A file that cannot be read, carries no protein chain or names an unknown chain is rejected. Nothing is dropped without an error.

## Scaffold prediction

In the `prediction` workflow `protenix2dock` generates one binder chain against the other protein chains and holds the receptors at a structure it trusts. With `template_files` every templated protein chain is held at the uploaded coordinates and the one chain without a template is generated from noise around it. This keeps a receptor in the uploaded conformation instead of relaxing it towards the model's prior.

- With templates: exactly one protein chain has no template; it is the binder. One template entry carries one receptor chain, receptor templates come from one file with a distinct `template_chain_id` per chain, and a receptor sequence must match its template chain residue by residue. A modified receptor residue keeps the template coordinates of the atoms it shares and takes the rest from the component's reference geometry.
- Without templates: a stock `protenix` prediction of the whole complex runs first, its best sample becomes the receptor structure, and `protenix2dock` then regenerates the binder against it. The binder is the chain named by the `pocket` constraint, so a submission without templates needs one. Every sample of that first prediction is kept under `protenix2dock/scaffold/` in the archive.
- Chain ids are single letters or digits and each protein chain is declared on its own; only protein chains are accepted.
- `modifications`, `custom_ccd_molecules`, `cyclic`, covalent bonds and pocket constraints are accepted as in every Protenix job.
- The archive follows the `protenix/output/` layout; coordinates are centred on the receptor centroid with its orientation preserved.

## Sequence alignment

Every protein chain declares its own policy with `msa`. No engine performs its own database search.

- A chain without `msa` is aligned by the platform's MSA server. Such a job needs a configured server; `msa_mode` selects the search (`uniref`, `env`, `auto`).
- `msa: empty` runs the chain as a single sequence. It is the only way to request one, and short peptides are usually run this way.
- An `msa` path names a precomputed A3M file on the server and is used as is; a file that does not exist is rejected.
- Every chain keeps its own policy: an alignment is fetched only for chains without one. The policy is the same for every engine; `msa_mode` in `capabilities` only tells whether an engine reads the alignment from its input document or receives the file (`document`, `payload`).
- Engines with `features.msa` false run single-sequence whatever the document declares.

## Affinity

`properties` with an `affinity` entry asks for a binding prediction of one ligand chain. `capabilities` reports how an engine handles it as `features.affinity`: `native` means the engine scores it itself, `postprocess` means the platform scores the predicted structure with a second model, `none` means the engine does not take the request.

## Results of modified chains

Residue-level confidence is reported for every chain as submitted. A chain the platform completed into one molecule comes back as a single entity in the structure; its per-residue confidence is the mean over the atoms of each residue, and the closed ring is visible in the structure.
