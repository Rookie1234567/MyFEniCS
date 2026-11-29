import numpy as np
import pytest

from src.common.modes_3d import outgoing_port_modes_3d
from src.solvers.cartesian_fft_background import FFTBackgroundInverse, FourierDtn
from src.solvers.cartesian_fft_pilot import (
    contrast_rhs, physical_surface_action, quadrature_apply,
)
from src.solvers.cartesian_nedelec import CartesianNedelec, relative_defect
from src.solvers.pstddm_model import make_cfg, stationary_grating_p2_spec


def settings():
    index = complex(.999, .00183)
    cfg = make_cfg("dtn", 2, model_spec=stationary_grating_p2_spec(13.5, index))
    geometry = dict(substrate_z=0., eps_air=1., eps_substrate=index**2,
                    block=((16.5, 33.5), (15., 35.), (0., 120.)),
                    eps_block=index**2, k0=cfg.k0)
    axes = ([0., 25., 50.], [0., 25., 50.], [-10., 0., 60., 120., 130.])
    return cfg, geometry, axes


def test_bloch_fft_blocks_cut_cell_action_and_full_background_recovery():
    cfg, geometry, axes = settings()
    space = CartesianNedelec(axes, 2, (cfg.kx, cfg.ky), **geometry)
    modes = outgoing_port_modes_3d(cfg)
    assert len(modes) == 612
    dtn = FourierDtn(space, cfg, modes)
    assert len(set((alias[0] for alias in dtn.aliases))) == 4
    assert all(any(g.material_corrections and cell in g.cells for g in space.groups)
               for cell in ((0, 0, 1), (1, 1, 2)))
    rng = np.random.default_rng(1234)
    trial = rng.standard_normal(space.size) + 1j*rng.standard_normal(space.size)
    np.testing.assert_allclose(space.from_sectors(space.to_sectors(trial)), trial, atol=1e-14)
    assert relative_defect(space.volume_apply(trial), quadrature_apply(space, trial)) < 1e-12
    fft_face = space.from_sectors(dtn.apply_in_sectors(space.to_sectors(trial)))
    assert relative_defect(fft_face, physical_surface_action(space, cfg, modes, trial)) < 1e-11
    inverse = FFTBackgroundInverse(space, dtn, layers_per_group=2)
    recovered = inverse.solve(trial)
    applied = space.volume_apply(recovered, epsilon=space.background_epsilon)
    applied += physical_surface_action(space, cfg, modes, recovered)
    assert relative_defect(applied, trial) < 1e-10
    assert all(block.group_factor_count == 2 for block in inverse.blocks.values())
    assert np.linalg.norm(contrast_rhs(space, cfg)) > 0


def test_nonuniform_transverse_grid_refused():
    cfg, geometry, axes = settings()
    with pytest.raises(ValueError, match="exactly uniform"):
        CartesianNedelec(([0., 22., 50.], *axes[1:]), 2, (cfg.kx, cfg.ky), **geometry)

def test_independent_two_rhs_direct_same_grid_recovers_full_volume_and_flux():
    from scipy.sparse.linalg import splu

    from src.solvers.cartesian_fft_direct_reference import assemble_reference
    from src.solvers.cartesian_fft_pilot import incident_boundary_rhs, modal_observables

    cfg, geometry, axes = settings()
    space = CartesianNedelec(axes, 2, (cfg.kx, cfg.ky), **geometry)
    modes = outgoing_port_modes_3d(cfg)
    contrast = contrast_rhs(space, cfg)
    incident = incident_boundary_rhs(space, cfg, modes)
    assert relative_defect(contrast, incident) > 0.1
    rhs = np.column_stack((contrast, incident))
    matrix, reduced_rhs, recover = assemble_reference(
        space, cfg, modes, rhs, admit=lambda *args, **kwargs: None, report=lambda _: None,
    )
    coefficients = splu(matrix.tocsc()).solve(reduced_rhs)
    for i in (0, 1):
        full = recover(coefficients[:, i], i)
        true_action = quadrature_apply(space, full) + physical_surface_action(space, cfg, modes, full)
        assert relative_defect(true_action, rhs[:, i]) <= 1e-10
    power = modal_observables(space, FourierDtn(space, cfg, modes),
                             recover(coefficients[:, 1], 1), total_field=True)
    assert abs(power["energy_defect"]) <= 1e-10

