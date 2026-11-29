"""Opt-in 13.5 nm Cartesian FFT-background experiment."""

import hashlib
import json
import os
from pathlib import Path
import time

import numpy as np

from src.common.modes_3d import outgoing_port_modes_3d
from src.common.strict_json import atomic_json
from src.io.input_loader import load_dat_input
from src.runners.pstddm_p6_convergence import (
    FFT_CASE_ID, FFT_CASE_SECONDS, FFT_COMPARISON_CASE_ID, FFT_DIRECT_RESUME_CASE_ID,
    HOST_RESERVE_BYTES, ITERATIVE_100GB_CASE_ID, THREAD_VARIABLES,
    _admission_callback, _validate_iterative_case, task_cap_for_case_id,
)
from src.runners.pstddm_workstation_case import (
    qualified_native_runtime_receipt, validate_supervisor_handoff,
)
from src.solvers.pstddm_material import derive_si_optical_identity
from src.solvers.pstddm_model import make_cfg, structured_hcurl_dof_counts, workstation_spec_from_material_identity


def validate_fft_input(document):
    supported = {
        FFT_CASE_ID: "fft_background_iterative",
        FFT_COMPARISON_CASE_ID: "fft_background_comparison",
        FFT_DIRECT_RESUME_CASE_ID: "fft_background_direct_resume",
    }
    case_id = document.get("case_id")
    mode = document.get("mode")
    if case_id not in supported or mode != supported[case_id]:
        raise ValueError("FFT research mode requires an exact 13.5 nm case identity")
    validated = _validate_iterative_case(dict(document, case_id=ITERATIVE_100GB_CASE_ID,
                                              mode="pstddm_iterative_diagnostic"))
    return dict(validated, case_id=case_id, mode=mode)


def file_sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_fft_donor(scope, manifest, size, *, case_id, summary_name, vectors_name, total_field=False):
    directory = scope / "runs" / case_id
    evidence = json.loads((directory/"artifact_hashes.json").read_text())
    hashes = {}
    for name in ("run_manifest.json", summary_name, vectors_name):
        path = directory/name
        actual = file_sha(path)
        if actual != evidence[name]["sha256"] or path.stat().st_size != evidence[name]["bytes"]:
            raise ValueError(f"Saved iterative evidence identity differs: {name}")
        hashes[name] = actual
    origin = json.loads((directory/"run_manifest.json").read_text())
    if (origin["case_id"] != case_id
            or any(origin[key] != manifest[key] for key in
                   ("geometry", "wavelength_nm", "degree", "material", "mode_count"))):
        raise ValueError("Saved scattered field is on a different discretization")
    summary = json.loads((directory/summary_name).read_text())
    if (not summary["numerical_gate_pass"] or summary["residual_vectors_sha256"] != hashes[vectors_name]
            or (not total_field and summary["source_sha"] != origin["source_sha"])
            or (total_field and summary["field_formulation"] != "total_field_dtn_port")):
        raise ValueError("Saved iterative solve is not numerically qualified")
    with np.load(directory/vectors_name, allow_pickle=False) as arrays:
        work = tuple(arrays[key] for key in ("solution", "rhs", "residual"))
    if any(a.shape != (size,) or a.dtype != np.complex128 or np.any(~np.isfinite(a)) for a in work):
        raise ValueError("Saved FFT vectors have invalid shape or values")
    rhs_norm = np.linalg.norm(work[1])
    if not np.isfinite(rhs_norm) or rhs_norm <= 0.:
        raise ValueError("Saved iterative RHS norm must be finite and nonzero")
    relative = np.linalg.norm(work[2])/rhs_norm
    limit = float(summary.get("full_residual_tolerance", 1e-8))
    if not np.isfinite(relative) or not np.isfinite(limit) or not 0. < limit <= 1e-8 or relative > limit:
        raise ValueError("Saved iterative residual failed independent audit")
    identity = {"source_sha": origin["source_sha"], "input_sha256": origin["input_sha256"],
                "directory": str(directory), "sha256": hashes}
    return work[0], work[1], identity, summary


def save_arrays(output, stem, power, solution, rhs, residual):
    vectors = output/f"{stem}_vectors.npz"
    np.savez(vectors, rhs=rhs, solution=solution, residual=residual)
    if power is not None:
        atomic_json(output/f"{stem}_modes.json", power.pop("modes"))
    return file_sha(vectors)


