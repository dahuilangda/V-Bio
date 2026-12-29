# Protenix2Dock

## Peptide modes

| Mode | Input | Receptor | Output |
| --- | --- | --- | --- |
| `score` | Existing complex | Unchanged | Confidence for the supplied coordinates |
| `fixed` | Receptor and peptide sequence, or a complex | Backbone pinned | Peptide docked against the supplied receptor |
| `fit` | Native L receptor and peptide sequence, or an L receptor–D peptide complex | Flexible backbone and side chains | L receptor and D peptide |

In V-Bio structure prediction, unmodified sites retain their natural chirality.
Fixed accepts a natural peptide or an all-D peptide. Glycine is achiral.
Fit reads each residue from its CCD reference. Only D sites use the reflected
prediction, so a natural peptide needs one denoiser call per step.

V-Bio offers **Fixed** and **Fit** for D-peptide design with ESM3 and
Protenix2Dock. Upload the original L receptor for either choice. Fixed mirrors
it before docking and reflects the whole complex back on export. Fit uses the
native receptor directly. Score evaluates a pose and does not generate one.

The CLI centers docking inputs on the receptor when its centroid is at
least 1 Å from the origin. This translates all chains together. The output
retains that frame. Score skips centering. For mirror-space docking,
pass a mirrored receptor to Fixed and reflect the entire output once to obtain
the L receptor–D peptide product. Fixed also accepts an L receptor for L-peptide
docking. Fit needs no reflection on input or export.

### Run without a starting pose

Run these examples in the Protenix runtime from `capabilities/protenix2dock`.
Use a free chain ID for the peptide. The input contains only receptor chain A.
A pocket is optional. To specify contacts, add `--peptide_pocket A:10,A:23`
using one-based positions within the receptor chain.

```bash
python protenix2dock.py --mode fixed --input receptor_mirror.cif \
  --blind_peptide --peptide_chain B --peptide_sequence NWALTWAGLLR \
  --interface_chains A,B --output_dir out/fixed

python protenix2dock.py --mode fit --input receptor.cif \
  --blind_peptide --peptide_chain B --peptide_sequence NWALTWAGLLR \
  --interface_chains A,B --output_dir out/fit
```

With `--blind_peptide`, sampling starts from noise. Coordinates of the
peptide and linker are excluded even if present in the input. For local
refinement, supply a complex with a peptide pose in the receptor frame
and omit `--blind_peptide`. Neither path aligns the chains to a reference
pose. Fit can change the receptor's absolute position and orientation.

| Schedule | Maximum noise parameter | Steps | Samples per seed |
| --- | ---: | ---: | ---: |
| Blind Fixed or Fit | 160 | 200 | 5 |
| Local Fixed or Fit | 0.05 | 12 | 5 |
| Score | 0 | 0 | 1 |

### Score a complex

```bash
python protenix2dock.py --mode score --input complex.cif \
  --peptide_chain B --interface_chains A,B --output_dir out/score
```

Score bypasses diffusion. Supply all modeled atoms, including linker atoms
when applicable. Use the IDs in the actual input file. Include the same
residue definitions and explicit covalent bonds used for docking.

### Modified residues and rings

Use parent letters in `--peptide_sequence`. Pass `--residue_codes residues.json`
to replace positions by CCD identifiers, including custom entries installed
in the runtime component cache. For example, with chain B and parent residues
A, G and L at positions 7–9:

```json
{"B":{"7":{"ccd":"AIB","base":"A"},"8":{"ccd":"SAR","base":"G"},"9":{"ccd":"NLE","base":"L"}}}
```

The component must define the polymer attachment atoms, bond graph, atom
names and reference geometry with the intended stereochemistry. A name alone
cannot define a new residue. Use mmCIF for long identifiers. Side-chain
stereocenters come from the component graph. Achiral residues need no Cβ.

Use `--bond_pairs` for explicit closures. Each endpoint is
`chain:position:atom`. Positions are one-based. For a head-to-tail ring,
add `--bond_pairs 'B:1:N,B:11:C'` to the 11-residue example above. For a
bicyclic peptide, declare the linker and all three attachment sites:

```bash
python protenix2dock.py --mode fit --input receptor.cif \
  --blind_peptide --peptide_chain B --peptide_sequence CWALTCAGLLC \
  --linker_chain L --linker_ccd SEZ \
  --bond_pairs 'B:1:SG,L:1:CD;B:6:SG,L:1:C1;B:11:SG,L:1:C2' \
  --interface_chains A,B --output_dir out/bicyclic
```

