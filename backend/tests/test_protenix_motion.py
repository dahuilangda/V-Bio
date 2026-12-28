from __future__ import annotations

import importlib
import math
import sys
from pathlib import Path

import pytest

_VENDOR = Path(__file__).resolve().parents[2] / "vendor" / "protenix-source"
_EDGE = 1.5 / 3 ** 0.5
_BUFFERS = {"bond_buffer": 0.0, "angle_buffer": 0.0, "clash_buffer": 0.0}


def _engine(name: str):
    pytest.importorskip("torch")
    saved = sys.path[:]
    sys.path.insert(0, str(_VENDOR))
    try:
        return importlib.import_module(name)
    finally:
        sys.path[:] = saved


def _chain(torch, anchor: bool = False, turns: bool = False):
    """Atoms 0-1-2-3-4 with a side chain 5-6-7 on the tetrahedral centre 2; the
    pinned atom 8 bonds to atom 0 when ``anchor`` is set."""
    points = torch.tensor([
        [1.766, -0.334, 0.866], [_EDGE, _EDGE, _EDGE], [0.0, 0.0, 0.0],
        [_EDGE, -_EDGE, -_EDGE], [0.866, 0.334, 0.034],
        [-_EDGE, _EDGE, -_EDGE], [-1.766, -0.334, -0.866], [-1.766, -0.334, 0.634],
        [40.0, 40.0, 40.0],
    ])
    bonds = [(0, 1), (1, 2), (2, 3), (3, 4), (2, 5), (5, 6), (6, 7)] + ([(0, 8)] if anchor else [])
    rotatable = [False, False, False, False, True, True, False] + ([turns] if anchor else [])
    free = torch.ones(9)
    free[8] = 0.0
    return points, free, torch.tensor(bonds).T, torch.tensor(rotatable)


def _geometry(torch, points, bonds):
    neighbours: dict[int, set[int]] = {}
    for first, second in bonds.T.tolist():
        neighbours.setdefault(first, set()).add(second)
        neighbours.setdefault(second, set()).add(first)
    lengths = torch.stack([torch.linalg.vector_norm(points[first] - points[second])
                           for first, second in bonds.T.tolist()])
    cosine = torch.stack([
        torch.dot(points[first] - points[centre], points[second] - points[centre])
        / (torch.linalg.vector_norm(points[first] - points[centre])
           * torch.linalg.vector_norm(points[second] - points[centre]))
        for centre, outer in neighbours.items() for first in outer for second in outer if first < second])
    return lengths, cosine


def _assert_isometry(torch, before, after, bonds):
    first, second = _geometry(torch, before, bonds), _geometry(torch, after, bonds)
    assert torch.allclose(first[0], second[0], atol=1e-4)
    assert torch.allclose(first[1], second[1], atol=1e-4)


def test_the_chain_moves_as_a_rigid_body_and_turns_the_distal_side_of_rotatable_bonds():
    torch = pytest.importorskip("torch")
    motion = _engine("protenix.tfg.motion")
    points, free, bonds, rotatable = _chain(torch)
    space = motion.MotionSpace(free, bonds, rotatable, None)

    assert [group.tolist() for group in space.groups] == [list(range(8))]
    assert [(int(pivot), int(end), moved.tolist()) for pivot, end, moved in space.torsions] == [
        (2, 5, [6, 7]), (5, 6, [7])]
    assert space.reflections == []

    theta = torch.randn(8, generator=torch.Generator().manual_seed(7))
    moved = space.displace(points, theta)
    _assert_isometry(torch, points, moved, bonds)
    assert torch.equal(moved[8], points[8])


