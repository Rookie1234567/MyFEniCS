import json
from pathlib import Path
import tempfile
from time import monotonic
from unittest.mock import patch

import numpy as np
from src.runners.gate_cd_cartesian_shortwave import FIELDS, donor_plan, build_shortwave_config
from src.solvers.cartesian_fft_background import FourierDtn, VerticalBlock
from src.solvers.cartesian_fft_pilot import refine_background_once
from src.solvers.cartesian_fft_streamed_bank import BlockLayout, StreamedFFTBackgroundInverse
from src.solvers.cartesian_nedelec import CartesianNedelec, dense_cell_matrix, relative_defect
from src.solvers.cartesian_selected_sector_correction import selected_projected_background_action
from src.solvers.gate_cd_continuous_cartesian import exact_layer_profile

started = monotonic()
axes, index, _, donor_hash = donor_plan(FIELDS)
cfg, modes = build_shortwave_config(FIELDS, index, axes)
# Only the 32-layer sector shape and facet layouts are used by this fixture.
# Seed from one transverse cell to avoid constructing the large full-space maps.
space = CartesianNedelec((axes[0][:2], axes[1][:2], axes[2]), 6, (cfg.kx, cfg.ky),
                         eps_air=1., k0=cfg.k0, materials=())
space.axes = axes
space.shape = tuple(len(axis)-1 for axis in axes)
space.nsectors = space.shape[0]*space.shape[1]
keys = tuple((dz, eps) for dz, eps, _ in exact_layer_profile(axes, index))
dtn = FourierDtn(space, cfg, modes, minimum_order=41)
q = (0, 98)
templates = {key:dense_cell_matrix(space, (axes[0][1]-axes[0][0], axes[1][1]-axes[1][0], key[0]), key[1])
             for key in set(keys)}
build_at = monotonic()
original = VerticalBlock(space, dtn, q, 6, templates, batch_layer_rhs=True, layer_keys=keys)
build_seconds = monotonic()-build_at
del templates
representative = selected_projected_background_action(space, dtn, q, keys)

with tempfile.TemporaryDirectory(prefix="gate_cd_actual_q_archive_") as folder:
    bank = StreamedFFTBackgroundInverse.__new__(StreamedFFTBackgroundInverse)
    bank.root = Path(folder)
    bank.layout = BlockLayout(space, keys)
    bank.identity_sha256 = donor_hash
    bank.consumer_identity = {"actual_axis_mode_and_layer_key_fixture":True}
    bank.pack_write_seconds = bank.pack_hash_seconds = 0.
    bank.cache_advice_total = bank.cache_advice_success = 0
    bank.entries = {}
    bank.file_bytes = 0
    data, receipt = bank._paths(q)
    arrays = bank.layout.pack(original)
    with patch("src.solvers.cartesian_fft_streamed_bank.DISK_RESERVE_BYTES", 0):
        bank._write_pack(q, data, receipt, arrays, build_seconds)
    # Reopen as a prior committed q to require the full on-disk hash.
    bank._verify_pack(q, data, receipt, freshly_written=None)
    read_at = monotonic()
    archived = bank._read_pack(q)
    read_seconds = monotonic()-read_at
    pack_identity = json.loads(receipt.read_text())
    checks = []
    for seed in (142,711):
        rng = np.random.default_rng(seed)
        rhs = rng.standard_normal(original.size) + 1j*rng.standard_normal(original.size)
        a = original.solve(rhs)
        b = archived.solve(rhs)
        initially = relative_defect(representative(b),rhs)
        au = refine_background_once(a,rhs,representative,original.solve)
        bu = refine_background_once(b,rhs,representative,archived.solve)
        final = relative_defect(representative(bu),rhs)
        assert np.array_equal(a,b) and np.array_equal(au,bu)
        assert np.isfinite(final) and final<=1e-10
        checks.append({"seed":seed,"initial_bitwise_identical":True,"corrected_bitwise_identical":True,
                       "independent_projected_p_residual_initial":initially,
                       "independent_projected_p_residual_corrected":final})
    out = {"scope":"one actual 0.7135227949132827 nm p6 projected sector; no full-space FE/PDE",
           "data_geometry_donor_sha256":donor_hash,"q":list(q),"full_ordered_physical_modes":len(modes),
           "sector_rows":original.size,"z_layers":len(keys),"distinct_layer_keys":len(set(keys)),
           "groups":len(bank.layout.ranges),"layer_1_2_actual_arrays":len(arrays),
           "archive_payload_bytes":bank.layout.payload_bytes,"archive_file_bytes":bank.file_bytes,
           "all_1280_same_layout_archives_estimated_bytes":space.nsectors*bank.file_bytes,
           "two_sweeps_same_layout_logical_archive_bytes":2*space.nsectors*bank.file_bytes,
           "pack_sha256":pack_identity["sha256"],"block_numeric_seconds_WSL":build_seconds,
           "write_fsync_seconds_WSL":bank.pack_write_seconds,"two_content_hashes_seconds_WSL":bank.pack_hash_seconds,
           "read_decode_seconds_WSL":read_seconds,"checks":checks,"wall_seconds_WSL":monotonic()-started}
print(json.dumps(out,indent=2))