### Conditioning and validation

- Fixed uses a receptor-only template for a mirrored target. The first MSA
  pass uses the configured depth limit. Each Pairformer block processes
  both chains together, then restores the receptor–receptor pair features.
  Cross-chain features remain free to update. Diffusion restores the fixed
  coordinates at each step.
- Fit uses the receptor as a template. Two evaluations of the denoiser
  share a noise state at each step. One updates the receptor, the reflected
  view updates the peptide and its linker. The predictions are combined
  directly in the sampled frame. D-peptide design costs two denoiser calls per Fit step.
- Both paths retain random rotations. Bond lengths, angles, declared
  crosslinks, chirality and steric exclusions constrain the denoised structure.
  There is no rigid-body registration or pose matching between predictions.

Before confidence scoring, a local least-squares projection resolves distance,
signed-volume and torsion errors together. Before this projection, Fixed tests
χ1 rotations up to 30° in 3° steps for clashing side chains. It keeps the backbone
and Cβ fixed, skips cysteine, proline and declared covalent attachments, and
rejects rotations that introduce or worsen intra-receptor overlaps.
Fit preserves local receptor distances and separates new nonadjacent contacts.
The solver penalizes displacement and discards the entire update if any atom
moves more than 0.75 Å. It adds no diffusion steps and needs no peptide pose.

The projection targets a 1° tolerance for constrained amide orientations and
planar groups. The mmCIF check rejects deviations above 2°. These are numerical
limits for the specified restraints. Bonds preceding proline have no trans
restraint. Score bypasses the projection and keeps the original coordinates.

Inspect `protenix2dock_summary.json`. For docking, `structures` and
`confidences` contain the samples that passed geometry checks.
`rejected_samples` records the seed, sample and first failure. Checks include
signed volumes, distance bounds and receptor drift (Fixed) or newly introduced
receptor clashes (Fit). If every sample fails, the job fails. Raw prediction
files can still include rejected samples. A confidence score does not establish
binding or guarantee the correct interface.

## Small-molecule modes

| Mode | Function | Maximum noise parameter / steps / samples |
| --- | --- | --- |
| `score` | Evaluate an existing pose | 0 / 0 / 1 |
| `pose` | Refine near the initial pose | 0.02 / 8 / 5 |
| `refine` | Flexible refinement | 0.03 / 10 / 5 |
| `interface` | Interface refinement | 0.04 / 12 / 5 |
| `dock` | Dock from SMILES | 160 / 200 / 5 |

## Interface metrics (`--interface_chains`)

Interface metrics are scoped to the chains the caller declares rather than
averaged over all pairs: `--interface_chains 'A,B'` (receptor vs
peptide/ligand) or `'AB,C'` (multi-chain receptor vs ligand). ipSAE runs
against the second group's ligand chain, `pair_iptm` is the weakest
cross-group pair from the engine's chain-pair matrix, and `ligand_plddt` is
the ligand chain's own plddt. The global iptm averages over every chain
pair, so a bicyclic linker pair (0.09) or a homodimer interface can dominate
it and misreport the requested interface.

`--blind` (dock mode) runs the engine's standard full-noise diffusion: no
pocket box, no placement ensemble, no receptor fixing, no TFG/anchors —
sequence and SMILES in, complex out.

## Native affinity head

`ProtenixAffinityHead` (`vendor/.../protenix/model/modules/affinity.py`) is
a 3.3M-parameter head integrated into the Protenix forward pass, not a
post-hoc stage:

- Called at the same site as the confidence head, inside the main inference
  loop; consumes the trunk's `s_inputs`/`z` representations plus the
  predicted or input coordinates. Per-sample outputs merge into
  `pred_dict["summary_confidence"]` and the stock dumper writes them
  (`affinity_pred_value`, `..._value1/2`, `..._probability_binary`,
  `..._pred_score`, `..._pred_std`).
- Interface evidence follows Boltz-2: minimal atom distance per interface
  token pair, binned and embedded, injected into `z` before the
  interface-focused pair attention (lig-rec, rec-lig, lig-lig pairs only).
- Uncertainty follows Nesso-1: MC-dropout produces `affinity_pred_std`, and
  a two-path value ensemble. Training randomises `use_msa` per sample
  (`--msa_prob 0.5`) so inference works without MSA.