def test_a_free_atom_bonded_to_a_pinned_one_anchors_its_chain():
    torch = pytest.importorskip("torch")
    motion = _engine("protenix.tfg.motion")
    points, free, bonds, rotatable = _chain(torch, anchor=True)
    space = motion.MotionSpace(free, bonds, rotatable, None)

    assert space.groups == []
    assert space.anchored.tolist() == [True] + [False] * 7
    assert [(int(pivot), int(end), moved.tolist()) for pivot, end, moved in space.torsions] == [
        (2, 5, [6, 7]), (5, 6, [7])]

    theta = torch.randn(2, generator=torch.Generator().manual_seed(11))
    moved = space.displace(points, theta)
    _assert_isometry(torch, points, moved, bonds)


def test_the_anchor_bond_turns_the_whole_free_chain():
    torch = pytest.importorskip("torch")
    motion = _engine("protenix.tfg.motion")
    points, free, bonds, rotatable = _chain(torch, anchor=True, turns=True)
    space = motion.MotionSpace(free, bonds, rotatable, None)

    assert space.groups == []
    assert (int(space.torsions[-1][0]), int(space.torsions[-1][1]),
            space.torsions[-1][2].tolist()) == (0, 8, [1, 2, 3, 4, 5, 6, 7])

    theta = torch.randn(3, generator=torch.Generator().manual_seed(13))
    moved = space.displace(points, theta)
    _assert_isometry(torch, points, moved, bonds)
    assert torch.equal(moved[8], points[8])


def test_a_batch_of_samples_moves_like_its_members_alone():
    torch = pytest.importorskip("torch")
    potentials = _engine("protenix.tfg.potentials")
    motion = _engine("protenix.tfg.motion")
    points, free, bonds, rotatable = _chain(torch)
    points[8] = points[7] + torch.tensor([2.0, 0.0, 0.0])
    space = motion.MotionSpace(free, bonds, rotatable, None)
    batch = points.repeat(4, 1, 1) + 0.3 * torch.randn(4, 9, 3, generator=torch.Generator().manual_seed(5))
    index = torch.tensor([[7], [8]])
    value, grad = potentials._distance_value_and_grad(batch, index, True)
    mask = torch.tensor([[True], [False], [True], [True]])

    delta = space.project(batch, index, value - 2.6, grad, mask)

    assert torch.equal(delta[1], torch.zeros(9, 3))
    for sample in (0, 2, 3):
        alone = space.project(batch[sample], index, (value - 2.6)[sample], grad[sample], mask[sample])
        assert torch.allclose(delta[sample], alone, atol=1e-4)
        _assert_isometry(torch, batch[sample], batch[sample] + delta[sample], bonds)

    theta = torch.randn(4, 8, generator=torch.Generator().manual_seed(17))
    for sample in range(4):
        _assert_isometry(torch, batch[sample], space.displace(batch[sample], theta[sample]), bonds)


def test_the_solver_projects_every_sample_on_its_own_active_rows():
    torch = pytest.importorskip("torch")
    potentials = _engine("protenix.tfg.potentials")
    coords = torch.randn(4, 9, 3, generator=torch.Generator().manual_seed(5))
    index = torch.tensor([[0, 2, 4, 6], [1, 3, 5, 8]])
    value, grad = potentials._distance_value_and_grad(coords, index, True)
    mask = torch.tensor([[True, False, True, False], [False] * 4, [True] * 4, [False, True, False, True]])

    delta = potentials._solve_constraint_projection(coords, index, value - 1.5, grad, mask)

    assert torch.equal(delta[1], torch.zeros(9, 3))
    for sample in (0, 2, 3):
        alone = potentials._solve_constraint_projection(
            coords[sample], index, (value - 1.5)[sample], grad[sample], mask[sample])
        assert torch.allclose(delta[sample], alone, atol=1e-5)
    pinned = potentials._solve_constraint_projection(
        coords, index, value - 1.5, grad, mask, free=torch.tensor([1.0] * 8 + [0.0]))

    assert torch.equal(pinned[:, 8], torch.zeros(4, 3))
    assert torch.allclose(pinned[0], delta[0], atol=1e-5)
    assert torch.allclose(pinned[3, 6], 2 * delta[3, 6], atol=1e-5)


