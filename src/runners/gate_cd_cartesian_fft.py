"""Supervised, same-discretization 13.5 nm gate_cd comparison."""

from contextlib import contextmanager
from dataclasses import replace
import json
import os
from pathlib import Path
from time import monotonic

import numpy as np

from src.common.modes_3d import outgoing_port_modes_3d
from src.common.strict_json import atomic_json
from src.geometry.gate_cd_rectangles import (
    AUTHORITY_DIR, MATERIAL_NAMES, load_gate_cd_geometry, sha256,
)
from src.io.input_loader import load_dat_input
from src.runners.pstddm_fft_background import save_arrays
from src.runners.pstddm_p6_convergence import (
    DISK_RESERVE_BYTES, HOST_RESERVE_BYTES, ITERATIVE_100GB_REQUEST, THREAD_VARIABLES,
    _admission_callback, qualified_mumps_compiler_command,
)
from src.runners.pstddm_workstation_case import (
    qualified_native_runtime_receipt, validate_supervisor_handoff,
)
from src.solvers.pstddm_model import make_cfg, stationary_grating_p2_spec, structured_hcurl_dof_counts


MODEL = "gate_cd_cartesian_fft_workstation"
ITERATIVE_CASE = "gate_cd_13p5_p6_h10_fft"
DIRECT_CASE = "gate_cd_13p5_p6_h10_direct"
DIRECT_RETRY_CASE = DIRECT_CASE + "_retry1"
CASE_SECONDS = 7200
MODE_COUNT = 748
MATERIAL_FILE = "gate_cd_13p5_materials.json"
MATERIAL_SHA256 = "e93d059b5aba540242b8b56590ca539b2f9f79a0e3dc788b3de4a90ec86bb1ad"
FIELDS = {
    "model": MODEL, "wavelength_nm": 13.5, "degree": 6, "h_max_nm": 10.0,
    "period_nm": (50.0, 50.0), "theta_deg": 89.1, "phi_deg": 84.0, "polarization": "s",
    "dtn_mode_count": MODE_COUNT, "energy_closure_tolerance": 1e-5,
}


def task_cap():
    page = os.sysconf("SC_PAGE_SIZE")
    return ITERATIVE_100GB_REQUEST // page * page


def validate_input(document):
    options = {
        ITERATIVE_CASE: ("xy_fft_background_total_field", 1e-8),
        DIRECT_CASE: ("independent_condensed_mumps_total_field", 1e-10),
        DIRECT_RETRY_CASE: ("independent_condensed_mumps_total_field", 1e-10),
    }
    case = document.get("case_id")
    if case not in options:
        raise ValueError("Expected a registered gate_cd case")
    algorithm, tolerance = options[case]
    if document != dict(FIELDS, case_id=case, mode=algorithm, full_residual_tolerance=tolerance):
        raise ValueError("gate_cd input differs from the reviewed mesh, illumination, mode or tolerance")
    return dict(document)


def build_config(document, index, axes):
    spec = stationary_grating_p2_spec(document["wavelength_nm"], index["Si"])
    cfg = make_cfg("dtn", document["degree"], model_spec=spec)
    cfg = replace(
        cfg, case_name=document["case_id"], geometry_identity="gate_cd_r0.1nm_rcwa_39_layers",
        lambda0=document["wavelength_nm"], n_air=index["Air"], n_substrate=index["Si"],
        period_x=document["period_nm"][0], period_y=document["period_nm"][1],
        z_min=axes[2][0], z_max=axes[2][-1], air_height=axes[2][-1], substrate_thickness=10.,
        incident_theta_deg=document["theta_deg"], incident_phi_deg=document["phi_deg"],
        polarization_kind=document["polarization"],
        mesh_axis_cell_counts=tuple(len(axis)-1 for axis in axes),
        mesh_axis_x_values=tuple(axes[0]), mesh_axis_y_values=tuple(axes[1]), mesh_axis_z_values=tuple(axes[2]),
    )
    periods = (cfg.period_x, cfg.period_y)
    n_max = max(abs(cfg.n_air), abs(cfg.substrate_index))
    maximum = [int(np.floor((n_max*cfg.k0 + abs(k))*period/(2*np.pi)+1e-12))+1
               for k, period in zip((cfg.kx, cfg.ky), periods)]
    cfg = replace(cfg, diffraction_order_max_m=maximum[0], diffraction_order_max_n=maximum[1])
    modes = outgoing_port_modes_3d(cfg)
    if len(modes) != document["dtn_mode_count"]:
        raise ValueError("Current physics differs from the frozen gate_cd port inventory")
    return cfg, modes