- Computes in fp32 with autocast disabled, required under the bf16 trunk of
  `PROTENIX_LOW_VRAM`.
- Loaded through the `PROTENIX_AFFINITY_CKPT` side channel (or CLI
  `--affinity_head_ckpt`); construction is deferred until after the stock
  checkpoint loads, leaving the main weights untouched.

### Module cache

Model construction costs about 80 s per task — every layer is built with
random weights that `load_checkpoint` immediately overwrites. When
`PROTENIX_MODULE_CACHE_DIR` is set (the worker mounts
`/data/protenix/module_cache` at `/cache/module_cache`; see
`backend/worker/docker_cmd.py::protenix_runtime_mounts`), the built module
is pickled once and reloaded in seconds:

- cache keys cover the config (per-task fields stripped), checkpoint
  identity and torch version, so a stale entry is never reused;
- any load failure falls back to standard construction;
- measured on CDK2: 125.7 s cold to 37.9 s warm (score) / 44.3 s (dock);
  cold/warm differences are within ordinary GPU forward nondeterminism.

### Training

```bash
# inside the Protenix runtime image:
python train_affinity.py --index_csv data.csv \
  # data.csv: name,pic50,active,protein_path,ligand_path  (PDBbind-style)
  --msa_prob 0.5 --epochs 20 --work_dir /out
# smoke test (synthetic record; verifies train -> save -> reload -> infer):
python train_affinity.py --smoke
```

Training runs the frozen trunk on each record through the same
`InferenceDataset.process_one` featurization as inference (MSA on/off
randomised) and fits the head on the crystal poses. The loss follows the
published Boltz-2/Nesso-1 recipe: Huber on the value, focal BCE on the
binder score, and an up-weighted intra-assay relative-difference term
(`--rel_weight`; assay-grouped partner sampling at 50%).

`docs/affinity_training_data.md` documents the curation study behind the
training index: measurement type/temperature filters, an assay-variance
floor, PAINS and size windows, a MW-correlation assay guard, median
deduplication and 90%-identity cluster-disjoint splits.

### Evaluation status

