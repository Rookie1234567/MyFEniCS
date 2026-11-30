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
from src.runners.gate_cd_shortwave_window import (
    CASE_LIMITS, CONTINUATION_CASE, END_UTC, REFLECTION_TOLERANCE_CASE, RESIDENT_ARCHIVE_CASE,
    RESIDENT_CASES, SELECTED_CASE, START_UTC,
    STREAMED_BANK_CASE, STREAMED_EXISTING_CASE, STREAMED_QREFINE_CASE, validate_handoff_window,
)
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
STREAMED_CASES = (STREAMED_BANK_CASE,STREAMED_QREFINE_CASE)
COMPLETE_ARCHIVE_CASES = (*RESIDENT_CASES,STREAMED_EXISTING_CASE)
ARCHIVE_CASES = (*STREAMED_CASES,*COMPLETE_ARCHIVE_CASES)
PHYSICAL_CONTINUATION_CASES = (CONTINUATION_CASE,*ARCHIVE_CASES)
CASE_IDS = (CASE,REFINED_CASE,LAYERED_CASE,SELECTED_CASE,*PHYSICAL_CONTINUATION_CASES)
QWISE_STRATEGY = "same_factor_qwise_after_full_physical_comparison"
RESIDENT_ARCHIVE_MODE = "resident_complete_exact_archive_v1"
STREAMED_EXISTING_MODE = "streamed_existing_complete_exact_archive_v1"
SELECTED_DONOR = {
    "donor_case_id": LAYERED_CASE, "donor_step": 1,
    "donor_source_sha":"8bd88c1c3283cb2e739298b0229dc3276f23ccd2",
    "donor_input_sha256":"f91cd73a023fa37f0b2b85d1059fbd1845224ae16cda6448cdaca1a9e22a3f0d",
    "donor_receipt_sha256":"99eab4ce168c667b79a761bb9c7d9e31968d940db6d5ea02a971690ca033b058",
    "donor_field_sha256":"bebdb51f04fb11854c26237a9ad82493a26eeaf28adaaedde05c8bd530166fd7",
}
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
    if document.get("case_id") == SELECTED_CASE:
        expected = dict(FIELDS, case_id=SELECTED_CASE, background_refinement_steps=1,
                        mode="selected_x_sector_residual_correction",
                        background_permittivity_model="z_slab_horizontal_volume_average",
                        **SELECTED_DONOR)
    if document.get("case_id") in PHYSICAL_CONTINUATION_CASES:
        from src.runners.gate_cd_physical_continuation import (
            validate_continuation_identity,validate_resident_archive_identity,validate_streamed_predecessor_identity,
        )

        complete = document["case_id"] in COMPLETE_ARCHIVE_CASES
        tolerance_study = document["case_id"] == REFLECTION_TOLERANCE_CASE
        predecessor_case = RESIDENT_ARCHIVE_CASE if tolerance_study else STREAMED_QREFINE_CASE
        recent = (predecessor_case,) if complete else ()
        initial = validate_continuation_identity(document,LAYERED_CASE,SELECTED_CASE,extra_restart_cases=recent)
        if complete and initial["initial_donor_case_id"]!=predecessor_case:
            raise ValueError("Complete archive continuation requires a newer terminal physical iterate")
        expected = dict(FIELDS,case_id=document["case_id"],background_refinement_steps=1,
                        background_permittivity_model="z_slab_horizontal_volume_average",**initial)
        if tolerance_study:
            if initial["initial_donor_step"] != 30 or initial["initial_expected_independent_residual"] <= 1e-7:
                raise ValueError("Reflection comparison starts at the independently checked step 30 field")
            expected["full_residual_tolerance"] = 1e-7
        if document["case_id"] in STREAMED_CASES:
            expected["factor_bank_mode"] = "streamed_exact_per_q_archive_v1"
        if complete:
            expected["factor_bank_mode"] = (RESIDENT_ARCHIVE_MODE if document["case_id"] in RESIDENT_CASES
                                            else STREAMED_EXISTING_MODE)
            expected.update(validate_resident_archive_identity(document))
        if document["case_id"] == STREAMED_QREFINE_CASE:
            expected["background_refinement_strategy"] = QWISE_STRATEGY
            expected.update(validate_streamed_predecessor_identity(document,STREAMED_BANK_CASE))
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
    if case["case_id"] in (LAYERED_CASE,SELECTED_CASE,*PHYSICAL_CONTINUATION_CASES):
        from src.solvers.cartesian_fft_background import layered_bank_budget
        from src.solvers.gate_cd_continuous_cartesian import exact_layer_profile

        slab_profile = exact_layer_profile(axes,index)
        layer_keys = tuple((dz, eps) for dz,eps,_ in slab_profile)
        approx = SimpleNamespace(degree=case["degree"], nsectors=manifest["background_blocks"],
                                 local_size=n_local)
        planned, inventory = layered_bank_budget(approx, layer_keys)
        if case["case_id"] in (LAYERED_CASE,*PHYSICAL_CONTINUATION_CASES):
            manifest["layered_background_budget"] = {
                **inventory, "additional_bank_bytes": planned,
                "future_krylov_and_scratch_bytes": 45*16*counts["independent_fe_rows"],
            }
            if case["case_id"] in PHYSICAL_CONTINUATION_CASES:
                manifest["case_seconds"] = CASE_LIMITS[case["case_id"]]
                manifest["case_seconds_scope"] = "upper_limit_confirmed_in_supervised_handoff"
                manifest["shortwave_window"] = {"start_utc":START_UTC,"end_utc":END_UTC}
            if case["case_id"] in ARCHIVE_CASES:
                manifest["unselected_resident_plan_reference_only"] = manifest.pop("layered_background_budget")
                manifest["fft_bank_max_live_q"] = manifest["background_blocks"] if case["case_id"] in RESIDENT_CASES else 1
                manifest["physical_fixed_refinement_background_solves_per_pc"] = 2
                manifest["physical_fixed_refinement_full_bank_sweeps_per_pc"] = 0 if case["case_id"] in RESIDENT_CASES else 2
            if case["case_id"] in RESIDENT_CASES:
                from src.solvers.cartesian_fft_streamed_bank import BlockLayout,resident_decode_budget

                zsize = case["degree"]*case["cells_xyz"][2]
                vertical = (zsize+1,zsize+1,zsize)
                space_shape = SimpleNamespace(
                    degree=case["degree"],shape=case["cells_xyz"],vertical_sizes=vertical,
                    sector_sizes=tuple(case["degree"]**2*n for n in vertical),
                )
                layout = BlockLayout(space_shape,layer_keys)
                extra,basis = resident_decode_budget(layout,manifest["background_blocks"],
                                                     counts["independent_fe_rows"])
                manifest["resident_owner_admission_plan"] = {
                    **basis,"additional_bytes_at_empty_bank":extra,
                    "before_actual_live_tree_cgroup_and_safety_reserves":True,
                }
            if case["case_id"] in COMPLETE_ARCHIVE_CASES:
                manifest["complete_archive_read_only"] = True
                manifest["requires_terminal_improved_original_field"] = True
            if case["case_id"] == STREAMED_QREFINE_CASE:
                manifest["qwise_candidate_full_bank_sweeps_per_pc_if_qualified"] = 1
                manifest["qwise_startup_requires_both_paths_full_physical_P"] = True
        else:
            manifest["case_seconds"] = CASE_LIMITS[SELECTED_CASE]
            manifest["shortwave_window"] = {"start_utc":START_UTC,"end_utc":END_UTC}
            manifest["selected_fft_sectors"] = ((0,0),(1,0),(case["cells_xyz"][0]-1,0))
            manifest["max_live_selected_sector_factors"] = 1
            manifest["complete_fft_bank_planned"] = False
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
    if case["case_id"] in (SELECTED_CASE,*PHYSICAL_CONTINUATION_CASES):
        case_seconds = validate_handoff_window(handoff,case["case_id"])
        manifest["shortwave_window"] = handoff["shortwave_window"]
    else:
        case_seconds = CASE_SECONDS
    if handoff["tree_limit_bytes"] != task_cap() or handoff["case_seconds"] != case_seconds:
        raise RuntimeError("Shortwave supervisor cap or time budget mismatch")
    from benchmarks.pstddm_partition_pilot.supervise import _workstation_host_reserve
    host_floor = _workstation_host_reserve(PROFILE, case["case_id"])
    if handoff["host_reserve_bytes"] != host_floor:
        raise RuntimeError("Shortwave worker and supervisor host reserves differ")
    manifest["host_reserve_bytes"] = host_floor
    runtime = qualified_native_runtime_receipt(scope)
    resource_admit = _admission_callback(output,scope,runtime["preparation_cgroup"]["path"],started,
                                         task_cap=task_cap(),case_seconds=case_seconds,host_reserve_bytes=host_floor)
    manifest.update(source_sha=handoff["source_sha"], numa_placement=placement, case_seconds=case_seconds)
    if case["case_id"] == STREAMED_QREFINE_CASE:
        from src.runners.gate_cd_physical_continuation import (
            streamed_predecessor_fields,validate_streamed_predecessor_identity,
        )

        expected = validate_streamed_predecessor_identity(case,STREAMED_BANK_CASE)
        live = streamed_predecessor_fields(scope/"runs",STREAMED_BANK_CASE)
        mismatches = [name for name in expected if expected[name]!=live[name]]
        if mismatches:
            raise ValueError(f"Stopped streamed archive source differs: {', '.join(mismatches)}")
        manifest["verified_streamed_predecessor"] = {
            **live,"workflow_phase":"metadata_verified_payloads_rehashed_during_bank_reopen",
            "predecessor_live_owner_reused":False,
        }
    if case["case_id"] in COMPLETE_ARCHIVE_CASES:
        from src.runners.gate_cd_physical_continuation import resident_archive_fields,validate_resident_archive_identity

        expected = validate_resident_archive_identity(case)
        live = resident_archive_fields(scope/"runs")
        if live!=expected:
            raise ValueError("Required complete FFT archive differs from the frozen input")
        predecessor = scope/"runs"/case["initial_donor_case_id"]
        if predecessor.resolve(strict=True)!=predecessor:
            raise ValueError("Terminal physical checkpoint escaped the declared run directory")
        official = predecessor/"run_summary.json"
        prior_summary = json.loads(official.read_text()) if official.is_file() else {}
        if case["case_id"] == REFLECTION_TOLERANCE_CASE:
            # Compare two independently qualified stopping points on this same discretization.
            if (prior_summary.get("official_result") is not True
                or not 0 <= prior_summary["full_residual_relative"] <= 1e-8
                or prior_summary["source_sha"] != case["initial_donor_source_sha"]
                or prior_summary["input_sha256"] != case["initial_donor_input_sha256"]):
                raise ValueError("The strict reflection comparison field is unavailable or mismatched")
        elif prior_summary.get("official_result") is True:
            raise ValueError("The predecessor already produced an official field")
        terminal = json.loads((predecessor/"supervision.json").read_text())
        parent_run = json.loads((predecessor/"run_manifest.json").read_text())
        previous = parent_run["initial_expected_independent_residual"]
        if (terminal.get("status") not in ("CONTROLLED_STOP","COMPLETED_PROCESS_REVIEW_PENDING")
            or terminal.get("remaining_descendants")!=[] or terminal.get("final_cgroup_swap_current_bytes")!=0
            or terminal.get("source_sha")!=case["initial_donor_source_sha"]
            or terminal.get("input_sha256")!=case["initial_donor_input_sha256"]
            or not np.isfinite(previous) or not case["initial_expected_independent_residual"]<previous):
            raise ValueError("Complete archive continuation requires a stopped, independently improved field")
        verified_key = ("verified_resident_archive" if case["case_id"] in RESIDENT_CASES
                        else "verified_streamed_existing_archive")
        manifest[verified_key] = {**live,"numeric_reopen_status":"pending_full_hash_during_decode"}
        manifest["predecessor_initial_original_residual"] = previous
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
    if case["case_id"] == SELECTED_CASE:
        from src.runners.gate_cd_selected_correction import run_selected_correction
        return run_selected_correction(space,cfg,modes,layer_keys,case,manifest,scope,output,
                                       admit,geometry_seconds)

    initial_field = None
    initial_relative = None
    if case["case_id"] in PHYSICAL_CONTINUATION_CASES:
        from src.runners.gate_cd_physical_continuation import adopt_physical_field

        admit("shortwave_adopt_physical_initial_field", 2*16*space.size+(64<<20), estimate_basis={
            "includes":"saved source page cache, selected NPZ or read-only field and hash workspace",
        })
        initial_field,initial_proof = adopt_physical_field(scope/"runs",case,manifest)
        initial_relative = initial_proof["initial_independent_residual_on_original_rhs"]
        if case["case_id"] in COMPLETE_ARCHIVE_CASES:
            initial_proof["predecessor_adopted_original_residual"] = manifest["predecessor_initial_original_residual"]
        atomic_json(output/"initial_field_adoption.json",{
            **initial_proof,"source_sha":handoff["source_sha"],"input_sha256":loaded.input_sha256,
            "gate":"pending fresh independent original A replay in solver",
        })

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

    bank_root = None
    bank_identity = None
    bank_observer = None
    if case["case_id"] in ARCHIVE_CASES:
        from src.runners.gate_cd_physical_continuation import STREAMED_FACTOR_DIRECTORY

        cache_parent = scope/"factor_banks"
        cache_parent.mkdir(exist_ok=True)
        if cache_parent.resolve()!=cache_parent or not cache_parent.is_relative_to(scope):
            raise ValueError("Streamed factor cache root is outside the authorized scope")
        bank_root = cache_parent/STREAMED_FACTOR_DIRECTORY
        if bank_root.is_symlink() or bank_root.resolve().parent!=cache_parent:
            raise ValueError("Streamed factor bank path differs from its canonical scope")
        bank_identity = {
            "case_id":case["case_id"],"source_sha":handoff["source_sha"],
            "input_sha256":loaded.input_sha256,"runtime_receipt_sha256":handoff["runtime_receipt_sha256"],
            "window":handoff["shortwave_window"],
        }
        manifest["fft_factor_bank_directory"] = str(bank_root)
        atomic_json(output/"run_manifest.json",manifest)

        def bank_observer(receipt):
            atomic_json(output/"streamed_bank_receipt.json",receipt)

    result, _, _, _ = solve_pilot(
        space,cfg,modes,tolerance=case["full_residual_tolerance"],admit=admit,
        report=lambda message: print(message,flush=True),total_field=True,
        gmres_stop_fraction=1.0 if case["case_id"] == REFLECTION_TOLERANCE_CASE else 0.25,
        minimum_surface_order=(case["dtn_surface_quadrature_degree"]+2)//2,
        batch_layer_rhs=True, observe_solution=observe_solution,
        background_refinement=case.get("background_refinement_steps") == 1,
        layer_keys=layer_keys, observe_restart_field=restart_observer,
        observe_incident_background=incident_observer,
        initial_physical_field=initial_field, initial_residual_expected=initial_relative,
        max_steps=case.get("max_outer_steps",100),
        streamed_bank_root=bank_root,streamed_bank_identity=bank_identity,observe_streamed_bank=bank_observer,
        qualify_streamed_qwise=case["case_id"] == STREAMED_QREFINE_CASE,
        resident_archive_complete_sha256=(case["resident_archive_manifest_sha256"]
                                          if case["case_id"] in RESIDENT_CASES else None),
        streamed_existing_archive_complete_sha256=(case["resident_archive_manifest_sha256"]
                                                    if case["case_id"] == STREAMED_EXISTING_CASE else None),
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