def load_materials(path):
    if sha256(path) != MATERIAL_SHA256:
        raise ValueError("Gate_cd 13.5 nm material evidence hash differs")
    raw = json.loads(path.read_text())
    n_k = raw["n_k"]
    if set(n_k) != set(MATERIAL_NAMES) or any(not isinstance(v, list) or len(v) != 2 for v in n_k.values()):
        raise ValueError("Need one documented 13.5 nm (n,k) pair per frozen material label")
    index = {name: complex(*n_k[name]) for name in MATERIAL_NAMES}
    if index["Air"] != 1. or any(not np.isfinite(n) or n.real <= 0. or n.imag < 0. for n in index.values()):
        raise ValueError("13.5 nm material values must be finite and passive")
    return index, raw


@contextmanager
def gate_cd_mumps_policy(output, admit):
    """Activate the established native compiler policy only for gate_cd direct."""
    from src.common.runtime_resource_policy import resource_policy
    from src.solvers.bounded_mumps import load_public_shim

    compiler = qualified_mumps_compiler_command()
    with resource_policy(admit, disk_reserve_bytes=DISK_RESERVE_BYTES, factor_checkpoint=False,
                         mumps_compiler_command=compiler):
        admit("gate_cd_direct_mumps_preflight", 256 << 20, estimate_basis={
            "scope": "small public PETSc compiler shim and ABI check before direct assembly",
        })
        began = monotonic()
        _, shim = load_public_shim(output/"independent_direct_mumps", compiler_command=compiler)
        atomic_json(output/"gate_cd_mumps_compiler_preflight.json", {
            "shim": shim, "elapsed_seconds": monotonic()-began,
        })
        yield