def _buried(torch):
    potentials = _engine("protenix.tfg.potentials")
    points, free, bonds, rotatable = _chain(torch)
    points[8] = points[7] + torch.tensor([2.0, 0.0, 0.0])
    index = torch.tensor([[7], [8]])
    value, grad = potentials._distance_value_and_grad(points, index, True)
    space = _engine("protenix.tfg.motion").MotionSpace(free, bonds, rotatable, None)
    delta = space.project(points, index, value - 2.6, grad, value < 2.6)
    return potentials, points, bonds, index, delta


def test_a_buried_pair_is_relieved_on_the_degrees_of_freedom():
    torch = pytest.importorskip("torch")
    potentials, points, bonds, index, delta = _buried(torch)
    moved = points + delta

    assert float(potentials._distance_value_and_grad(moved, index, False)[0]) == pytest.approx(2.6, abs=1e-2)
    assert torch.equal(delta[8], torch.zeros(3))
    _assert_isometry(torch, points, moved, bonds)


def test_the_most_violated_pairs_are_relieved_however_many_pairs_are_offered():
    torch = pytest.importorskip("torch")
    potentials = _engine("protenix.tfg.potentials")
    motion = _engine("protenix.tfg.motion")
    points, free, bonds, rotatable = _chain(torch)
    points[8] = points[7] + torch.tensor([2.0, 0.0, 0.0])
    space = motion.MotionSpace(free, bonds, rotatable, None)
    index = torch.tensor([[7] + [0] * 600, [8] + [1] * 600])
    value, grad = potentials._distance_value_and_grad(points, index, True)
    mask = torch.tensor([True] + [False] * 600)

    delta = space.project(points, index, torch.where(mask, value - 2.6, value), grad, mask)

    moved = points + delta
    assert float(potentials._distance_value_and_grad(moved, index[:, :1], False)[0]) == pytest.approx(2.6, abs=1e-2)
    _assert_isometry(torch, points, moved, bonds)


def test_the_guard_step_does_not_depend_on_rounding():
    torch = pytest.importorskip("torch")
    potentials = _engine("protenix.tfg.potentials")
    motion = _engine("protenix.tfg.motion")
    points, free, bonds, rotatable = _chain(torch)
    points[8] = points[7] + torch.tensor([2.0, 0.0, 0.0])
    index = torch.tensor([[7], [8]])
    steps = []
    for dtype in (torch.float32, torch.float64):
        coords = points.to(dtype)
        space = motion.MotionSpace(free.to(dtype), bonds, rotatable, None)
        value, grad = potentials._distance_value_and_grad(coords, index, True)
        steps.append(space.project(coords, index, value - 2.6, grad, value < 2.6))

    assert torch.allclose(steps[0], steps[1].float(), atol=1e-4)


def test_a_pair_no_degree_of_freedom_can_separate_is_left_alone():
    torch = pytest.importorskip("torch")
    potentials = _engine("protenix.tfg.potentials")
    points, free, bonds, rotatable = _chain(torch)
    index = torch.tensor([[0], [1]])
    value, grad = potentials._distance_value_and_grad(points, index, True)
    space = _engine("protenix.tfg.motion").MotionSpace(free, bonds, rotatable, None)

    delta = space.project(points, index, value - 2.6, grad, value < 2.6)

    assert torch.equal(delta, torch.zeros_like(points))


def _chiral(torch, backbone=None):
    points, free, bonds, rotatable = _chain(torch)
    feats = {
        "chiral_index": torch.tensor([[1], [3], [5], [2]]),
        "chiral_orientation": torch.tensor([1.0]),
        "asym_id": torch.tensor([1]),
        "atom_to_token_idx": torch.zeros(9, dtype=torch.long),
        "p2d_free": free,
        "p2d_bonds": bonds,
        "p2d_rotatable": rotatable,
    }
    if backbone is not None:
        feats["p2d_backbone"] = backbone
    return points, bonds, feats


