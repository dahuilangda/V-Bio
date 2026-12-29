from __future__ import annotations

import ast
import importlib
import sys
from pathlib import Path

import pytest

_VENDOR = Path(__file__).resolve().parents[2] / "vendor" / "protenix-source"
_GUIDANCE_KEYS = ("PROTENIX_POCKET_GUIDANCE", "PROTENIX_TFG_CONSTRAINTS_PATH",
                  "PROTENIX_DISABLE_TFG", "PROTENIX_TFG_STEREO")


def _engine(name: str):
    pytest.importorskip("torch")
    saved = sys.path[:]
    sys.path.insert(0, str(_VENDOR))
    try:
        return importlib.import_module(name)
    finally:
        sys.path[:] = saved


def _guidance(monkeypatch, **env):
    for key in _GUIDANCE_KEYS:
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    config = _engine("protenix.tfg.config")
    return config.parse_tfg_config(config.protenix2dock_guidance(
        {"enable": False, "mu": 0.1, "terms": {"VinaStericPotential": {"interval": 1, "weight": 0.1}},
         "steps": {"projection_outer": 2, "projection_inner": 10}}))


def test_pocket_potential_pulls_the_binder_to_the_pocket_and_never_into_it():
    torch = pytest.importorskip("torch")
    potentials = _engine("protenix.tfg.potentials")
    potential = potentials.PocketPotential()
    feats = {"pocket_pair_index": torch.tensor([[0, 1, 2, 3], [10, 10, 11, 11]]),
             "pocket_pair_group": torch.tensor([0, 0, 1, 1]),
             "pocket_pair_upper": torch.tensor([8.0, 8.0, 6.0, 6.0], dtype=torch.float64)}
    coords = torch.randn(2, 12, 3, dtype=torch.float64)
    energy, gradient = potential.energy_and_grad(coords, feats, {"softmin_lambda": 8.0})
    traced = coords.clone().requires_grad_(True)
    potential.energy(traced, feats, {"softmin_lambda": 8.0}).sum().backward()
    assert torch.allclose(traced.grad, gradient)
    assert energy.shape == (2,)

    def energy(pocket_atom):
        coords = torch.zeros(1, 12, 3, dtype=torch.float64)
        coords[0, :4] = torch.tensor([[0.0, 0, 0], [1.5, 0, 0], [2.4, 1.2, 0], [3.5, 1.2, 0]])
        coords[0, 10] = torch.tensor(pocket_atom, dtype=torch.float64)
        coords[0, 11] = 100.0
        return potential.energy(coords, feats, None).item()

    assert energy((20.0, 0, 0)) > energy((7.9, 0, 0))
    assert energy((7.9, 0, 0)) == energy((5.0, 0, 0))
    assert energy((1.0, 0, 0)) > energy((5.0, 0, 0))
    empty = {"pocket_pair_index": torch.zeros(2, 0, dtype=torch.long), "pocket_pair_group": torch.zeros(0, dtype=torch.long),
             "pocket_pair_upper": torch.zeros(0)}
    assert potential.energy(coords, empty, None).eq(0).all()

    coords = torch.zeros(2, 12, 3)
    coords[:, :4, 0] = torch.tensor([18.0, 22.0, 18.0, 22.0])
    coords[:, 4:10, 0] = -6.0
    delta = potential.project(coords, feats, None)
    assert torch.allclose(delta[:, :4, 0], torch.full((2, 4), -10.0)) and float(delta[..., 1:].abs().sum()) == 0.0
    assert float(delta[:, 4:].abs().sum()) == 0.0
    assert float(potential.project(coords + delta, feats, None).abs().sum()) == 0.0
    assert float(potential.project(coords, empty, None).abs().sum()) == 0.0


