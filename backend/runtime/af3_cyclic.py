from __future__ import annotations

import json
import runpy
import sys
from dataclasses import replace
from pathlib import Path


def cyclic_chains(document: dict) -> dict[str, int]:
    lengths = {}
    for entity in document["sequences"]:
        if protein := entity.get("protein"):
            ids = protein["id"]
            for chain in ids if isinstance(ids, list) else [ids]:
                lengths[chain] = len(protein["sequence"])
    rings = {}
    for first, last in document.get("bondedAtomPairs") or ():
        chain = first[0]
        length = lengths.get(chain, 0)
        if length > 1 and last[0] == chain and {
            tuple(first[1:]), tuple(last[1:])
        } == {(1, "N"), (length, "C")}:
            rings[chain] = length
    return rings


def install(rings: dict[str, int]) -> None:
    import jax
    import jax.numpy as jnp
    import numpy as np
    from alphafold3.model import features
    from alphafold3.model.atom_layout import atom_layout
    from alphafold3.model.diffusion import featurization
    from alphafold3.model.pipeline import inter_chain_bonds

    get_bonds = inter_chain_bonds.get_polymer_ligand_and_ligand_ligand_bonds
    make_layout = atom_layout.make_flat_atom_layout
    compute_bonds = features.PolymerLigandBondInfo.compute_features
    compute_tokens = features.TokenFeatures.compute_features
    encode = featurization.create_relative_encoding
    ring_lengths = {}

    def bonds(struct, **kwargs):
        polymer, ligand = get_bonds(struct, **kwargs)
        layout = atom_layout.AtomLayout(
            chain_id=np.concatenate([polymer.chain_id, [[c, c] for c in rings]]),
            res_id=np.concatenate([polymer.res_id, [[1, n] for n in rings.values()]]),
            atom_name=np.concatenate([polymer.atom_name, [["N", "C"]] * len(rings)]),
        )
        return atom_layout.fill_in_optional_fields(
            layout, reference_atoms=atom_layout.atom_layout_from_structure(struct)
        ), ligand

    def flat_layout(residues, **kwargs):
        linear = ~np.isin(residues.chain_id, list(rings))
        return make_layout(replace(
            residues,
            is_start_terminus=residues.is_start_terminus & linear,
            is_end_terminus=residues.is_end_terminus & linear,
        ), **kwargs)

    def bond_features(all_tokens, all_token_atoms_layout, bond_layout, padding_shapes):
        result = compute_bonds(all_tokens, all_token_atoms_layout, bond_layout, padding_shapes)
        atoms = result.token_atoms_to_bonds
        tokens = result.tokens_to_polymer_ligand_bonds
        closure = slice(len(bond_layout.chain_id) - len(rings), len(bond_layout.chain_id))
        if not atoms.gather_mask[closure].all() or not tokens.gather_mask[closure].all():
            raise ValueError("AF3 could not map all cyclic peptide endpoints")
        tokens.gather_idxs[closure] = atoms.gather_idxs[closure] // all_token_atoms_layout.shape[1]
        return result

    def token_features(all_tokens, padding_shapes):
        result = compute_tokens(all_tokens, padding_shapes)
        for chain, length in rings.items():
            indices = np.flatnonzero(all_tokens.chain_id == chain)
            asym, = np.unique(result.asym_id[indices])
            ring_lengths[int(asym)] = length
        return result

    def relative_encoding(seq_features, max_relative_idx, max_relative_chain):
        original = encode(seq_features, max_relative_idx, max_relative_chain)
        if len(ring_lengths) != len(rings):
            raise ValueError("AF3 cyclic chain mapping is incomplete")
        chains = seq_features.asym_id
        residues = seq_features.residue_index
        lengths = jnp.zeros_like(chains)
        for asym, length in ring_lengths.items():
            lengths = jnp.where(chains == asym, length, lengths)
        delta = residues[:, None] - residues[None, :]
        same = chains[:, None] == chains[None, :]
        wrap = same & (lengths[:, None] > 0) & (2 * jnp.abs(delta) > lengths[:, None])
        cyclic = delta - jnp.sign(delta) * lengths[:, None]
        index = jnp.clip(cyclic + max_relative_idx, 0, 2 * max_relative_idx)
        width = 2 * max_relative_idx + 2
        position = jnp.where(wrap[..., None], jax.nn.one_hot(index, width), original[..., :width])
        return jnp.concatenate([position, original[..., width:]], axis=-1)

    inter_chain_bonds.get_polymer_ligand_and_ligand_ligand_bonds = bonds
    atom_layout.make_flat_atom_layout = flat_layout
    features.PolymerLigandBondInfo.compute_features = staticmethod(bond_features)
    features.TokenFeatures.compute_features = staticmethod(token_features)
    featurization.create_relative_encoding = relative_encoding


if __name__ == "__main__":
    install(cyclic_chains(json.loads(Path(__file__).with_name("fold_input.json").read_text())))
    sys.argv.pop(0)
    runpy.run_path(sys.argv[0], run_name="__main__")
