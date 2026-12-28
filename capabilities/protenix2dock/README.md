# protenix2dock

Protein–ligand structure workflow on the Protenix engine, with mode
semantics matching Boltz2Score so the two engines are directly comparable
in benchmarks.

| Mode | Function | Schedule (sigma_max / steps / samples) |
| --- | --- | --- |
| `score` | Confidence scoring of an input pose. Diffusion is bypassed; the confidence heads evaluate the input coordinates. | — / — / 1 |
| `pose` | Refinement constrained to stay near the input pose | 0.02 / 8 / 5 |
| `refine` | Flexible refinement | 0.03 / 10 / 5 |
| `interface` | Interface-focused refinement | 0.04 / 12 / 5 |
| `dock` | SMILES to pocket placement ensemble against a rigid receptor: one rotation per diffusion sample, steric-floor anchors, contact-guided sampling (the small-sigma ladder keeps the TFG guidance projection well-conditioned) | 160 / 200 / 5 |
| `peptide` | Receptor-fixed peptide inpainting: the peptide enters as a proteinChain, the receptor is fixed by default, and bicyclic linkers carry explicit covalent-bond constraints. Used for mirror-space D-peptide design. | 0.05 / 12 / 8 |

Protenix's `InferenceNoiseScheduler` uses the same EDM parameterisation as
Boltz2 (`sigma_data = 16`), so `s_max == sigma_max` reproduces the
Boltz2Score schedule range (first-step noise = `16 × s_max` Å).

## Geometry constraints during diffusion

The peptide route keeps the receptor at its input pose by conditioning: the
receptor atoms are reset to the input coordinates after every step and enter
the denoiser at the current noise level, so the peptide is generated against a
fixed target while the sampler itself stays the upstream one. Nothing rewrites
the emitted state. Every constraint acts on the denoiser's x0 prediction inside
the TFG engine, through the projections alone. The energy refinement stays off
(`mu = 0`): it moves x0 atom by atom, which bends the covalent geometry of the
peptide.

1. Covalent chemistry. The featurizer constrains every non-standard residue as
   a whole (RDKit distance bounds, torsions including the sp2 ring terms,
   chiral centers, planar impropers). On top of that the capability supplies
   the chain chemistry the featurizer leaves out: the standard residues, the
   peptide bonds between residues and the declared bonds (`--bond_pairs`:
   linker anchors, side-chain crosslinks; the head-tail closure is the same
   kind of bond), each with the angles it encloses. A pair never carries two
   target sets.
2. Chirality. A center the denoiser puts on the wrong side is restored by
   mirroring its smallest off-backbone substituent branch, an exact isometry:
   the backbone and the amide planes stay where they are. A center without
   such a branch keeps the upstream linearized projection.
3. Deep burial. A free atom closer than 2.6 Å to a receptor atom or to another
   residue of its chain is moved out on the degrees of freedom of its covalent
   graph: the rigid motion of a free chain and the rotation about its single
   bonds outside every ring. Each step is applied as an exact rigid rotation,
   so bond lengths and bond angles are untouched. `core/topology.py` derives the
   graph from the chemical components and the declared bonds and ships it with
   the constraints; `protenix/tfg/motion.py` consumes it. A chain bonded to
   the receptor turns only about that bond. The packing band above 2.6 Å
   belongs to the denoiser.

`--no_guidance` disables the TFG engine; the receptor stays pinned.

## D-peptide docking

The design API accepts `peptideDockingMode` for ESM3 with Protenix2Dock and D chirality.
Upload a native L receptor and, optionally, a D-peptide pose in the same frame.
The design worker prepares the coordinates expected by the standalone command.

| API value | Peptide CLI option | Staged input | Receptor during diffusion |
| --- | --- | --- | --- |
| fixed (default) | none | D receptor and L peptide | Fixed |
| d_target_template | --d_target_template | D receptor and L peptide | Fixed |
| induced_fit | --induced_fit | L receptor and D peptide | Fixed backbone and Cβ with local side-chain rotations |