def test_an_inverted_centre_is_restored_by_mirroring_its_smallest_off_backbone_branch():
    torch = pytest.importorskip("torch")
    potentials = _engine("protenix.tfg.potentials")
    points, bonds, feats = _chiral(torch)
    space = _engine("protenix.tfg.motion").MotionSpace(
        feats["p2d_free"], feats["p2d_bonds"], feats["p2d_rotatable"], feats["chiral_index"])
    assert [(row, list(plane), branch.tolist()) for row, plane, branch in space.reflections] == [
        (0, [2, 3, 5], [0, 1])]

    assert float(_signed(torch, potentials, points, feats["chiral_index"])) == pytest.approx(-35.264, abs=0.01)
    delta = potentials.ChiralAtomPotential()._project(points, feats, {"buffer": 0.34906, "scale_x": True})

    after = float(_signed(torch, potentials, points + delta, feats["chiral_index"]))
    assert after == pytest.approx(35.264, abs=1e-3)
    assert torch.equal(delta[2:], torch.zeros_like(delta[2:]))
    _assert_isometry(torch, points, points + delta, bonds)


def _signed(torch, potentials, coords, index):
    phi = potentials._dihedral_value_and_grad(coords, index, False)[0]
    return float(torch.rad2deg(phi)[0])


def _mirror(torch, coords, plane, branch):
    centre = coords[plane[0]]
    normal = torch.linalg.cross(coords[plane[1]] - centre, coords[plane[2]] - centre)
    shift = coords[branch] - centre
    coords[branch] = shift - 2.0 * (shift @ normal / (normal @ normal))[:, None] * normal + centre


def test_nested_centres_are_restored_like_one_row_at_a_time():
    torch = pytest.importorskip("torch")
    potentials = _engine("protenix.tfg.potentials")
    edge = 0.8
    points = torch.tensor([
        [2 * edge, edge, 2 * edge], [edge, edge, edge], [0.0, 0.0, 0.0], [edge, -edge, -edge],
        [2 * edge, -2 * edge, -edge], [-edge, edge, -edge], [-2 * edge, 2 * edge, -2 * edge],
        [-edge, 3 * edge, -3 * edge], [-3 * edge, edge, -3 * edge], [-3 * edge, 3 * edge, -edge],
    ])
    bonds = torch.tensor([(0, 1), (1, 2), (2, 3), (3, 4), (2, 5), (5, 6), (6, 7), (6, 8), (6, 9)]).T
    rotatable = torch.zeros(bonds.shape[1], dtype=torch.bool)
    index = torch.tensor([[1, 5], [3, 7], [5, 8], [2, 6]])
    orientation = torch.where(
        potentials._dihedral_value_and_grad(points, index, False)[0] < 0, -1.0, 1.0)
    backbone = torch.tensor([True] * 5 + [False] * 5)
    feats = {
        "chiral_index": index,
        "chiral_orientation": orientation,
        "asym_id": torch.tensor([1]),
        "atom_to_token_idx": torch.zeros(10, dtype=torch.long),
        "p2d_free": torch.ones(10),
        "p2d_bonds": bonds,
        "p2d_rotatable": rotatable,
        "p2d_backbone": backbone,
    }
    space = _engine("protenix.tfg.motion").MotionSpace(
        feats["p2d_free"], bonds, rotatable, index, backbone, orientation)
    assert [(row, list(plane), branch.tolist()) for row, plane, branch in space.reflections] == [
        (0, [2, 1, 3], [5, 6, 7, 8, 9]), (1, [6, 5, 8], [7])]
    assert [int(level.index.shape[1]) for level in space.reflection_levels] == [1, 1]

    def inverted(state):
        return [float(_signed(torch, potentials, state, index[:, row:row + 1])) * float(orientation[row]) < 0.0
                for row in range(index.shape[1])]

    inner, outer = points.clone(), points.clone()
    _mirror(torch, inner, (6, 5, 8), [7])
    _mirror(torch, outer, (2, 1, 3), [5, 6, 7, 8, 9])
    both = outer.clone()
    _mirror(torch, both, (6, 5, 8), [7])
    states = torch.stack([points, inner, outer, both])
    assert [inverted(state) for state in states] == [[False, False], [False, True], [True, True], [True, False]]

    expected = states.clone()
    for row, plane, branch in space.reflections:
        for state in expected:
            if float(_signed(torch, potentials, state, index[:, row:row + 1])) * float(orientation[row]) < 0.0:
                _mirror(torch, state, plane, branch.tolist())

    delta = potentials.ChiralAtomPotential()._project(states, feats, {"buffer": 0.34906, "scale_x": True})

    assert torch.allclose(states + delta, expected, atol=1e-5)
    assert torch.equal(delta[0], torch.zeros_like(delta[0]))
    assert [inverted(state) for state in states + delta] == [[False, False]] * 4


