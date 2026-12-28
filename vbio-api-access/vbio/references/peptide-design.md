# Peptide design

A peptide design task has three independent choices. Settle them in this order, because each narrows the next.

1. **Proposer**: the engine that invents sequences, `peptideProposerBackend`.
2. **Mode**: `peptideDesignMode`, the topology of the peptide. It is `linear` when omitted.
3. **Scoring engine**: the engine that folds each candidate on the target. It is `backend`, or `peptideScorerBackend` when `backend` is `rfd4`.

Two optional objectives, Permeability (`peptideOralDelivery`) and Solubility (`peptideSolubility`), order the finished candidates. Both default to false.

## Choose the proposer

Run `capabilities` and read the engines whose `peptide_roles` holds `design`: `design_modes` lists the topologies, `chirality` the forms, `design_requirements` what each mode needs from the request, and `design_objectives` whether the objectives shape the proposals (`shape`) or only rank them (`rank`). The table describes the proposers of the current release, for a deployment that returns no such fields.

| | ESM3 + RL (`esm3`, default) | RFD4-Proteina (`rfd4`) |
| --- | --- | --- |
| Designs | linear, cyclic and bicyclic, L and D | linear, cyclic and bicyclic, L only |
| How it works | proposes, scores, then learns from the best candidates over `peptideIterations` generations | one pass against the uploaded target structure, no learning |
| Scoring tasks | one per candidate: `peptideIterations × peptidePopulationSize`, 192 at defaults | one per candidate: `peptidePopulationSize`, 16 at defaults |
| Needs | the target sequence; for bicyclic a seed and a pocket | the target structure in every mode; for bicyclic also a seed and a pocket |
| Reference sequence | seeds the first generation | ignored |
| Length | `peptideLengthMin` and `peptideLengthMax`, or `peptideBinderLength` | linear and cyclic: 12–22 by default, set by the operator; `peptideLengthMin` fixes the length once a residue is pinned; bicyclic: the length options |
| Pinned residues, residue pool | `peptideSequenceMask`, `peptideFixedModifications`, `peptideResiduePool` | `peptideFixedModifications` in every mode and `peptideSequenceMask` in bicyclic design; `peptideResiduePool` is not read |
| Non-natural residues | `peptideResiduePool` with `peptideFixedModifications` | any preset or custom residue, fixed at its position with `peptideFixedModifications` in every mode; `peptideNcaaCcds` also places one at the head of the second ring of a bicyclic design |
| Pocket | Optional for linear and cyclic design. Required for bicyclic design. | Required for bicyclic design. In linear and cyclic design it guides placement of fixed residues. |
| Permeability and Solubility | shape the proposals and rank the candidates | rank only |

Choose ESM3 when the request starts from a sequence, a reference peptide, a D-peptide, a residue to sample from a pool or a permeability recipe. Choose RFD4 when the request starts from a target structure and asks for binders against it in one pass; either proposer keeps a residue fixed at a position. When the user names an engine, use it and state what the request asks of it that it ignores.

## Choose the mode and the scoring engine

| Mode | Peptide | Needs | Scoring engines |
| --- | --- | --- | --- |
| `linear` | an open chain | nothing beyond the target | `protenix2dock`, `mol1`, `alphafold3`, `esmfold2`, `protenix` |
| `cyclic` | a head-to-tail ring, closed by a covalent constraint while scoring | nothing beyond the target | `protenix2dock`, `protenix` |
| `bicyclic` | three Cys anchors joined by one three-arm linker, which form two rings | seed, pocket, length window | `protenix2dock`, `protenix` |

A ring needs a Protenix engine, and so does a D-peptide: another scoring engine is refused.

`rfd4` proposes and never scores. `backend: rfd4` without `peptideProposerBackend: rfd4` is rejected. The Command Builder keeps `backend: rfd4` and names the scoring engine in `peptideScorerBackend`. A manifest may instead put the scoring engine in `backend` and leave `peptideScorerBackend` out. Without either, Protenix scores.

## D-peptide docking

Use ESM3 with `backend` set to `protenix2dock` and `peptideChirality` set to `d`. Supply the original L receptor. If provided, the initial D-peptide pose must share its coordinate frame.

| `peptideDockingMode` | Receptor | Peptide |
| --- | --- | --- |
| `fixed` (default) | Mirrored and pinned during diffusion | L in mirror space |
| `d_target_template` | Mirrored, with internal pair features restored at each Pairformer block and coordinates fixed during diffusion | L in mirror space |
| `induced_fit` | Native template with fixed backbone and flexible local side chains | D in the original frame |

Omit the initial peptide structure to sample from noise. A supplied pose selects local refinement.

For linear and cyclic design, both template modes search the whole receptor by default. Set `peptidePocketResidues` or `peptidePocketCenter` to guide sampling. Bicyclic design requires a pocket and a sequence mask.

