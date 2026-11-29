"""Supervised shortwave Gate-CD on an explicit remeshed Cartesian pilot."""

from dataclasses import replace
import hashlib
import json
import os
import shutil
from pathlib import Path
from time import monotonic
from types import SimpleNamespace

import numpy as np

from src.common.modes_3d import (PortMode3D, is_propagating, mode_eh_vectors,
                                mode_power, near_rayleigh, polarization_basis_3d, positive_sqrt)
from src.common.strict_json import atomic_json
from src.io.input_loader import load_dat_input
from src.runners.pstddm_fft_background import file_sha, save_arrays
from src.runners.pstddm_p6_convergence import (
    DISK_RESERVE_BYTES, THREAD_VARIABLES, _admission_callback,
)
from src.runners.pstddm_workstation_case import qualified_native_runtime_receipt, validate_supervisor_handoff
from src.solvers.pstddm_model import make_cfg, stationary_grating_p2_spec, structured_hcurl_dof_counts


MODEL = "gate_cd_cartesian_shortwave_workstation"
PROFILE = "workstation-gate-cd-shortwave"
CASE = "gate_cd_z10_pose0_0p7135_p6_fft_nx10_ny128_nz32"
REFINED_CASE = CASE + "_same_factor_refinement"
LAYERED_CASE = CASE + "_layered_background"
CASE_IDS = (CASE, REFINED_CASE, LAYERED_CASE)
CASE_SECONDS = 7200
CAP_REQUEST_BYTES = 300_000_000_000
NODE_CPUS = frozenset(range(24, 48))
RECORD = (
    Path(__file__).resolve().parents[2]
    / "docs/task40extra_dot_parallel_cloud/pstddm_partition_pilot/workstation_wavelength_pilot"
    / "outcomes/records/gate_cd_z10_pose0_compatibility.json"
)
FIELDS = {
    "model": MODEL, "case_id": CASE,
    "mode": "xy_fft_background_total_field",
    "geometry_identity": "gate_cd_z10_continuous_affine_regions",
    "wavelength_nm": .7135227949132827, "degree": 6, "cells_xyz": (10, 128, 32),
    "period_nm": (50., 50.), "theta_deg": 89.1, "phi_deg": 90., "polarization": "s",
    "signed_mode_bounds": (-8, 8, -2, 1), "dtn_mode_count": 272,
    "dtn_surface_quadrature_degree": 81,
    "full_residual_tolerance": 1e-8, "energy_closure_tolerance": 1e-5,
}


def task_cap():
    page = os.sysconf("SC_PAGE_SIZE")
    return CAP_REQUEST_BYTES // page * page


def require_node1_policy():
    actual_cpus = os.sched_getaffinity(0)
    if actual_cpus != NODE_CPUS:
        raise RuntimeError(f"Expected CPU affinity {sorted(NODE_CPUS)}, got {sorted(actual_cpus)}")
    maps = Path("/proc/self/numa_maps").read_text().splitlines()
    anonymous_policies = {row.split()[1] for row in maps if "heap" in row or "stack" in row}
    if anonymous_policies != {"bind:1"}:
        raise RuntimeError(f"Expected NUMA node 1 memory policy, got {anonymous_policies}")
    return {"cpu_affinity": sorted(actual_cpus), "anonymous_mapping_policies": sorted(anonymous_policies)}


def node1_free_bytes():
    rows = Path("/sys/devices/system/node/node1/meminfo").read_text().splitlines()
    return next(int(row.split()[-2])*1024 for row in rows if "MemFree:" in row)


def donor_plan(document):
    expected = (dict(FIELDS, case_id=REFINED_CASE, background_refinement_steps=1)
                if document.get("case_id") == REFINED_CASE else FIELDS)
    if document.get("case_id") == LAYERED_CASE:
        expected = dict(FIELDS, case_id=LAYERED_CASE, background_refinement_steps=1,
                        background_permittivity_model="z_slab_horizontal_volume_average")
    if document != expected:
        raise ValueError("Shortwave trial differs from frozen geometry, mesh, modes or residual contract")
    raw = RECORD.read_bytes()
    donor = json.loads(raw)
    physical = donor["physical_case"]
    identities = (
        physical["wavelength_nm"] == document["wavelength_nm"],
        physical["model_theta_deg"] == document["theta_deg"],
        physical["model_phi_deg"] == document["phi_deg"],
        physical["sample_pose_deg"] == 0.,
        physical["polarization"].lower() == document["polarization"],
        tuple(physical["fourier_DtN_signed_bounds_mn"]) == document["signed_mode_bounds"],
        physical["fourier_DtN_surface_quadrature_degree"] == document["dtn_surface_quadrature_degree"],
        physical["mode_count"] == document["dtn_mode_count"],
        physical["mapped_geometry"] is True,
        not physical["pml"],
    )
    if not all(identities):
        raise ValueError("Pose, geometry or signed mode identity differs from saved donor")
    index = {name: complex(1.-delta, beta) for name, (delta, beta) in physical["material_delta_beta"].items()}
    if index["Air"] != 1. or any(not np.isfinite(n) or n.imag < 0. or n.real <= 0. for n in index.values()):
        raise ValueError("Expected passive donor indices")
    z = np.asarray(donor["mappings"]["facts"]["required_z_planes_nm"], dtype="<f8")
    if hashlib.sha256(z.tobytes()).hexdigest() != donor["mappings"]["axis_hashes"]["z"]:
        raise ValueError("Donor z coordinates changed")
    nx, ny, nz = document["cells_xyz"]
    axes = (np.linspace(0., 50., nx+1), np.linspace(0., 50., ny+1), z)
    if len(z) != nz+1:
        raise ValueError("Unexpected thin-layer z mesh")
    return axes, index, donor, hashlib.sha256(raw).hexdigest()