def test_pocket_features_group_every_binder_atom_by_pocket_residue():
    torch = pytest.importorskip("torch")
    pocket = _engine("protenix.tfg.pocket")
    feature = torch.zeros(5, 5, 1)
    feature[0, 2, 0] = 8.0
    feature[1, 3, 0] = 8.0
    feature[1, 4, 0] = 6.0
    features = {"constraint_feature": {"pocket": feature},
                "atom_to_token_idx": torch.tensor([[0, 0, 1, 1, 2, 3, 3, 3, 4]])}
    built = pocket.pocket_guidance_features(features, torch.device("cpu"))
    assert built["pocket_pair_index"].tolist() == [[0, 1, 2, 2, 2, 3, 3, 3, 2, 3], [4, 4, 5, 6, 7, 5, 6, 7, 8, 8]]
    assert built["pocket_pair_group"].tolist() == [0, 0, 1, 1, 1, 1, 1, 1, 2, 2]
    assert built["pocket_pair_upper"].tolist() == [8.0, 8.0, 8.0, 8.0, 8.0, 8.0, 8.0, 8.0, 6.0, 6.0]
    features["constraint_feature"]["pocket"] = torch.zeros(5, 5, 1)
    assert pocket.pocket_guidance_features(features, torch.device("cpu")) is None


@pytest.mark.parametrize("env, terms, mu, projection", [
    ({}, ["VinaStericPotential"], 0.1, (2, 10)),
    ({"PROTENIX_POCKET_GUIDANCE": "1"}, ["PocketPotential", "VinaStericPotential"], 0.3, (2, 10)),
    ({"PROTENIX_TFG_CONSTRAINTS_PATH": "/etc/hostname"},
     ["ClashPotential", "PlanarDihedralPotential", "VinaStericPotential"], 0.0, (2, 10)),
    ({"PROTENIX_TFG_CONSTRAINTS_PATH": "/etc/hostname", "PROTENIX_TFG_STEREO": "1"},
     ["ClashPotential", "PlanarDihedralPotential", "StereoBondPotential", "VinaStericPotential"], 0.0, (2, 10)),
    ({"PROTENIX_POCKET_GUIDANCE": "1", "PROTENIX_TFG_CONSTRAINTS_PATH": "/etc/hostname"},
     ["ClashPotential", "PlanarDihedralPotential", "PocketPotential", "VinaStericPotential"], 0.0, (2, 10)),
])
def test_each_side_channel_shapes_the_guidance(monkeypatch, env, terms, mu, projection):
    guidance = _guidance(monkeypatch, **env)
    assert sorted(term.name for term in guidance.terms) == terms
    assert guidance.enable is bool(env) and guidance.mu == mu
    assert (guidance.projection_outer_steps, guidance.projection_inner_steps) == projection


def test_the_peptide_bond_stereo_keeps_trans_amides_within_one_degree(monkeypatch):
    guidance = _guidance(monkeypatch, PROTENIX_TFG_CONSTRAINTS_PATH="/etc/hostname", PROTENIX_TFG_STEREO="1")
    stereo = next(term for term in guidance.terms if term.name == "StereoBondPotential")
    assert stereo.param_templates["buffer"] == pytest.approx(0.01745)


def test_the_constraints_channel_keeps_conjugated_atoms_coplanar(monkeypatch):
    guidance = _guidance(monkeypatch, PROTENIX_TFG_CONSTRAINTS_PATH="/etc/hostname")
    planar = next(term for term in guidance.terms if term.name == "PlanarDihedralPotential")
    assert planar.param_templates["buffer"] == pytest.approx(0.01745)
    assert planar.weight(0.0) == 0.0


def _side_channel():
    import logging
    from typing import Any

    import numpy as np

    torch = pytest.importorskip("torch")
    tree = ast.parse((_VENDOR / "protenix" / "model" / "protenix.py").read_text())
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                 and node.name in ("_stack_index", "_apply_p2d_features")]
    space = {"np": np, "torch": torch, "Any": Any, "logger": logging.getLogger("protenix")}
    exec(compile(ast.Module(body=functions, type_ignores=[]), "protenix.py", "exec"), space)
    return space["_apply_p2d_features"]