def run_comparison(case, output, scope, manifest, space, cfg, modes, admit, report, *, direct_only):
    from benchmarks.pstddm_partition_pilot.supervise import _workstation_cgroup
    from src.solvers.cartesian_fft_direct_reference import field_errors, solve_direct
    from src.solvers.cartesian_fft_pilot import solve_pilot

    scattered_iterative, scattered_rhs, origin, _ = read_fft_donor(
        scope, manifest, space.size, case_id=FFT_CASE_ID, summary_name="run_summary.json",
        vectors_name="fft_residual_vectors.npz",
    )
    phase_record = output/"fft_comparison_phase.json"
    elapsed_start = time.monotonic()
    memory_receipts = []
    def phase(name):
        path, stats = _workstation_cgroup()
        peak = int((path/"memory.peak").read_text())
        facts = {"phase": name, "elapsed_seconds": time.monotonic()-elapsed_start,
                 "cgroup_current_bytes": stats["memory_current_bytes"], "cgroup_lifetime_peak_bytes": peak,
                 "cgroup_swap_bytes": stats["swap_current_bytes"]}
        atomic_json(phase_record, facts)
        memory_receipts.append(facts)
        atomic_json(output/"fft_comparison_memory_receipts.json", memory_receipts)

    if direct_only:
        iterative, total_rhs, total_origin, result = read_fft_donor(
            scope, manifest, space.size, case_id=FFT_COMPARISON_CASE_ID, total_field=True,
            summary_name="gmres_total_summary.json", vectors_name="gmres_total_vectors.npz",
        )
        phase("saved_iterative_fields_loaded")
    else:
        total_origin = None
        phase("matrix_free_total")
        result, iterative, total_rhs, residual = solve_pilot(
            space, cfg, modes, tolerance=float(case["full_residual_tolerance"]),
            admit=admit, report=report, total_field=True,
        )
        result["residual_vectors_sha256"] = save_arrays(
            output, "gmres_total", result["power"], iterative, total_rhs, residual,
        )
        atomic_json(output/"gmres_total_summary.json", result)
        del residual
        # The FFT background owner is local to solve_pilot and no pointer to its
        # factors is returned. Assembly of the independent sparse direct begins here.
        phase("fft_released")
    phase("direct")
    comparisons = {}
    def record(name, summary, direct, rhs, residual):
        reference = scattered_iterative if name == "scattered" else iterative
        comparisons[name] = field_errors(space, reference, direct)
        summary["residual_vectors_sha256"] = save_arrays(
            output, f"direct_{name}", summary["power"], direct, rhs, residual,
        )
        atomic_json(output/f"direct_{name}_summary.json", summary)

    direct = solve_direct(
        space, cfg, modes, [("scattered", scattered_rhs), ("total", total_rhs)],
        tolerance=1e-10, admit=admit, output=output, task_cap=manifest["task_cap_bytes"],
        host_floor=HOST_RESERVE_BYTES, report=report, save_solution=record,
    )
    phase("direct_released")
    def energy_ok(x):
        return abs(x["power"]["energy_defect"]) <= case["energy_closure_tolerance"]

    total_pass = (result["numerical_gate_pass"] and direct["solutions"]["total"]["numerical_gate_pass"]
                  and all(energy_ok(x) for x in (result, direct["solutions"]["total"])))
    match = all(x["electric_L2_relative"] <= 1e-4 and x["curl_L2_relative"] <= 1e-3
                for x in comparisons.values())
    passed = total_pass and match and direct["solutions"]["scattered"]["numerical_gate_pass"]
    return {
        "status": "FFT_COMPARISON_GATE_PASS" if passed else "FFT_COMPARISON_GATE_FAIL",
        "official_result": passed, "mesh_convergence_status": "NOT_RUN",
        "total_field_physical_gate_pass": total_pass,
        "scattered_field_energy_gate_pass": energy_ok(direct["solutions"]["scattered"]),
        "same_grid_field_comparisons_pass": match, "same_grid_field_comparisons": comparisons,
        "gmres_total": result, "direct": direct, "scattered_donor": origin,
        "total_field_donor": total_origin,
        "memory_stage_receipts": memory_receipts,
    }


def run_fft_background_case(input_path, *, dry_run=False):
    loaded = load_dat_input(input_path)
    case = validate_fft_input(loaded.document)
    case_id = case["case_id"]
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
    manifest = {"case_id": case_id, "geometry": geometry, "mode": case["mode"],
                "mode_count": len(modes), "wavelength_nm": cfg.lambda0,
                "degree": p, "material": material, "input_sha256": loaded.input_sha256,
                "case_seconds": FFT_CASE_SECONDS,
                "task_cap_bytes": task_cap_for_case_id(case_id)}
    if dry_run:
        return dict(manifest, status="VALID_CONFIGURATION_NOT_RUN")
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Optimization mode is unsupported")
    if any(os.environ.get(key) != "1" for key in THREAD_VARIABLES):
        raise RuntimeError("FFT experiment requires one math thread")
    scope = Path(os.environ["PSTDDM_WORKSTATION_SCOPE_ROOT"]).resolve(strict=True)
    output = Path(os.environ["PSTDDM_WORKSTATION_OUTPUT"]).resolve(strict=True)
    handoff = validate_supervisor_handoff(
        loaded.source_path, case_id, loaded.input_sha256, scope, output, parent_pid=os.getppid(),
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
    if case_id in (FFT_COMPARISON_CASE_ID, FFT_DIRECT_RESUME_CASE_ID):
        result = run_comparison(case, output, scope, manifest, space, cfg, modes, admit,
                                report=lambda line: print(line, flush=True),
                                direct_only=(case_id == FFT_DIRECT_RESUME_CASE_ID))
        result.update(source_sha=handoff["source_sha"], input_sha256=loaded.input_sha256,
                      worker_elapsed_seconds=time.monotonic()-started)
        atomic_json(output/"run_summary.json", result)
        return result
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