def build_shortwave_config(document, index, axes):
    spec = stationary_grating_p2_spec(document["wavelength_nm"], index["Si"])
    cfg = replace(
        make_cfg("dtn", document["degree"], model_spec=spec),
        case_name=document["case_id"], geometry_identity=document["geometry_identity"],
        lambda0=document["wavelength_nm"], n_air=index["Air"], n_substrate=index["Si"],
        period_x=50., period_y=50., z_min=float(axes[2][0]), z_max=float(axes[2][-1]),
        air_height=float(axes[2][-1]), substrate_thickness=10.,
        incident_theta_deg=document["theta_deg"], incident_phi_deg=document["phi_deg"],
        polarization_kind=document["polarization"],
        mesh_axis_cell_counts=document["cells_xyz"],
        mesh_axis_x_values=tuple(axes[0]), mesh_axis_y_values=tuple(axes[1]), mesh_axis_z_values=tuple(axes[2]),
    )
    return cfg, signed_modes(cfg, document["signed_mode_bounds"], document["dtn_mode_count"])


def signed_modes(cfg, bounds, size):
    modes = []
    ml, mh, nl, nh = bounds
    for side, medium, sign in (("top", cfg.n_air, 1), ("bottom", cfg.substrate_index, -1)):
        normal = np.array((0., 0., float(sign)))
        for m in range(ml, mh+1):
            for n in range(nl, nh+1):
                alpha = cfg.kx + 2*np.pi*m/cfg.period_x
                gamma = cfg.ky + 2*np.pi*n/cfg.period_y
                dispersion = (cfg.k0*medium)**2 - alpha**2 - gamma**2
                beta = positive_sqrt(dispersion)
                propagating = is_propagating(beta, dispersion)
                for pol, electric in polarization_basis_3d(alpha, gamma, beta, medium, sign, cfg):
                    k, e, h = mode_eh_vectors(alpha, gamma, beta, electric, sign, cfg)
                    tangential_norm = float(np.vdot(e[:2], e[:2]).real)
                    if not np.isfinite(tangential_norm) or tangential_norm <= 1e-30:
                        raise ValueError(f"Degenerate signed mode {(side,m,n,pol)}")
                    modes.append(PortMode3D(side, m, n, pol, alpha, gamma, beta, medium, sign, e, k, h,
                                            tangential_norm, mode_power(k,e,cfg,normal), propagating,
                                            near_rayleigh(beta, medium, cfg)))
    if len(modes) != size:
        raise ValueError("Incomplete signed port mode inventory")
    return modes



def save_incident_background_probe(output, source_sha, input_sha, admit,
                                   field, residual, rhs_norm, reported):
    """Preserve the background field and original P defect even at the failed gate."""
    begin = monotonic()
    payload = field.nbytes + residual.nbytes
    reserve = 32 << 20
    admit("layered_incident_background_field_snapshot", payload+reserve, estimate_basis={
        "includes": "background field and original P residual dirty pages and bounded I/O",
        "payload_bytes": payload,
    })
    if shutil.disk_usage(output).free - payload - reserve < DISK_RESERVE_BYTES:
        raise OSError("The background snapshot would cross the configured disk reserve")
    name = "layered_incident_background_vectors.npz"
    path = output/name
    temporary = path.with_suffix(".partial.npz")
    if path.exists():
        raise FileExistsError(path)
    with temporary.open("xb") as stream:
        np.savez(stream, background_field=field, original_background_residual=residual)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    digest = file_sha(path)
    atomic_json(output/"layered_incident_background_field.json", {
        "kind": "background_only_no_target_A_execution",
        "rhs": "complete original incident boundary load", "residual_sign": "b_minus_P_u",
        "source_sha": source_sha, "input_sha256": input_sha, "array_filename": name,
        "sha256": digest, "file_bytes": path.stat().st_size, "field_rows": int(field.size),
        "input_rhs_norm": rhs_norm if np.isfinite(rhs_norm) else None,
        "true_residual_relative": reported if np.isfinite(reported) else None,
        "snapshot_hash_and_io_seconds": monotonic()-begin,
    })


