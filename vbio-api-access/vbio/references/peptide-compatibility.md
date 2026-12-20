# Peptide compatibility

First determine whether the user wants to predict an existing peptide, evaluate an existing pose, or generate new candidates. Use the matching project workflow. The client prepares supported existing inputs for Prediction or Affinity. For new candidates use [Peptide Design](examples.md#peptide-design).

## What has to be established

| Information | What to establish |
| --- | --- |
| Components | The peptide chains, and whether each is a short peptide, part of a larger protein, or a free ligand. |
| Topology | The connectivity the user means: linear, a head-to-tail ring, side-chain links, linkers. A chain is cyclic only when its first and last residues are bonded. |
| Residue location | Chain and position of every non-standard residue, counted from one in the submitted sequence. Residue numbers in an uploaded structure may differ; resolve the mapping before editing. |
| Residue identity | The exact chemical definition: the CCD code of a standard component, or a stereochemically defined SMILES together with the standard residue it replaces. |

## Represent each decision

- A chain of standard residues is its one-letter sequence.
- A non-standard residue is a modification at its position. Its definition comes from `residues`, which returns what `custom_ccd_molecules` needs for the chosen engine; the [engine input contract](engine-inputs.md) lists the fields.
- A head-to-tail ring is `cyclic: true` on the chain. The engine closes it; `capabilities` tells whether the engine takes rings and how the platform expresses one.
- Links other than the chain backbone are bond constraints that name the two atoms.

## Resolve what is missing

- Ask only for what remains unresolved and reuse the sequence, structure, and project information the user already gave.
- When a residue is named but not defined, ask for its chemical definition, a CCD code or a SMILES. Do not infer a structure from a name.
- When a name is ambiguous or the source is an annotated structure, identify the residue from that evidence before choosing its representation.
- A whole-chain chirality label does not establish the stereochemistry of one modified residue; each SMILES carries its own.
- Preserve the requested residues and topology. Offer a replacement only when the user chooses it.

## Explain availability

- An engine whose `features.custom_ccd` is false cannot take non-standard residues; one whose `features.cyclic` is false cannot take a ring. Offer an engine that can.
- Under `cyclic_mode` `molecule` the engine needs the structure of every residue in the ring: a standard residue, a SMILES definition, or a platform preset. A residue known only by a CCD code has to be supplied as SMILES.
- A `molecule` engine refuses any further bond on the ring chain. Keep such a link for a `bond` or `native` engine.
- When a method cannot take an input, name the requirement that rules it out and what can be checked next.

## Show the draft

Show the requested topology, residue changes, selected method, and unresolved requirements. Offer the next action: supply a missing definition, check an engine, or approve the draft. Keep field names and serialization out of the reply unless the user asks for them.