For blind docking, the standalone peptide command accepts a receptor-only
`--input` with `--peptide_chain`, `--peptide_sequence` and `--blind_peptide`.
Use an unused chain ID for the peptide. With `--d_target_template` the CLI
expects the mirrored receptor. The design API handles mirroring itself.
A supplied peptide pose is optional. The blind path clears peptide coordinates
and their initialization mask before denoising.

Both template modes supply receptor distances and local frame directions
before each Pairformer cycle. The template excludes the peptide and linker.
A compatible checkpoint and intact receptor frames are required.

With `--d_target_template`, the first template and MSA pass supplies the
receptor pair features. Each cycle advances a copy through the same blocks
as the full complex. Each block restores only its matching receptor pairs
before single attention. Both cross-chain directions and both chains' single
features remain free to update.

The denoiser sees a common random rotation of the complex. After undoing the
rotation, blind docking checks the handedness of the predicted receptor
against the input receptor. If they differ, the sampler uses the receptor
frame to place the predicted peptide by rotation and translation. This
preserves peptide chirality. Each step restores the input receptor coordinates.
This mode enables deterministic PyTorch operations on the same hardware.

For 8–40 free representative atoms and no pocket or starting pose,
`--d_target_template` uses the final Pairformer distogram to guide the
peptide as a rigid body. Contacts with
more than 50% probability below 8 Å must span at least three representative
atoms on each side. Their median distances act as soft upper bounds. The
correction fades as noise falls. Weaker evidence leaves sampling unchanged.

Pass receptor positions with `--peptide_pocket` to use a known pocket instead.
A supplied pose uses local refinement and skips both rigid corrections.
Before ranking, this mode checks peptide stereocenters, fixed receptor
coordinates in the centered input frame, and the original bond, angle and
nonbonded distance bounds. Coordinates and bounds allow 0.01 Å of drift.

Induced fit projects predicted side-chain torsions onto the receptor. Rotations
are fully applied within 6 Å of the peptide, taper to zero at 10 Å and exclude
disulfides and proline. The peptide needs identifiable alpha stereocenters
except for glycine. Rejected structures are excluded from the ranked summary.

Use --peptide_pocket A:12,A:19 for optional contacts in staged sequence numbering.
With --blind_peptide the peptide starts from noise even when contacts are supplied.
These modes are experimental. A known pose tests refinement only.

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
  --mode peptide --input $WORK/complex.pdb \
  --peptide_chain B --bond_pairs 'B:1:N,B:12:C' --blind_peptide \
  --output_dir $OUT --seed 42 --low_vram
```

- `--low_vram` sets `PROTENIX_LOW_VRAM=1` (bf16 trunk, chunked kernels, one
  diffusion sample at a time); recommended on 24 GB cards.
- Score output is confidence-only (iptm/ptm/plddt/ranking_score plus the
  chain-level breakdown); affinity values require the trained head.
- The MSA cache reads `/data/boltz_msa_cache` (the same md5 keys as the
  V-Bio backend) when mounted at `--msa_cache_dir`.

## Platform peptide route

The V-Bio `protenix2dock` backend submits a Protenix input json together
with `--input_json` and `--entity_chains` (`backend/runtime/backends/protenix2dock.py`),
so residue modifications, custom residues, covalent bonds and pocket
constraints travel through the same adapter as the `protenix` backend.

- `--input` present: the file stages the receptor chains; they are pinned at
  their uploaded coordinates and the binder is generated from noise.
- `--input` omitted: `core/scaffold.py` first runs a stock Protenix
  prediction of the whole complex on the full schedule, the best-ranked
  sample becomes the staged complex and every sample is kept under
  `<work_dir>/scaffold/`; the peptide route then pins its receptor. The
  binder is the chain named by the json pocket constraint.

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