@pytest.mark.parametrize("template,pose", [(True, False), (True, True), (False, False)])
def test_receptor_mask_does_not_register_the_peptide(template, pose):
    import numpy as np

    torch = pytest.importorskip("torch")
    features = {"distogram_rep_atom_mask": torch.ones(7, dtype=torch.bool)}
    pin = np.array([1, 1, 1, 1, 0, 0, 0], dtype=np.float32)
    side_channel = {
        "mask": np.ones_like(pin) if pose else pin,
        "pin": pin,
        "coords": np.zeros((7, 3), dtype=np.float32),
        "tfg_constraints": {"receptor_tokens": np.arange(4)} if template else {},
    }
    _side_channel()(side_channel, features, torch.device("cpu"))
    assert "p2d_frame" not in features and "p2d_contacts" not in features
    assert torch.equal(features["p2d_pin"], torch.as_tensor(pin).bool())
    assert torch.equal(features["p2d_ref"], torch.as_tensor(side_channel["coords"]))


def test_injected_stereo_rows_follow_the_rows_of_the_featurizer():
    import numpy as np

    torch = pytest.importorskip("torch")
    inject = _side_channel()
    channel = {"tfg_constraints": {
        "stereo_bond_index": np.array([[41, 42, 43, 44], [51, 52, 53, 54]]).T,
        "stereo_bond_orientation": np.array([1.0, 0.0], dtype=np.float32)}}
    feats = {"stereo_bond_index": torch.tensor([[10, 11, 12, 13], [20, 21, 22, 23]]).T,
             "stereo_bond_orientation": torch.tensor([0.0, 1.0])}

    inject(channel, feats, torch.device("cpu"))

    assert feats["stereo_bond_index"].tolist() == [[10, 20, 41, 51], [11, 21, 42, 52],
                                                   [12, 22, 43, 53], [13, 23, 44, 54]]
    assert feats["stereo_bond_orientation"].tolist() == [0.0, 1.0, 1.0, 0.0]

    empty = {"stereo_bond_index": torch.empty(4, 0, dtype=torch.long),
             "stereo_bond_orientation": torch.empty(0)}
    inject(channel, empty, torch.device("cpu"))
    assert empty["stereo_bond_index"].tolist() == [[41, 51], [42, 52], [43, 53], [44, 54]]
    assert empty["stereo_bond_orientation"].tolist() == [1.0, 0.0]


def _branched(degrees):
    import math

    torch = pytest.importorskip("torch")
    angle = math.radians(degrees)
    return torch.tensor([[-0.75, 1.30, 0.0], [1.5, 0.0, 0.0], [0.0, 0.0, 0.0],
                         [-0.75, 1.30 * math.cos(angle), 1.30 * math.sin(angle)]])


def test_coplanar_projection_flattens_both_planar_states_and_leaves_pinned_atoms():
    import math

    torch = pytest.importorskip("torch")
    potentials = _engine("protenix.tfg.potentials")
    potential = potentials.PlanarDihedralPotential()
    ring = torch.tensor([[math.cos(k * math.pi / 3), math.sin(k * math.pi / 3), 0.0] for k in range(6)])
    turns = torch.tensor([[k, (k + 1) % 6, (k + 2) % 6, (k + 3) % 6] for k in range(6)]).T
    assert torch.equal(potential.project(ring[None], {"planar_dihedral_index": turns}), torch.zeros(1, 6, 3))

    puckered = ring.clone()
    puckered[2, 2] = 0.3
    coords = puckered[None]
    for _ in range(4):
        coords = coords + potential.project(coords, {"planar_dihedral_index": turns})
    centre = coords[0].mean(dim=0)
    normal = torch.linalg.svd(coords[0] - centre).Vh[-1]
    assert ((coords[0] - centre) @ normal).abs().max() < 0.01
    assert (coords[0] - coords[0].roll(1, dims=0)).norm(dim=-1).sub(1.0).abs().max() < 0.1

    improper = torch.tensor([[0], [1], [2], [3]])

    def torsion(coords):
        return 57.3 * float(potentials._abs_dihedral_value_and_grad(coords, improper, False)[0][0])

    coords = _branched(170.0)[None]
    for _ in range(4):
        coords = coords + potential.project(coords, {"planar_dihedral_index": improper})
    assert torsion(_branched(170.0)[None]) == pytest.approx(170.0, abs=0.1)
    assert 179.0 < torsion(coords)

    coords = _branched(8.0)[None]
    pinned = {"planar_dihedral_index": improper, "p2d_free": torch.tensor([[1.0, 1.0, 1.0, 0.0]])}
    delta = potential.project(coords, pinned)
    assert torch.equal(delta[0, 3], torch.zeros(3)) and delta[0, :3].norm(dim=-1).min() > 0.0
    for _ in range(4):
        coords = coords + potential.project(coords, pinned)
    assert torsion(coords) == pytest.approx(1.0, abs=0.1)