def test_direct_csr_explicit_zeros_removed_before_mumps_borrow_but_tiny_entries_kept():
    from scipy.sparse import csr_matrix
    from src.solvers.cartesian_fft_direct_reference import canonical_direct_csr
    from src.solvers.pstddm_bounded_aux_factor import _borrow_canonical_csr

    small = np.nextafter(0., 1.)
    matrix = csr_matrix((np.array([3.+1j, 0.j, small+0.j, 1.-1j]),
                         np.array([0, 1, 0, 1], dtype=np.int32),
                         np.array([0, 2, 4], dtype=np.int32)), shape=(2, 2))
    with pytest.raises(ValueError, match="nonzero"):
        _borrow_canonical_csr(matrix)
    assert canonical_direct_csr(matrix) == 1
    assert _borrow_canonical_csr(matrix) is matrix
    assert matrix[1, 0] == small
    matrix.data[-1] = np.inf
    with pytest.raises(ValueError, match="nonfinite"):
        canonical_direct_csr(matrix)
    with pytest.raises(ValueError, match="finite"):
        _borrow_canonical_csr(matrix)


def test_resident_archive_reuses_exact_blocks_without_refactoring_or_online_reads(tmp_path, monkeypatch):
    from src.solvers import cartesian_fft_streamed_bank as bank
    from src.solvers.cartesian_fft_background import LayeredBackgroundVolume, VerticalBlock
    from src.solvers.cartesian_fft_pilot import refine_background_once

    cfg, geometry, axes = settings()
    space = CartesianNedelec(axes, 2, (cfg.kx, cfg.ky), **geometry)
    dtn = FourierDtn(space, cfg, outgoing_port_modes_3d(cfg))
    keys = tuple(zip(np.diff(axes[2]), (.9999+.001j, .9998+.001j, .9997+.001j, 1.+.001j), strict=True))
    background = LayeredBackgroundVolume(space, keys)
    options = dict(admit=lambda *args, **kwargs: None, report=lambda _: None,
                   consumer_identity={"fixture": True})
    root = tmp_path / "bank"
    monkeypatch.setattr(bank, "DISK_RESERVE_BYTES", 0)
    streamed = bank.StreamedFFTBackgroundInverse(space, dtn, keys, root, **options)
    digest = bank.file_hash(root / "bank_complete.json")

    def unexpected_call(*args, **kwargs):
        pytest.fail("Reopening the archive must use the stored factors for every solve")

    monkeypatch.setattr(VerticalBlock, "__init__", unexpected_call)
    with pytest.raises(ValueError, match="required complete archive manifest"):
        bank.StreamedFFTBackgroundInverse(space, dtn, keys, root, read_only=True,
                                          resident_complete_sha256="0"*64, **options)
    resident = bank.StreamedFFTBackgroundInverse(space, dtn, keys, root, read_only=True,
                                                 resident_complete_sha256=digest, **options)
    assert resident.reopened_count == space.nsectors and resident.built_count == 0
    monkeypatch.setattr(resident, "_read_pack", unexpected_call)

    streamed_readonly = bank.StreamedFFTBackgroundInverse(
        space, dtn, keys, root, read_only=True, required_complete_sha256=digest, **options
    )
    assert streamed_readonly.reopened_count == space.nsectors and streamed_readonly.built_count == 0


    def apply_background(field):
        return background.apply(field) + dtn.apply_explicit_modes(field)

    rng = np.random.default_rng(77)
    for _ in range(2):
        rhs = rng.normal(size=space.size) + 1j*rng.normal(size=space.size)
        expected = refine_background_once(streamed.solve(rhs), rhs, apply_background, streamed.solve)
        actual = refine_background_once(resident.solve(rhs), rhs, apply_background, resident.solve)
        np.testing.assert_array_equal(actual, expected)
        streamed_result = refine_background_once(
            streamed_readonly.solve(rhs), rhs, apply_background, streamed_readonly.solve
        )
        np.testing.assert_array_equal(streamed_result, expected)
        assert relative_defect(apply_background(actual), rhs) < 1e-10
    assert resident.evidence()["logical_pack_read_bytes"] == 0
    streamed_evidence = streamed_readonly.evidence()
    assert streamed_evidence["max_live_factor_q"] == 1
    assert streamed_evidence["sweeps"] == 4 and streamed_evidence["qwise_sweeps"] == 0
    assert streamed_evidence["logical_pack_read_bytes"] == 4*streamed_evidence["complete_pack_bytes"]
    data_path = next(root.glob("q_*.npz"))
    data_path.rename(data_path.with_suffix(".missing"))
    with pytest.raises(FileNotFoundError, match="required complete archive"):
        bank.StreamedFFTBackgroundInverse(space, dtn, keys, root, read_only=True,
                                          required_complete_sha256=digest, **options)