First real-data cycle (cdk8-33, scored on this tool's own dock poses):

| Signal | Spearman vs pIC50 |
| --- | --- |
| native head alone (60-sample pilot, 3 epochs, underfit by design) | +0.10 |
| fusion of native value with ipsae_dom | +0.476 (p=0.005) |
| cross-engine bridge (Boltz2 affinity on the same poses) | +0.404 |
| Nesso-1 reference (no pose, fully trained) | +0.754 |

The pipeline has been verified end to end on real data: BindingDB 202608
(9 GB TSV) to a 2M-row conversion to a 300k curation (216k kept; MW-baseline
audit 0.31–0.42), structure-free training (trunk distogram
expected-distance channel, Nesso-1 style), and fused inference on docked
poses. Remaining step: scale training to the full curated set
(`train_affinity.py --index_csv curated_300k/train.csv`, about 4 GPU-days
per epoch on a single card).

## Pipeline

1. Input preparation (`core/structure.py`, `core/input_prep.py`): parses the
   protein with gemmi, removes crystallographic artifacts (waters, ions,
   buffers, caps), normalises non-standard residues (CCD modifications where
   available), embeds or places the ligand (dock: ETKDG conformer
   translated to the protein centroid; other modes: the provided SDF pose),
   resolves MSAs (the md5-keyed shared cache first, then the ColabFold
   server), and builds the Protenix input json.
2. Atom-order alignment: the same `SampleDictToFeatures` pipeline runs on
   that json, so user coordinates map onto exactly the atom order the model
   assembles. Atoms without a source coordinate come from the CCD reference
   geometry (`core/alignment.py`).
3. Engine integration (`vendor/protenix-source`, environment-driven):
   - `PROTENIX_INIT_COORDS_PATH`: diffusion starts from the aligned input
     coordinates instead of pure noise; rows with mask 0 start from noise.
   - `PROTENIX_PIN_MASK_PATH`: per-step receptor fixing (true inpainting).
   - `PROTENIX_TFG_CONSTRAINTS_PATH`: the TFG constraints and the covalent
     graph of the free atoms described above.
   - `PROTENIX_POCKET_GUIDANCE=1`: the json `constraint.pocket` block steers
     the binder (soft-min potential plus a rigid localisation projection;
     `protenix/tfg/potentials.py::PocketPotential`).
   - `PROTENIX_SCORE_ONLY=1`: bypasses diffusion; the confidence heads
     score the input coordinates (score mode).
4. Stock inference (`stock_inference.py`): the Protenix backend runs it in
   place of `runner/inference.py` for jobs with a protein chain of at most 50
   residues (`--constrained_chains`). Nothing is pinned there: the short chains
   and the chains covalently bound to them are the moving part, every other
   chain is the fixed frame. The channel comes from the assembled atom table
   and the job's `covalent_bonds`; then the stock runner is called.
5. Inference (`core/runner.py`): the stock `InferenceRunner` with mode
   config overrides (`sample_diffusion.N_step/N_sample`,
   `inference_noise_scheduler.s_max`, `sample_diffusion.guidance.enable`).
6. Outputs: per-sample mmCIF and summary confidences under
   `<output>/<name>/seed_<seed>/predictions/`, plus
   `protenix2dock_summary.json` with all confidences and the best sample by
   `ranking_score`.

## Running (inside the Protenix runtime image)

```bash
docker run --rm --entrypoint= --gpus device=0 \
  -v /data/V-Bio:/workspace/vbio:ro \
  -v /data/protenix/common_cache:/cache/common:ro \
  -v /data/protenix/model:/workspace/model:ro \
  -v $OUT:$OUT -v $WORK:$WORK -v /dev/shm:/dev/shm \
  --env PYTHONPATH=/workspace/vbio/vendor/protenix-source \
  --env PROTENIX_ROOT_DIR=/cache \
  vbio-protenix-v2-runtime:2.0.0 \
  /usr/local/micromamba/envs/protenix/bin/python \
  /workspace/vbio/capabilities/protenix2dock/protenix2dock.py \
  --mode fit --input $WORK/receptor.cif \
  --peptide_chain B --blind_peptide --peptide_sequence NWALTWAGLLR \
  --interface_chains A,B --bond_pairs 'B:1:N,B:11:C' \
  --output_dir $OUT --seed 42 --low_vram
```

- `--low_vram` sets `PROTENIX_LOW_VRAM=1` (bf16 trunk, chunked kernels, one
  diffusion sample at a time); recommended on 24 GB cards.
- Score output is confidence-only (iptm/ptm/plddt/ranking_score plus the
  chain-level breakdown); affinity values require the trained head.
- The MSA cache reads `/data/boltz_msa_cache` (the same md5 keys as the
  V-Bio backend) when mounted at `--msa_cache_dir`.

## Platform peptide route

The structure prediction adapter uses `--input_json` and `--entity_chains`
to pass the Protenix entities, modifications, covalent bonds and pocket
constraints. An uploaded receptor supplies the fixed coordinates. When
the adapter requests a scaffold without `--input`, `core/scaffold.py`
predicts the complex first and saves the samples under `<work_dir>/scaffold/`.

For D-peptide design choose `peptideDockingMode` in
`peptide_design_options`. The default is `fixed`. Set `fit` for a flexible
native receptor. The design workflow handles receptor preparation and
product export. See [Peptide design](../../docs/peptide-design.md).

### ipSAE on Protenix poses

ipSAE is computed post-hoc for every sample (numpy; reuses
`boltz2score/metrics/ligand_ipsae.py`, whose CIF token builder handles
Protenix tokenisation) from the token PAE matrix in
`*_full_data_sample_*.json`. Output: `*_ipsae_sample_*.json` per sample;
`ligand_ipsae_max`, `ipsae_dom` and `interface_pair_count` merge into the
summary, together with `best_by_interface` (0.5·ipsae_dom + 0.3·iptm +
0.2·ligand_ipsae_max).

cdk8 measurements (33 ligands, Spearman vs pIC50):

| Signal | Value |
| --- | --- |
| `ipsae_dom` (best sample / sample mean) | +0.51 / +0.50 (p≈0.003) |
| Protenix `ranking_score` (baseline) | +0.28 |
| `ligand_ipsae_max` | ≈ 0 |
| rank fusion of `ipsae_dom` and bridge affinity | +0.55 (p<0.001) |

ipSAE carries more activity signal on Protenix poses (+0.51) than on
Boltz2's own poses (+0.17): `ligand_ipsae_max` saturates on this series
while `ipsae_dom` (global interface PAE confidence) dominates.