In `d_target_template`, each Pairformer block restores receptor pairs while both chains exchange information. Blind docking corrects receptor handedness mismatches by rotating and translating the peptide. For 8–40 free representative atoms, confident cross-chain distances guide early sampling unless you supply a pocket or starting pose. Candidates must pass chirality, fixed-coordinate and distance checks before ranking.

All modes return an L receptor and a D peptide. The template modes are experimental. Check the interface and pose across seeds.

## Meet the requirements

| Requirement | In the manifest |
| --- | --- |
| `target_structure` | the structure in `files.template_files`, and a `templates` entry in the YAML that names the upload and its target chain |
| `seed` | `peptideSequenceMask` in `peptide_design_options` |
| `pocket` | `peptidePocketResidues` in the numbering of the uploaded structure, such as `"A:41,D:92"`, or `peptidePocketCenter` as `x,y,z` |
| `length_window` | `peptideLengthMin` and `peptideLengthMax` |

For ESM3 a seed is a one-letter sequence with `X` for free positions. For RFD4 it is the residues of the first ring, between the first two Cys anchors: standard one-letter codes without `C` and without `X`, because the platform places the three Cys anchors. RFD4 keeps these letters and designs the second ring. The total length leaves at least seven residues beyond the seed.

`peptideBicyclicLinkerCcd` names the three-arm linker. Leave it out and the proposer decides: RFD4 closes with `ZBR`, ESM3 with `SEZ`. A linker the proposer cannot close is refused at submission, so RFD4 accepts `ZBR` only. A linker only Protenix can score, such as `SEZ` and `29N`, cannot be checked by another engine.

The target structure of RFD4 has the target as its first polymer chain, with exactly as many residues as the target sequence in the YAML and no gaps in the numbering. A PDB or an mmCIF is accepted. Ligands, waters and alternative conformations are dropped. Without an experimental structure, predict the target first and upload the predicted receptor.

Because the scorer holds an uploaded receptor at its coordinates, the alignment adds little to such a design. Send `use_msa_server: false`, which keeps every stage of the task clear of the MSA server.

Pocket residues given as chain and number name the uploaded structure and need it to be translated, with ESM3 too. Plain numbers count along the sequence in the YAML.

## Set the objectives

| Objective | Option | Applies to | Effect |
| --- | --- | --- | --- |
| Permeability | `peptideOralDelivery` | cyclic and bicyclic L-peptides | ranks by `permeability_score`. With ESM3 it also shapes the proposals: the residues A V L I F P and a length of 6–12, or 8–12 for bicyclic |
| Solubility | `peptideSolubility` | cyclic and bicyclic peptides | ranks by measured solubility where the pool has it, else by the carbon-to-polar ratio |