def test_an_unreachable_system_takes_the_damped_step():
    torch = pytest.importorskip("torch")
    potentials = _engine("protenix.tfg.potentials")
    coords = torch.zeros(3, 3, 3)
    coords[:, :, 0] = torch.tensor([0.0, 1.0, 2.0])
    coords[0, 2, 1] = 1.0
    index = torch.tensor([[0, 1, 0], [1, 2, 2]])
    value, grad = potentials._distance_value_and_grad(coords, index, True)
    target = torch.tensor([[1.1, 1.5, 2.1], [1.5, 1.5, 1.0], [1.5, 1.5, 1.0]])
    live = torch.ones(3, 3, dtype=torch.bool)

    delta = potentials._solve_constraint_projection(coords, index, value - target, grad, live)

    after = potentials._distance_value_and_grad(coords + delta, index, False)[0]
    residual = (value - target).pow(2).sum(dim=-1)
    assert ((after - target).pow(2).sum(dim=-1) < residual).all()
    assert float(delta[1:].abs().max()) < 0.5
    for sample in range(3):
        alone = potentials._solve_constraint_projection(
            coords[sample], index, (value - target)[sample], grad[sample], live[sample])
        assert torch.allclose(delta[sample], alone, atol=1e-6)


def test_a_centre_on_the_backbone_keeps_the_linearized_projection():
    torch = pytest.importorskip("torch")
    potentials = _engine("protenix.tfg.potentials")
    backbone = torch.tensor([True] * 8 + [False])
    points, bonds, feats = _chiral(torch, backbone)
    space = _engine("protenix.tfg.motion").MotionSpace(
        feats["p2d_free"], feats["p2d_bonds"], feats["p2d_rotatable"], feats["chiral_index"], backbone)
    assert space.reflections == []

    moved = points
    for _ in range(30):
        moved = moved + potentials.ChiralAtomPotential()._project(
            moved, feats, {"buffer": 0.34906, "scale_x": True})

    assert float(_signed(torch, potentials, moved, feats["chiral_index"])) >= 20.0 - 1e-3


def test_the_deep_burial_guard_moves_the_free_chain_and_keeps_its_geometry():
    torch = pytest.importorskip("torch")
    potentials = _engine("protenix.tfg.potentials")
    points, free, bonds, rotatable = _chain(torch)
    points[8] = points[7] + torch.tensor([2.2, 0.0, 0.0])
    element = torch.zeros(9, 118)
    element[:, 5] = 1.0
    feats = {
        "pairwise_distance_index": torch.tensor([[7], [8]]),
        "pairwise_distance_upper_bound": torch.tensor([1e3]),
        "pairwise_distance_lower_bound": torch.tensor([3.1]),
        "pairwise_distance_is_bond": torch.tensor([0.0]),
        "pairwise_distance_is_angle": torch.tensor([0.0]),
        "ref_element": element,
        "p2d_free": free,
        "p2d_bonds": bonds,
        "p2d_rotatable": rotatable,
    }

    delta = potentials.ClashPotential().project(points, feats)
    moved = points + delta

    index = feats["pairwise_distance_index"]
    assert float(potentials._distance_value_and_grad(moved, index, False)[0]) == pytest.approx(3.1, abs=1e-2)
    assert torch.equal(delta[8], torch.zeros(3))
    _assert_isometry(torch, points, moved, bonds)