def test_the_distance_projection_runs_after_the_dihedral_projections(monkeypatch):
    torch = pytest.importorskip("torch")
    config = _engine("protenix.tfg.config")
    guidance = _guidance(monkeypatch, PROTENIX_TFG_CONSTRAINTS_PATH="/etc/hostname", PROTENIX_TFG_STEREO="1")
    base = {"VinaStericPotential": {}, "ExperimentalTorsionPotential": {}, "InterchainBondPotential": {},
            "PairwiseDistancePotential": {}, "ChiralAtomPotential": {}, "StereoBondPotential": {},
            "PlanarImproperPotential": {}, "LinearBondPotential": {}, **{term.name: {} for term in guidance.terms}}

    names = [term.name for term in _engine("protenix.tfg.engine").TFGEngine(
        config.parse_tfg_config({"enable": True, "terms": base}),
        device=torch.device("cpu"), dtype=torch.float32)._projection_terms_sorted]

    assert names[:2] == ["ClashPotential", "ChiralAtomPotential"] and names[-1] == "PairwiseDistancePotential"
    assert names.index("StereoBondPotential") < names.index("PlanarDihedralPotential")


def test_the_guidance_runs_its_matrix_products_at_full_single_precision(monkeypatch):
    torch = pytest.importorskip("torch")
    config = _engine("protenix.tfg.config")
    engine = _engine("protenix.tfg.engine")
    precisions = []

    class Potential:
        def _project(self, coords, feats, params):
            precisions.append(torch.backends.cuda.matmul.allow_tf32)
            return coords

        project = _project

        def energy(self, coords, feats, params=None):
            self._project(coords, feats, params)
            return coords[..., 0]

        def energy_and_grad(self, coords, feats, params=None):
            self._project(coords, feats, params)
            return coords[..., 0], coords

    term = config.Term(name="PairwiseDistancePotential", interval=1, weight=config.Constant(1.0),
                      param_templates={}, _potential=Potential(), enable_projection=True)
    guidance = engine.TFGConfig(enable=True, rho=0.0, mu=0.0, eps_std=0.0, eps_batch=1, outer_steps=1,
                                inner_steps=0, projection_outer_steps=1, projection_inner_steps=1, terms=(term,))
    engine = engine.TFGEngine(guidance, device=torch.device("cpu"), dtype=torch.float32)
    monkeypatch.setattr(torch.backends.cuda.matmul, "allow_tf32", True)
    coords = torch.zeros(1, 4, 3)

    engine._project(coords, {}, step_i=0)
    engine._energy(coords, {}, t=0.5, step_i=0)
    engine._energy_and_grad(coords, {}, t=0.5, step_i=0)

    assert precisions == [False, False, False]
    assert torch.backends.cuda.matmul.allow_tf32 is True


