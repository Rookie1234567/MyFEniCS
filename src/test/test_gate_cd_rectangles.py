"""Specific tests for exact label import and more-than-one material per FE cell."""

import numpy as np
import pytest

from src.geometry.gate_cd_rectangles import MATERIAL_NAMES, layer_rectangles, material_labels
from src.solvers.cartesian_nedelec import CartesianNedelec, MaterialBox, relative_defect
from src.solvers.cartesian_fft_pilot import quadrature_apply
from src.solvers.cartesian_fft_direct_reference import independent_local_matrix


def test_exact_label_encoding_and_spatial_order_for_pixel_rectangles():
    labels = np.array([[1, 1, 0, 4, 4], [1, 1, 0, 4, 4],
                       [3, 3, 0, 2, 2], [3, 0, 0, 2, 2]], dtype=np.uint8)
    names = {name: {"delta": i/1970., "beta": i/57619.} for i, name in enumerate(MATERIAL_NAMES)}
    names["Si_poly"] = names["Si"]
    old_delta = np.array([names[name]["delta"] for name in MATERIAL_NAMES], dtype=np.float32)
    old_beta = np.array([names[name]["beta"] for name in MATERIAL_NAMES], dtype=np.float32)
    d, b = old_delta[labels].astype(np.float64), old_beta[labels].astype(np.float64)
    rebuilt = np.zeros_like(labels)
    for ix, jx, iy, jy, code in layer_rectangles(material_labels(d, b, names)):
        assert not np.any(rebuilt[ix:jx, iy:jy])
        rebuilt[ix:jx, iy:jy] = code
    np.testing.assert_array_equal(rebuilt, labels)
    d[0, 0] += 1e-11
    with pytest.raises(ValueError, match="no exact named"):
        material_labels(d, b, names)


def test_two_material_boxes_share_cell_without_merging_epsilon_or_integrals():
    a = MaterialBox("film", .8+.1j, ((1., 3.), (1., 4.), (.25, 2.)))
    b = MaterialBox("fin", .95+.02j, ((2., 4.), (1., 3.), (2., 4.)))
    axes = ([0., 5., 10.], [0., 5., 10.], [0., 5., 7.])
    space = CartesianNedelec(axes, 3, (.137, .42), eps_air=1., k0=.55, materials=(a, b))
    group = next(g for g in space.groups if (0, 0, 0) in g.cells)
    assert len(group.material_corrections) == 2
    assert space.material_fractions == {"film": 10.5/700, "fin": 8./700}
    rng = np.random.default_rng(151)
    u = rng.normal(size=space.size)+1j*rng.normal(size=space.size)
    direct = np.zeros_like(u)
    for group in space.groups:
        local = group.phases*u[group.indices]
        out = local @ independent_local_matrix(space, group).T
        np.add.at(direct, group.indices, group.phases.conj()*out)
    actual = space.volume_apply(u)
    assert relative_defect(actual, direct) < 1e-12
    assert relative_defect(actual, quadrature_apply(space, u)) < 1e-12


def test_two_real_gate_cd_inventories_resolve_through_frozen_dat_parser():
    from pathlib import Path
    from src.io.input_loader import load_dat_input
    from src.runners.gate_cd_cartesian_fft import (
        DIRECT_CASE, DIRECT_RETRY_CASE, ITERATIVE_CASE, validate_input,
    )

    inputs = Path(__file__).resolve().parents[2] / "input/pstddm_p6_convergence_workstation"
    for case in (DIRECT_CASE, DIRECT_RETRY_CASE, ITERATIVE_CASE):
        loaded = load_dat_input(inputs/f"{case}.dat")
        document = validate_input(loaded.document)
        assert document["case_id"] == case
        assert document["dtn_mode_count"] == 748