def run_gate_cd_shortwave(input_path, *, dry_run=False):
    started = monotonic()
    loaded = load_dat_input(input_path)
    case = loaded.document
    axes, index, donor, donor_sha = donor_plan(case)
    cfg, modes = build_shortwave_config(case, index, axes)
    cells = int(np.prod(case["cells_xyz"]))
    n_local = 3 * case["degree"] * (case["degree"]+1)**2
    counts = structured_hcurl_dof_counts(*case["cells_xyz"], case["degree"])
    # Expose the actual baseline direct cause without entering heavy assembly.
    # Condensed local trace length is the total minus interiors, which includes all edges.
    cell_trace = n_local - 3*case["degree"]*(case["degree"]-1)**2
    if case["degree"] != 6 or cell_trace != 432:
        raise ArithmeticError("Frozen p6 trace dimension differs")
    legacy_coo_slots = cells * cell_trace**2
    manifest = {
        **dict(case), "input_sha256": loaded.input_sha256, "cell_count": cells,
        "axes_nm": [axis.tolist() for axis in axes], "case_seconds": CASE_SECONDS, **counts,
        "task_cap_bytes": task_cap(), "requested_task_cap_bytes": CAP_REQUEST_BYTES,
        "background_blocks": case["cells_xyz"][0]*case["cells_xyz"][1],
        "donor_compatibility_sha256": donor_sha, "donor_science_plan_sha256": donor["mappings"]["plan_sha256"],
        "refractive_indices": {name: [n.real,n.imag] for name,n in index.items()},
        "k_in_nm_inverse": np.real(cfg.wavevector).tolist(),
        "s_polarization_vector": np.real(cfg.polarization_vector).tolist(),
        "port_modes": [[m.side,m.m,m.n,m.polarization,bool(m.propagating)] for m in modes],
        "mode_phase_gauge": "boundary_plane_total_field",
        "volume_method": "true affine-sided material intersections, polynomial quadrature on Cartesian cells",
        "physical_model_matches_continuous_donor_geometry": True,
        "discrete_mesh_matches_donor": False, "mesh_convergence_status": "NOT_RUN",
        "legacy_direct_preflight": {
            "status": "NOT_ADMITTED", "slots": legacy_coo_slots,
            "estimated_staging_bytes": legacy_coo_slots*72+(1<<29),
            "excess_before_other_owners_bytes": legacy_coo_slots*72+(1<<29)-task_cap(),
        },
    }
    layer_keys = None
    if case["case_id"] == LAYERED_CASE:
        from src.solvers.cartesian_fft_background import layered_bank_budget
        from src.solvers.gate_cd_continuous_cartesian import exact_layer_profile

        slab_profile = exact_layer_profile(axes,index)
        layer_keys = tuple((dz, eps) for dz,eps,_ in slab_profile)
        approx = SimpleNamespace(degree=case["degree"], nsectors=manifest["background_blocks"],
                                 local_size=n_local)
        planned, inventory = layered_bank_budget(approx, layer_keys)
        manifest["layered_background_budget"] = {
            **inventory, "additional_bank_bytes": planned,
            "future_krylov_and_scratch_bytes": 45*16*counts["independent_fe_rows"],
        }
        manifest["layered_background_profile"] = [
            {"z_bounds_nm": [float(z0),float(z1)], "epsilon": [eps.real,eps.imag],
             "material_volume_fractions": fractions}
            for (z0,z1),(_,eps,fractions) in zip(zip(axes[2][:-1],axes[2][1:]),slab_profile,strict=True)
        ]
    if dry_run:
        return dict(manifest, status="VALID_CONFIGURATION_NOT_RUN")
    if not __debug__ or any(os.environ.get(key)!="1" for key in THREAD_VARIABLES):
        raise RuntimeError("Shortwave case requires the supervised single-thread native runtime")
    placement = require_node1_policy()
    scope = Path(os.environ["PSTDDM_WORKSTATION_SCOPE_ROOT"]).resolve(strict=True)
    output = Path(os.environ["PSTDDM_WORKSTATION_OUTPUT"]).resolve(strict=True)
    handoff = validate_supervisor_handoff(loaded.source_path,case["case_id"],loaded.input_sha256,
                                         scope,output,parent_pid=os.getppid())
    if handoff["tree_limit_bytes"] != task_cap() or handoff["case_seconds"] != CASE_SECONDS:
        raise RuntimeError("Shortwave supervisor cap or time budget mismatch")
    runtime = qualified_native_runtime_receipt(scope)
    resource_admit = _admission_callback(output,scope,runtime["preparation_cgroup"]["path"],started,
                                         task_cap=task_cap(),case_seconds=CASE_SECONDS)
    manifest.update(source_sha=handoff["source_sha"], numa_placement=placement)
    atomic_json(output/"run_manifest.json",manifest)

    def admit(stage, future_bytes, *, estimate_basis):
        free = node1_free_bytes()
        receipt = resource_admit(stage, future_bytes, estimate_basis={
            **estimate_basis, "node1_free_bytes_before_allocation": free,
        })
        if free < future_bytes + (512<<20):
            raise MemoryError(f"Node 1 cannot host {stage}: free={free} B")
        return receipt

    from src.solvers.cartesian_fft_pilot import solve_pilot
    from src.solvers.gate_cd_continuous_cartesian import ContinuousGateCd

    admit("continuous_gate_cd_geometry_and_coefficient_maps", n_local*cells*3*24+(512<<20),
          estimate_basis={"includes": "raw map lists, stacked maps and group maps"})
    begin = monotonic()
    space = ContinuousGateCd(axes,case["degree"],(cfg.kx,cfg.ky),indices=index,k0=cfg.k0,
                             audit=lambda data: atomic_json(output/"volume_geometry.json",data))
    donor_volumes = donor["mappings"]["facts"]["exact_affine_volume_by_label_nm3"]
    if (space.size != counts["independent_fe_rows"] or space.region_volumes.keys() != donor_volumes.keys()
        or not all(abs(v-donor_volumes[name]) <= 1e-8*max(v,1.) for name,v in space.region_volumes.items())):
        raise ArithmeticError("Mesh rows or original continuous region volumes disagree with donor")
    geometry_seconds = monotonic()-begin
    def observe_solution(solution, rhs, residual, true_rel):
        # Preserve the complete residual evidence before potentially long loss integration.
        global_rows = len(solution)
        admit("shortwave_solution_snapshot", 3*global_rows*16,
              estimate_basis={"includes": "all three output arrays as dirty cgroup pages"})
        snapshot_sha = save_arrays(output, "gate_cd", None, solution, rhs, residual)
        atomic_json(output/"saved_solution.json", {
            "field_rows": global_rows, "status": "INDEPENDENT_ORIGINAL_RESIDUAL_EVALUATED",
            "full_residual_relative": true_rel if np.isfinite(true_rel) else None,
            "source_sha": handoff["source_sha"], "input_sha256": loaded.input_sha256,
            "residual_vectors_sha256": snapshot_sha,
        })

    restart_observer = None
    incident_observer = None
    if layer_keys is not None:
        from src.runners.gate_cd_restart_checkpoint import make_restart_observer

        restart_observer = make_restart_observer(output,handoff["source_sha"],loaded.input_sha256,admit)

        def incident_observer(field, residual, rhs_norm, error):
            save_incident_background_probe(output, handoff["source_sha"], loaded.input_sha256,
                                           admit, field, residual, rhs_norm, error)

    result, _, _, _ = solve_pilot(
        space,cfg,modes,tolerance=case["full_residual_tolerance"],admit=admit,
        report=lambda message: print(message,flush=True),total_field=True,
        minimum_surface_order=(case["dtn_surface_quadrature_degree"]+2)//2,
        batch_layer_rhs=True, observe_solution=observe_solution,
        background_refinement=case.get("background_refinement_steps") == 1,
        layer_keys=layer_keys, observe_restart_field=restart_observer,
        observe_incident_background=incident_observer,
        observe_background_checks=(lambda record: atomic_json(output/"background_qualification.json", record))
        if case.get("background_refinement_steps") == 1 else None,
    )
    began = monotonic()
    snapshot = json.loads((output/"saved_solution.json").read_text())
    result["residual_vectors_sha256"] = snapshot["residual_vectors_sha256"]
    if result["power"] is not None:
        atomic_json(output/"gate_cd_modes.json", result["power"].pop("modes"))
    energy_pass = (result["power"] is not None
                   and abs(result["power"]["energy_defect"]) <= case["energy_closure_tolerance"])
    passed = bool(result["numerical_gate_pass"] and energy_pass)
    result.update(
        status="GATE_CD_NUMERICAL_AND_ENERGY_PASS" if passed else "GATE_CD_NUMERICAL_OR_ENERGY_FAIL",
        source_sha=handoff["source_sha"],input_sha256=loaded.input_sha256,
        worker_elapsed_seconds=monotonic()-started,geometry_map_seconds=geometry_seconds,
        output_seconds=monotonic()-began,official_result=passed,energy_gate_pass=energy_pass,
        mesh_convergence_status="NOT_RUN",
    )
    atomic_json(output/"run_summary.json",result)
    return result
