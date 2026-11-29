import hashlib
import json

import numpy as np
from scipy.sparse.linalg import aslinearoperator, gmres

from src.runners.gate_cd_restart_checkpoint import make_restart_observer
from src.solvers.cartesian_gmres_checkpoint import first_step_field, solve_restart_cycles


def test_checkpoints_keep_right_gmres_restart_trajectory():
    rng = np.random.default_rng(223)
    a = np.diag(np.linspace(.3, 2., 19) + .2j) + np.diag(np.full(18,.4j),1)
    inv = np.diag(np.linspace(.55,1.25,19) - .1j)
    b = rng.normal(size=19) + 1j*rng.normal(size=19)
    target = aslinearoperator(a @ inv)
    original, revised, points = [], [], []
    x_ref, _ = gmres(target, b, rtol=1e-14, atol=0., restart=3, maxiter=8,
                     callback=original.append, callback_type="legacy")
    x, info = solve_restart_cycles(target, b, tolerance=1e-14, restart=3,
                                  max_steps=8, report=revised.append,
                                  evaluate=lambda step,y: points.append((step,y.copy())))
    assert info == 8 and [n for n,_ in points] == [3,6]
    np.testing.assert_allclose(revised, original, atol=2e-14)
    np.testing.assert_allclose(x, x_ref, atol=2e-14)
    v = b / np.linalg.norm(b)
    u1 = first_step_field(inv@v, target@v, b)
    assert abs(np.linalg.norm(a@u1-b)/np.linalg.norm(b) - original[0]) < 2e-14


def test_checkpoint_writes_physical_field_and_true_residual(tmp_path):
    events = []
    save = make_restart_observer(tmp_path, "source", "input",
                                 lambda *a, **kw: events.append((a,kw)))
    field = np.array([2+1j,3-2j]); residual = np.array([.1j,.2])
    save(30, field, residual, 4., {"status":"EVALUATED"})
    data = json.loads((tmp_path/"restart_030.json").read_text())
    stored = tmp_path/data["field_path"]
    np.testing.assert_array_equal(np.load(stored, allow_pickle=False),field)
    assert data["field_sha256"] == hashlib.sha256(stored.read_bytes()).hexdigest()
    assert data["true_relative_residual"] == np.linalg.norm(residual)/4.
    assert data["official_field"] is False and events


def test_physical_initial_field_uses_original_residual_scale():
    from scipy.sparse.linalg import splu
    from src.common.modes_3d import outgoing_port_modes_3d
    from src.solvers.cartesian_fft_pilot import incident_boundary_rhs, solve_pilot
    from src.solvers.cartesian_fft_direct_reference import assemble_reference
    from src.solvers.cartesian_nedelec import CartesianNedelec
    from src.test.test_cartesian_fft_background import settings

    cfg, geometry, axes = settings()
    space = CartesianNedelec(axes, 2, (cfg.kx, cfg.ky), **geometry)
    modes = outgoing_port_modes_3d(cfg)
    rhs = incident_boundary_rhs(space, cfg, modes)
    params = dict(admit=lambda *args, **kw: None, report=lambda msg: None)
    matrix, reduced, recover = assemble_reference(space, cfg, modes, rhs[:, None], **params)
    expected = recover(splu(matrix.tocsc()).solve(reduced[:, 0]), 0)
    donor = .8 * expected
    checkpoints = []
    result, field, _, residual = solve_pilot(
        space, cfg, modes, tolerance=1e-8, total_field=True,
        initial_physical_field=donor, initial_residual_expected=.2,
        observe_restart_field=lambda step, u, r, bnorm, ranks: checkpoints.append(
            (step, np.linalg.norm(r)/bnorm)), **params)
    assert abs(result["outer_residual_history"][0] - .2) < 1e-11
    assert checkpoints[0][0] == 1
    assert abs(checkpoints[0][1]-result["outer_residual_history"][1]) < 1e-10
    assert np.linalg.norm(residual)/np.linalg.norm(rhs) < 1e-8
    np.testing.assert_allclose(field, expected, rtol=2e-7, atol=2e-7)