def _open_ring(step, copies=1):
    """Six atoms on an arc at 1.5 A steps with every bond and angle satisfied; ``step`` sets the end gap."""
    torch = pytest.importorskip("torch")
    potentials = _engine("protenix.tfg.potentials")
    radius = 0.75 / math.sin(math.radians(step) / 2)
    angles = torch.arange(6, dtype=torch.float32) * math.radians(step)
    points = torch.stack([radius * torch.cos(angles), radius * torch.sin(angles), torch.zeros(6)], dim=-1)
    span = float(2 * radius * math.sin(math.radians(step)))
    bonds = torch.tensor([[0, 1, 2, 3, 4], [1, 2, 3, 4, 5]])
    element = torch.zeros(6, 118)
    element[:, 6] = 1.0
    feats = {
        "pairwise_distance_index": torch.cat([bonds, torch.tensor([[0, 1, 2, 3], [2, 3, 4, 5]]),
                                             torch.tensor([[0], [5]]).repeat(1, copies)], dim=1),
        "pairwise_distance_upper_bound": torch.tensor([1.54] * 5 + [span + 0.04] * 4 + [1e3] * copies),
        "pairwise_distance_lower_bound": torch.tensor([1.46] * 5 + [span - 0.04] * 4 + [3.0] * copies),
        "pairwise_distance_is_bond": torch.tensor([1.0] * 5 + [0.0] * (4 + copies)),
        "pairwise_distance_is_angle": torch.tensor([0.0] * 5 + [1.0] * 4 + [0.0] * copies),
        "ref_element": element,
        "p2d_free": torch.ones(6),
        "p2d_bonds": bonds,
        "p2d_rotatable": torch.zeros(5, dtype=torch.bool),
    }
    return potentials, points, feats


def test_an_overlap_inside_a_rigid_chain_is_opened_while_its_bonds_hold():
    torch = pytest.importorskip("torch")
    potentials, points, feats = _open_ring(60.0)
    clash, pairwise = potentials.ClashPotential(), potentials.PairwiseDistancePotential()
    assert float(potentials._distance_value_and_grad(points, torch.tensor([[0], [5]]), False)[0]) == pytest.approx(1.5)

    coords = points
    for _ in range(40):
        coords = coords + clash.project(coords, feats, _BUFFERS)
        coords = coords + pairwise.project(coords, feats, _BUFFERS)

    gap = float(potentials._distance_value_and_grad(coords, torch.tensor([[0], [5]]), False)[0])
    lengths = potentials._distance_value_and_grad(coords, feats["p2d_bonds"], False)[0]
    assert gap == pytest.approx(3.0, abs=0.05)
    assert torch.all(lengths > 1.455) and torch.all(lengths < 1.545)


def test_the_local_relief_moves_only_the_overlapping_atoms_and_never_farther_than_its_step():
    torch = pytest.importorskip("torch")
    potentials, points, feats = _open_ring(60.0)

    delta = potentials.ClashPotential().project(points, feats)

    assert torch.equal(delta[2:4], torch.zeros(2, 3))
    assert float(delta.norm(dim=-1).max()) == pytest.approx(potentials._RELIEF_STEP, abs=1e-5)


def test_satisfied_steric_floors_leave_the_structure_alone():
    torch = pytest.importorskip("torch")
    potentials, points, feats = _open_ring(44.0)

    assert torch.equal(potentials.ClashPotential().project(points, feats), torch.zeros_like(points))