def test_the_recorded_projection_replays_the_rounds_bitwise():
    torch = pytest.importorskip("torch")
    if not torch.cuda.is_available():
        pytest.skip("needs a GPU")
    config = _engine("protenix.tfg.config")
    engine = _engine("protenix.tfg.engine")

    class Potential:
        def _project(self, coords, feats, params):
            return (feats["pull"] - coords).clamp(-params["step"], params["step"])

        project = _project

    term = config.Term(name="PocketPotential", interval=1, weight=config.Constant(1.0),
                       param_templates={"step": 0.2, "softmin_lambda": config.ExponentialInterpolation(8.0, 0.0, -2.0)},
                       _potential=Potential(), enable_projection=True)
    guidance = engine.TFGConfig(enable=True, rho=0.0, mu=0.0, eps_std=0.0, eps_batch=1, outer_steps=1,
                                inner_steps=0, projection_outer_steps=1, projection_inner_steps=4, terms=(term,))
    device = torch.device("cuda")
    coords = torch.randn(2, 6, 3, device=device)
    feats = {"pull": torch.randn(2, 6, 3, device=device)}
    recorded = engine.TFGEngine(guidance, device=device, dtype=torch.float32)
    terms = list(recorded._projection_terms_sorted)

    with torch.no_grad():
        assert torch.equal(recorded._project(coords, feats, step_i=0), engine._projection_rounds(coords, feats, terms, 4))
        assert torch.equal(recorded._project(coords, feats, step_i=0), engine._projection_rounds(coords, feats, terms, 4))
        recorded._project(coords, {"pull": feats["pull"].clone()}, step_i=0)

    assert len(recorded._recorded) == 2


def _engine_with(update, templates=None, name="PairwiseDistancePotential"):
    torch = pytest.importorskip("torch")
    config = _engine("protenix.tfg.config")
    engine = _engine("protenix.tfg.engine")

    class Potential:
        def _project(self, coords, feats, params):
            return update(coords, feats, params)

        project = _project

        def energy(self, coords, feats, params=None):
            return coords[..., 0]

        def energy_and_grad(self, coords, feats, params=None):
            return coords[..., 0], coords

    term = config.Term(name=name, interval=1, weight=config.Constant(1.0),
                      param_templates=templates or {}, _potential=Potential(), enable_projection=True)
    guidance = engine.TFGConfig(enable=True, rho=0.0, mu=0.0, eps_std=0.0, eps_batch=1, outer_steps=1,
                                inner_steps=0, projection_outer_steps=1, projection_inner_steps=4, terms=(term,))
    return engine.TFGEngine(guidance, device=torch.device("cpu"), dtype=torch.float32)


def test_a_projection_that_reads_a_scheduled_parameter_is_refused():
    torch = pytest.importorskip("torch")
    config = _engine("protenix.tfg.config")
    scaling = _engine_with(lambda coords, feats, params: coords * params["step"],
                           {"step": config.ExponentialInterpolation(0.4, 0.1)})
    deciding = _engine_with(lambda coords, feats, params: coords if params["step"] else -coords,
                            {"step": config.ExponentialInterpolation(0.4, 0.1)})

    with pytest.raises(TypeError):
        scaling.project(torch.ones(1, 4, 3), {}, step_i=0, num_diffusion_steps=10)
    with pytest.raises(TypeError, match="a projection may not read a scheduled parameter"):
        deciding.project(torch.ones(1, 4, 3), {}, step_i=0, num_diffusion_steps=10)


def test_the_final_diffusion_step_projects_until_the_atoms_stop_moving():
    torch = pytest.importorskip("torch")
    calls = []

    def halve(coords, feats, params):
        calls.append(1)
        return -0.5 * coords

    instance = _engine_with(halve)
    coords = torch.ones(1, 4, 3)

    delta = instance.project(coords, {}, step_i=9, num_diffusion_steps=10)

    assert len(calls) == 12
    assert torch.allclose(delta, coords * (0.5 ** 12 - 1), atol=1e-6)

    instance.project(coords, {}, step_i=8, num_diffusion_steps=10)
    assert len(calls) == 16


def test_a_projection_that_never_settles_stops_after_a_bounded_number_of_passes():
    torch = pytest.importorskip("torch")
    calls = []

    def drift(coords, feats, params):
        calls.append(1)
        return coords

    engine = _engine("protenix.tfg.engine")
    _engine_with(drift).project(torch.ones(1, 4, 3), {}, step_i=9, num_diffusion_steps=10)

    assert len(calls) == 4 * engine._FINAL_PASSES