def run_gate_cd_case(input_path, *, dry_run=False):
    loaded = load_dat_input(input_path)
    case = validate_input(loaded.document)
    scope_text = os.environ.get("PSTDDM_WORKSTATION_SCOPE_ROOT")
    if not scope_text:
        # canonical workstation source is a child of the assigned scope
        scope = loaded.source_path.parents[3]
    else:
        scope = Path(scope_text).resolve(strict=True)
    output = None
    started = monotonic()
    if not dry_run:
        if not __debug__ or any(os.environ.get(key) != "1" for key in THREAD_VARIABLES):
            raise RuntimeError("gate_cd requires the supervised one-thread native runtime")
        output = Path(os.environ["PSTDDM_WORKSTATION_OUTPUT"]).resolve(strict=True)
        handoff = validate_supervisor_handoff(loaded.source_path, case["case_id"], loaded.input_sha256,
                                             scope, output, parent_pid=os.getppid())
        if handoff["tree_limit_bytes"] != task_cap() or handoff["case_seconds"] != CASE_SECONDS:
            raise RuntimeError("gate_cd supervisor budget identity differs")
        runtime = qualified_native_runtime_receipt(scope)
        admit = _admission_callback(output, scope, runtime["preparation_cgroup"]["path"], started,
                                    task_cap=task_cap(), case_seconds=CASE_SECONDS)
        admit("gate_cd_geometry_donor_import", 512 << 20, estimate_basis={
            "original_material_pixels": 39*500*500, "includes": "independent original arrays and labels",
        })
    source_started = monotonic()
    axes, rectangles, geometry = load_gate_cd_geometry(scope/"preparation"/AUTHORITY_DIR)
    n_path = loaded.source_path.with_name(MATERIAL_FILE)
    index, n_record = load_materials(n_path)
    cfg, modes = build_config(case, index, axes)
    counts = tuple(len(axis)-1 for axis in axes)
    geometry.update(
        axes_nm=axes, cells=int(np.prod(counts)), cells_xyz=list(counts),
        **structured_hcurl_dof_counts(*counts, case["degree"]),
    )
    manifest = {
        "case_id": case["case_id"], "mode": case["mode"], "geometry": geometry,
        "wavelength_nm": case["wavelength_nm"], "degree": case["degree"],
        "geometry_pixel_import_seconds": monotonic()-source_started,
        "materials": n_record, "materials_sha256": sha256(n_path),
        "period_nm": case["period_nm"], "mode_count": len(modes),
        "propagating_mode_count": sum(bool(m.propagating) for m in modes),
        "dtn_orders": [int(cfg.diffraction_order_max_m), int(cfg.diffraction_order_max_n)],
        "angle_deg": [case["theta_deg"], case["phi_deg"]], "grazing_angle_deg": 0.9,
        "k_in_nm_inverse": np.real(cfg.wavevector).tolist(),
        "s_polarization_vector": np.real(cfg.polarization_vector).tolist(),
        "case_seconds": CASE_SECONDS, "task_cap_bytes": task_cap(),
        "input_sha256": loaded.input_sha256, "field_formulation": "total_field_dtn_port",
        "mode_phase_gauge": "boundary_plane_centred_xy",
    }
    if dry_run:
        return dict(manifest, status="VALID_CONFIGURATION_NOT_RUN")

    from src.solvers.cartesian_nedelec import CartesianNedelec, MaterialBox
    from src.solvers.cartesian_fft_pilot import incident_boundary_rhs, solve_pilot

    atomic_json(output/"run_manifest.json", dict(manifest, source_sha=handoff["source_sha"]))
    box_material_names = {f"{item['region']}_{i:04d}": item["region"] for i, item in enumerate(rectangles)}
    materials = [
        MaterialBox(name, index[item["region"]]**2, item["bounds_nm"])
        for name, item in zip(box_material_names, rectangles)
    ]
    mapping_bytes = 3*case["degree"]*(case["degree"]+1)**2*geometry["cells"]*2*24 + (256 << 20)
    admit("gate_cd_grid_and_material_maps", mapping_bytes, estimate_basis={
        "includes": "two coefficient maps, phase maps, independent RHS and working arrays",
    })
    preflight_seconds = monotonic()-started
    space = CartesianNedelec(axes, case["degree"], (cfg.kx, cfg.ky),
                             materials=materials, eps_air=index["Air"]**2, k0=cfg.k0)
    if space.size != geometry["independent_fe_rows"]:
        raise ArithmeticError("Gate_cd coefficient count differs from the structured mesh contract")
    report = lambda message: print(message, flush=True)
    tolerance = float(case["full_residual_tolerance"])

    def write_solution(summary, solution, rhs, residual):
        power = summary["power"]
        material_loss = {name: 0. for name in MATERIAL_NAMES}
        if power is not None:
            for region, amount in power["A_volume_by_region"].items():
                material_loss[box_material_names[region]] += amount
            power["A_volume_by_material"] = material_loss
        summary["residual_vectors_sha256"] = save_arrays(output, "gate_cd", power, solution, rhs, residual)

    if case["case_id"] == ITERATIVE_CASE:
        result, solution, rhs, residual = solve_pilot(
            space, cfg, modes, tolerance=tolerance, admit=admit, report=report, total_field=True,
        )
        write_solution(result, solution, rhs, residual)
    else:
        from src.solvers.cartesian_fft_direct_reference import solve_direct
        with gate_cd_mumps_policy(output, admit):
            direct = solve_direct(
                space, cfg, modes, [("total", incident_boundary_rhs(space, cfg, modes))],
                tolerance=tolerance, admit=admit, output=output, task_cap=task_cap(),
                host_floor=HOST_RESERVE_BYTES, report=report,
                save_solution=lambda name, summary, *args: write_solution(summary, *args),
            )
        result = {**direct, **direct["solutions"]["total"]}

    energy_pass = (result.get("power") is not None
                   and abs(result["power"]["energy_defect"]) <= case["energy_closure_tolerance"])
    passed = energy_pass and result["numerical_gate_pass"]
    result.update(
        status="GATE_CD_NUMERICAL_AND_ENERGY_PASS" if passed else "GATE_CD_NUMERICAL_OR_ENERGY_FAIL",
        source_sha=handoff["source_sha"], input_sha256=loaded.input_sha256,
        worker_elapsed_seconds=monotonic()-started, preflight_seconds=preflight_seconds,
        full_residual_tolerance=tolerance, energy_closure_tolerance=case["energy_closure_tolerance"],
        energy_gate_pass=energy_pass, mesh_convergence_status="NOT_RUN", official_result=passed,
    )
    atomic_json(output/"run_summary.json", result)
    return result