def _zigzag(torch, atoms):
    """``atoms`` on a straight zig-zag of 1.5 A bonds with every angle equal."""
    potentials = _engine("protenix.tfg.potentials")
    rise = 1.5 * math.cos(math.radians(35.0))
    ordinal = torch.arange(atoms)
    points = torch.stack([ordinal * rise, torch.where(ordinal % 2 == 0, 0.86, -0.86), torch.zeros(atoms)], dim=-1)
    span = float(torch.linalg.vector_norm(points[2] - points[0]))
    bonds = torch.stack([ordinal[:-1], ordinal[1:]])
    angles = torch.stack([ordinal[:-2], ordinal[2:]])
    element = torch.zeros(atoms, 118)
    element[:, 6] = 1.0
    feats = {
        "pairwise_distance_index": torch.cat([bonds, angles], dim=1),
        "pairwise_distance_upper_bound": torch.tensor([1.54] * (atoms - 1) + [span + 0.04] * (atoms - 2)),
        "pairwise_distance_lower_bound": torch.tensor([1.46] * (atoms - 1) + [span - 0.04] * (atoms - 2)),
        "pairwise_distance_is_bond": torch.tensor([1.0] * (atoms - 1) + [0.0] * (atoms - 2)),
        "pairwise_distance_is_angle": torch.tensor([0.0] * (atoms - 1) + [1.0] * (atoms - 2)),
        "ref_element": element,
        "p2d_free": torch.ones(atoms),
        "p2d_bonds": bonds,
        "p2d_rotatable": torch.zeros(atoms - 1, dtype=torch.bool),
    }
    return potentials, points, feats


def _separate_pairs(torch, groups, samples):
    potentials, points, feats = _zigzag(torch, groups * 2)
    feats["p2d_bonds"] = feats["p2d_bonds"][:, ::2]
    feats["p2d_rotatable"] = feats["p2d_rotatable"][::2]
    return potentials, points.repeat(samples, 1, 1), feats


@pytest.mark.parametrize("build,recorded", [
    (lambda torch: _open_ring(60.0, 1), True),
    (lambda torch: _open_ring(60.0, 3000), True),
    (lambda torch: _zigzag(torch, 400), True),
    (lambda torch: _separate_pairs(torch, 22, 5), False),
    (lambda torch: _separate_pairs(torch, 4, 17), False),
])
def test_cuda_projection_matches_eager_rounds(build, recorded):
    torch = pytest.importorskip("torch")
    if not torch.cuda.is_available():
        pytest.skip("needs a GPU")
    config = _engine("protenix.tfg.config")
    engine = _engine("protenix.tfg.engine")
    potentials, points, feats = build(torch)
    device = torch.device("cuda")
    feats = {name: value.to(device) for name, value in feats.items()}
    coords = points.to(device)
    terms = tuple(
        config.Term(name=name, interval=1, weight=config.Constant(0.0), param_templates=dict(_BUFFERS),
                    _potential=cls(), enable_projection=True)
        for name, cls in (("ClashPotential", potentials.ClashPotential),
                         ("PairwiseDistancePotential", potentials.PairwiseDistancePotential)))
    guidance = engine.TFGConfig(enable=True, rho=0.0, mu=0.0, eps_std=0.0, eps_batch=1, outer_steps=1,
                                inner_steps=0, projection_outer_steps=1, projection_inner_steps=3, terms=terms)
    instance = engine.TFGEngine(guidance, device=device, dtype=torch.float32)
    with torch.no_grad():
        expected = engine._projection_rounds(coords, feats, list(instance._projection_terms_sorted), 3)
        assert torch.equal(instance._project(coords, feats, step_i=0), expected)
        assert torch.equal(instance._project(coords, feats, step_i=0), expected)
        assert bool(instance._recorded) == recorded