def test_the_last_diffusion_step_ends_on_the_projected_structure():
    torch = pytest.importorskip("torch")
    goal = torch.full((1, 4, 3), 0.4)
    clean = torch.zeros(1, 4, 3)
    noisy = clean + 0.01

    def settle(coords, feats, params):
        return goal - coords

    def diffuse(steps, step_i):
        return _engine_with(settle, name="ShiftPotential").step(
            lambda **kwargs: clean, x=noisy, t_hat=torch.tensor([0.02]), c_tau=torch.tensor([0.0]),
            step_scale_eta=1.5, step_i=step_i, num_diffusion_steps=steps, input_feature_dict={},
            s_inputs=None, s_trunk=None, z_trunk=None, pair_z=None, p_lm=None, c_l=None,
            chunk_size=None, inplace_safe=False, enable_efficient_fusion=False)

    with torch.no_grad():
        final, earlier = diffuse(1, 0), diffuse(2, 0)

    assert torch.equal(final, goal)
    assert torch.allclose(earlier, noisy - 1.5 * (noisy - goal))


@pytest.mark.parametrize("template", [False, True])
def test_joint_rotation_restores_the_pinned_frame_before_projection(monkeypatch, template):
    torch = pytest.importorskip("torch")
    engine = _engine("protenix.tfg.engine")
    rotation = torch.tensor([[0., 1., 0.], [-1., 0., 0.], [0., 0., 1.]])
    noisy = torch.arange(12, dtype=torch.float32).reshape(1, 4, 3)
    reference = noisy[0] + 5
    pin = torch.tensor([True, False, True, False])
    features = {"p2d_pin": pin, "p2d_ref": reference}
    if template:
        features["p2d_receptor_tokens"] = torch.tensor([0, 2])

    def denoise(**kwargs):
        x = kwargs["x_noisy"]
        torch.testing.assert_close(x, noisy @ rotation if template else noisy)
        return 2 * x

    def project(coords, feats, params):
        torch.testing.assert_close(coords[:, pin], reference[None, pin])
        torch.testing.assert_close(coords[:, ~pin], 2 * noisy[:, ~pin])
        return torch.zeros_like(coords)

    monkeypatch.setattr(engine, "augment_complex", lambda x: (x @ rotation, rotation))
    with torch.no_grad():
        result = _engine_with(project, name="ShiftPotential").step(
            denoise, x=noisy, t_hat=torch.tensor([0.02]), c_tau=torch.tensor([0.0]),
            step_scale_eta=1.5, step_i=0, num_diffusion_steps=1, input_feature_dict=features,
            s_inputs=None, s_trunk=None, z_trunk=None, pair_z=None, p_lm=None, c_l=None,
            chunk_size=None, inplace_safe=False, enable_efficient_fusion=False)
    torch.testing.assert_close(result, torch.where(pin[:, None], reference, 2 * noisy))


def test_disabling_guidance_under_a_pocket_is_refused(monkeypatch):
    with pytest.raises(RuntimeError, match="without an enforcement path"):
        _guidance(monkeypatch, PROTENIX_POCKET_GUIDANCE="1", PROTENIX_DISABLE_TFG="1")
    assert _guidance(monkeypatch, PROTENIX_DISABLE_TFG="1").enable is False


def test_model_modules_are_built_by_the_initialiser_only():
    tree = ast.parse((_VENDOR / "protenix" / "model" / "protenix.py").read_text())
    model = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Protenix")
    built = {"input_embedder", "diffusion_module", "confidence_head", "distogram_head", "pairformer_stack",
             "template_embedder", "msa_module", "constraint_embedder"}
    owners = {method.name for method in model.body if isinstance(method, ast.FunctionDef)
              for target in (node.targets[0] for node in method.body if isinstance(node, ast.Assign))
              if isinstance(target, ast.Attribute) and target.attr in built}
    assert owners == {"__init__"}
