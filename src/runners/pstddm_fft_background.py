"""Opt-in 13.5 nm Cartesian FFT-background experiment."""

import hashlib
import os
from pathlib import Path
import time

import numpy as np

from src.common.modes_3d import outgoing_port_modes_3d
from src.common.strict_json import atomic_json
from src.io.input_loader import load_dat_input
from src.runners.pstddm_p6_convergence import (
    FFT_CASE_ID, FFT_CASE_SECONDS, ITERATIVE_100GB_CASE_ID, THREAD_VARIABLES,
    _admission_callback, _validate_iterative_case, task_cap_for_case_id,
)
from src.runners.pstddm_workstation_case import (
    qualified_native_runtime_receipt, validate_supervisor_handoff,
)
from src.solvers.pstddm_material import derive_si_optical_identity
from src.solvers.pstddm_model import make_cfg, structured_hcurl_dof_counts, workstation_spec_from_material_identity


def validate_fft_input(document):
    if document.get("case_id") != FFT_CASE_ID or document.get("mode") != "fft_background_iterative":
        raise ValueError("FFT research mode requires the exact 13.5 nm case identity")
    validated = _validate_iterative_case(dict(document, case_id=ITERATIVE_100GB_CASE_ID,
                                              mode="pstddm_iterative_diagnostic"))
    return dict(validated, case_id=FFT_CASE_ID, mode="fft_background_iterative")


def run_fft_background_case(input_path, *, dry_run=False):
    loaded = load_dat_input(input_path)
    case = validate_fft_input(loaded.document)
    p = int(case["degree"])
    geometry = {"axes_nm": [list(range(0, 51, 10)), list(range(0, 51, 10)),
                            list(range(-10, 131, 10))],
                "si_substrate_upper_z_nm": 0.0,
                "si_grating_box_nm": [[16.5, 33.5], [15., 35.], [0., 120.]],
                "material_rule": "exact_cell_intersection", "cells": 350,
                **structured_hcurl_dof_counts(5, 5, 14, p)}
    material = derive_si_optical_identity(case["wavelength_nm"])
    cfg = make_cfg("dtn", p, model_spec=workstation_spec_from_material_identity(material))
    modes = outgoing_port_modes_3d(cfg)
    if len(modes) != case["expected_dtn_mode_count"]:
        raise ValueError("mode inventory differs from this frozen case")
    manifest = {"case_id": FFT_CASE_ID, "geometry": geometry,
                "mode_count": len(modes), "wavelength_nm": cfg.lambda0,
                "degree": p, "material": material, "input_sha256": loaded.input_sha256,
                "case_seconds": FFT_CASE_SECONDS,
                "task_cap_bytes": task_cap_for_case_id(FFT_CASE_ID)}
    if dry_run:
        return dict(manifest, status="VALID_CONFIGURATION_NOT_RUN")
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Optimization mode is unsupported")
    if any(os.environ.get(key) != "1" for key in THREAD_VARIABLES):
        raise RuntimeError("FFT experiment requires one math thread")
    scope = Path(os.environ["PSTDDM_WORKSTATION_SCOPE_ROOT"]).resolve(strict=True)
    output = Path(os.environ["PSTDDM_WORKSTATION_OUTPUT"]).resolve(strict=True)
    handoff = validate_supervisor_handoff(
        loaded.source_path, FFT_CASE_ID, loaded.input_sha256, scope, output, parent_pid=os.getppid(),
    )
    if handoff["case_seconds"] != FFT_CASE_SECONDS or handoff["tree_limit_bytes"] != manifest["task_cap_bytes"]:
        raise RuntimeError("FFT case budget differs from the supervised handoff")
    runtime = qualified_native_runtime_receipt(scope)
    started = time.monotonic()
    admit = _admission_callback(
        output, scope, runtime["preparation_cgroup"]["path"], started,
        task_cap=manifest["task_cap_bytes"], case_seconds=FFT_CASE_SECONDS,
    )
    atomic_json(output / "run_manifest.json", dict(manifest, source_sha=handoff["source_sha"]))
    admit("fft_geometry_mapping", 256 << 20, estimate_basis="bounded cell row and phase maps")
    from src.solvers.cartesian_nedelec import CartesianNedelec
    from src.solvers.cartesian_fft_pilot import solve_pilot
    space = CartesianNedelec(
        geometry["axes_nm"], p, (cfg.kx, cfg.ky), substrate_z=0.,
        eps_air=complex(cfg.n_air)**2, eps_substrate=complex(cfg.substrate_index)**2,
        block=geometry["si_grating_box_nm"], eps_block=complex(cfg.n_grating)**2, k0=cfg.k0,
    )
    if space.size != geometry["independent_fe_rows"]:
        raise RuntimeError("FFT coefficient count disagrees with the tensor de Rham count")
    result, solution, rhs, residual = solve_pilot(
        space, cfg, modes, tolerance=float(case["full_residual_tolerance"]),
        admit=admit, report=lambda line: print(line, flush=True),
    )
    vectors = output / "fft_residual_vectors.npz"
    np.savez(vectors, rhs=rhs, solution=solution, residual=residual)
    power = result.pop("power")
    if power is not None:
        atomic_json(output / "diffraction_modes.json", power.pop("modes"))
    energy_pass = power is not None and abs(power["energy_defect"]) <= case["energy_closure_tolerance"]
    gate_pass = result["numerical_gate_pass"] and energy_pass
    result.update(
        status="FFT_ITERATIVE_GATE_PASS" if gate_pass else "FFT_ITERATIVE_GATE_FAIL",
        source_sha=handoff["source_sha"], input_sha256=loaded.input_sha256,
        residual_vectors_sha256=hashlib.sha256(vectors.read_bytes()).hexdigest(),
        worker_elapsed_seconds=time.monotonic()-started, power=power, energy_gate_pass=energy_pass,
        full_residual_tolerance=case["full_residual_tolerance"],
        energy_closure_tolerance=case["energy_closure_tolerance"],
        official_result=gate_pass, same_grid_direct_comparison_status="NOT_RUN",
        mesh_convergence_status="NOT_RUN",
    )
    atomic_json(output / "run_summary.json", result)
    return result