The two switches are independent. With either selected, binding and the selected properties form the Pareto objectives and `pareto_rank = 1` marks the first front. Read the values in [result fields](task-follow-up.md#peptide-candidate-properties).

A linear peptide cannot be ranked for either property, because both indices are defined for rings. When the user wants a permeable or soluble linear peptide, offer a ring and say why.

With RFD4 the objectives never change what is proposed. An RFD4 ring is generated for binding and then ranked, so its residues and length stay those of the proposer. When the user wants residues chosen for permeability, ESM3 is the proposer.

A reference sequence for ESM3 permeability design, `peptideUseInitialSequence` with `peptideInitialSequence`, is carried into the profile alphabet: other residues are replaced by A, V, L or F, and the sequence is padded or trimmed to the length. Show the user what the reference becomes before submitting.

## Decide from the user's words

| The user asks for | Proposer | Mode | Add |
| --- | --- | --- | --- |
| "Design a peptide against this target" | ESM3 | linear | nothing else, and confirm the expected length |
| "Use RFD4", or "binders from this structure in one pass" | RFD4 | linear | the target structure |
| "Make it a ring" | either | cyclic | |
| "Bicyclic around this motif, at this pocket" | either | bicyclic | seed, pocket, length window |
| "With permeability" or "with solubility" | either | cyclic or bicyclic | the objective |
| "Permeable, 6 to 12 residues, designed for it" | ESM3 | cyclic or bicyclic | `peptideOralDelivery`, and a reference when the user brings one |
| "Start from this peptide sequence" | ESM3 | any | `peptideUseInitialSequence` and `peptideInitialSequence`, and the note that RFD4 ignores a reference |
| "A D-peptide" | ESM3 | any | `peptideChirality: "d"` and `backend: protenix2dock` |
| "Does this peptide bind?", "which engine suits this peptide" | none | | [evaluate the peptide](#evaluate-a-peptide-that-already-exists) |

When a request needs what the chosen engine ignores, keep the engine the user named and show the gap in the draft, or offer the alternative as a second draft. Do not switch engines without saying so.

## Evaluate a peptide that already exists

A sequence the user brings is an input to Prediction. Design rebuilds around a reference at most: ESM3 seeds from it, RFD4 does not read it.

1. Write a Prediction document with the target as one protein chain and the peptide as another, `msa: empty` on the peptide. See [Prediction](examples.md#prediction).
2. Submit one task per engine. For `protenix2dock`, supply a receptor template or identify the peptide chain with `properties[].binder`. Add a [pocket constraint](engine-inputs.md#scaffold-prediction) only if the site is known.
3. Compare the top sample of each task: the chain-pair ipTM, ipSAE, and where the peptide sits on the target. A peptide that drifts with a low interface confidence in most engines is not a predicted binder.
4. To design at a site that several engines agree on, use it as `peptidePocketResidues` for bicyclic design.

Report the outcome as a prediction, naming the engine and the metric of each number.

## Mistakes to avoid

- `backend: rfd4` on its own is refused: RFD4 cannot score.
- A reference sequence or a residue pool in an RFD4 manifest is read by no engine. In a linear or cyclic design with fixed modifications the peptide is generated at one length, `peptideLengthMin`, so set it within 12–22 and not before the last fixed residue.
- A fixed residue that is neither a preset nor defined in `custom_ccd_molecules`. RFD4 places a residue from its SMILES definition, so the submission is refused; define the residue with `ccd`, `smiles` and `baseResidue`.
- A fixed residue on a Cys anchor of a bicyclic design: position 1, the position after the seed and the last residue of every length of the window belong to the anchors.
- Expecting a mask or a reference sequence to be read by RFD4 in a linear or cyclic design. Only the seed of a bicyclic design and non-natural residues keep their identity.
- `peptideLengthMin` and `peptideLengthMax` in a linear or cyclic RFD4 design without fixed residues are ignored. The binder length is then the operator's setting and is not a manifest field, so ask for it when the user needs another length.
- An RFD4 seed that contains `X` or `C`.
- An uploaded structure whose first chain differs from the target sequence, or pocket residues given as plain numbers when the user means the numbering of the structure.
- `peptidePopulationSize` left at 16 for RFD4 without telling the user that every candidate is a separate co-folding task.
- `msa_mode: auto` for a receptor of several hundred residues. It searches the environmental database, which can outlast the platform's MSA timeout and stop the design before scoring. With an uploaded receptor structure, send `use_msa_server: false`: the scorer keeps the receptor at its coordinates, and the switch holds for scoring, refinement and every other stage of the task.
- A failed design reported as "no binders". Read the failure first: [read a failure](task-follow-up.md#read-a-failure).

The structures RFD4 generated are archived under `rfd4_generated/`. The ranked complexes are scored structures, as in any design, and their rows carry `proposal_group: "rfd4"`.

## Fix residues with RFD4

RFD4 keeps a non-natural residue at its position and designs the standard residues around it; the first ring of a bicyclic design is the seed and stays as written. Any residue with a SMILES definition can be fixed: a platform preset named by its code, or a custom residue in `custom_ccd_molecules`. The platform hands the engine the residue's component definition under a code of its own, so a preset that shares its code with an entry of the chemical component dictionary, such as `MSE` or `SEP`, is kept instead of being replaced by its parent residue. The candidates report the code the request used.

In a linear or cyclic design the fixed residues name the region the peptide is designed against: at the pocket when `peptidePocketResidues` or `peptidePocketCenter` is given, otherwise on a surface patch of the target. In a bicyclic design each fixed residue takes its position in one of the two rings.

| Code | Residue | Parent | Code | Residue | Parent |
| --- | --- | --- | --- | --- | --- |
| `AIB` | alpha-aminoisobutyric acid | A | `MANS` | O-Man-Ser | S |
| `NLE` | norleucine | L | `MANT` | O-Man-Thr | T |
| `NVA` | norvaline | V | `MANN` | N-Man-Asn | N |
| `ORN` | ornithine | K | `NAGS` | O-GlcNAc-Ser | S |
| `CIT` | citrulline | R | `NAGT` | O-GlcNAc-Thr | T |
| `HSE` | homoserine | S | `NAGN` | N-GlcNAc-Asn | N |
| `HCY` | homocysteine | C | `GALS` | O-Gal-Ser | S |
| `MSE` | selenomethionine | M | `GALT` | O-Gal-Thr | T |
| `SEC` | selenocysteine | C | `FUCS` | O-Fuc-Ser | S |
| `HYP` | hydroxyproline | P | `GLCS` | O-Glc-Ser | S |
| `PCA` | pyroglutamic acid | E | `XYLS` | O-Xyl-Ser | S |
| `SEP` | phosphoserine | S | `DAL` | D-alanine | A |
| `TPO` | phosphothreonine | T | `BALA` | beta-alanine | A |
| `PTR` | phosphotyrosine | Y | | | |
| `CSO` | S-hydroxycysteine | C | | | |
| `MLY` | N6-methyllysine | K | | | |
