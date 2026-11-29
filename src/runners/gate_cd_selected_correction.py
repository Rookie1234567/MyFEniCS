"""Read-only checkpoint adoption for the bounded Gate-CD sector correction."""

import json
import os
from pathlib import Path
import shutil
from time import monotonic

import numpy as np

from src.common.strict_json import atomic_json
from src.runners.pstddm_fft_background import file_sha
from src.runners.pstddm_p6_convergence import DISK_RESERVE_BYTES
from src.solvers.cartesian_fft_background import FourierDtn
from src.solvers.cartesian_fft_pilot import incident_boundary_rhs, physical_surface_action
from src.solvers.cartesian_selected_sector_correction import compute_selected_correction


DONOR_KEYS = (
    "geometry_identity", "wavelength_nm", "degree", "cells_xyz", "axes_nm",
    "period_nm", "theta_deg", "phi_deg", "polarization", "signed_mode_bounds", "dtn_mode_count",
    "dtn_surface_quadrature_degree", "donor_compatibility_sha256", "donor_science_plan_sha256",
    "refractive_indices", "mode_phase_gauge", "port_modes",
    "k_in_nm_inverse", "s_polarization_vector",
)


def open_checkpoint(runs_root, case, manifest):
    root = runs_root.resolve(strict=True)
    directory = (root/case["donor_case_id"]).resolve(strict=True)
    if directory.parent!=root or directory.name!=case["donor_case_id"]:
        raise ValueError("Selected correction donor directory is outside its declared run")
    stop = json.loads((directory/"supervision.json").read_text())
    if (stop.get("status") not in ("CONTROLLED_STOP","COMPLETED_PROCESS_REVIEW_PENDING")
            or stop.get("remaining_descendants") != [] or stop.get("final_cgroup_swap_current_bytes") != 0):
        raise ValueError("Selected correction requires a terminal donor with task swap zero and no descendants")
    receipt_path = directory/f"restart_{case['donor_step']:03d}.json"
    if file_sha(receipt_path)!=case["donor_receipt_sha256"]:
        raise ValueError("Selected correction donor receipt SHA-256 mismatch")
    receipt = json.loads(receipt_path.read_text())
    source = json.loads((directory/"run_manifest.json").read_text())
    expected = json.loads(json.dumps(manifest))
    for key in DONOR_KEYS:
        if key not in source or source[key]!=expected[key]:
            raise ValueError(f"Selected correction donor mathematical identity mismatch: {key}")
    ids = {"source_sha":case["donor_source_sha"],"input_sha256":case["donor_input_sha256"]}
    if any(not all(container.get(key)==value for container in (source,receipt,stop))
           for key,value in ids.items()):
        raise ValueError("Donor input or source identity disagrees across supervision, manifest and checkpoint")
    if (receipt.get("kind")!="intermediate_physical_E_independent_original_equation"
            or receipt.get("official_field") is not False or receipt.get("step")!=case["donor_step"]
            or receipt.get("field_sha256")!=case["donor_field_sha256"]
            or receipt.get("field_dtype")!="complex128"):
        raise ValueError("Selected correction requires the declared intermediate physical E field")
    field_path = (directory/receipt["field_path"]).resolve(strict=True)
    if field_path.parent!=directory or field_path.name!=f"restart_{case['donor_step']:03d}_field.npy":
        raise ValueError("Checkpoint field path differs from the selected donor")
    if file_sha(field_path)!=case["donor_field_sha256"]:
        raise ValueError("Selected correction donor field SHA-256 mismatch")
    field = np.load(field_path,mmap_mode="r",allow_pickle=False)
    expected_shape = (manifest["independent_fe_rows"],)
    if field.dtype!=np.dtype("complex128") or field.shape!=expected_shape or list(field.shape)!=receipt["field_shape"]:
        raise ValueError("The donor field dtype or full coefficient ordering length differs")
    return field, receipt



def save_selected_basis_pair(output, q, direction, image, admit):
    """Persist the exact physical search basis and computed original-A image."""
    started = monotonic()
    payload = direction.nbytes + image.nbytes
    reserve = 32 << 20
    if shutil.disk_usage(output).free < DISK_RESERVE_BYTES+payload+reserve:
        raise OSError("Selected direction pair would cross the configured disk reserve")
    admit("selected_q_basis_pair_snapshot",payload+reserve,estimate_basis={
        "selected_q":q,"payload_bytes":payload,
        "includes":"new Z and W=A Z file pages, including dirty pages counted in cgroup",
    })
    buffers = (("Z","physical_search_direction",direction),("W","full_original_A_Z",image))
    records = {}
    for label, meaning, buffer in buffers:
        path = output/f"basis_q{q[0]:03d}_{q[1]:03d}_{label}.npy"
        temporary = path.with_suffix(".partial.npy")
        if path.exists():
            raise FileExistsError(path)
        with temporary.open("xb") as stream:
            np.save(stream,buffer,allow_pickle=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary,path)
        records[label] = {"filename":path.name,"role":meaning,"bytes":path.stat().st_size,
                          "sha256":file_sha(path),"shape":list(buffer.shape),"dtype":str(buffer.dtype)}
    return {"q":list(q),"files":records,"payload_bytes":payload,
            "write_sync_and_hash_seconds":monotonic()-started}

def save_selected_arrays(output, field, residual, admit):
    payload = field.nbytes+residual.nbytes
    workspace = payload+(32<<20)
    if shutil.disk_usage(output).free < DISK_RESERVE_BYTES+workspace:
        raise OSError("Selected correction snapshot would cross the configured disk reserve")
    admit("selected_q_physical_E_activity",workspace,estimate_basis={
        "includes":"two complete output arrays as dirty cgroup pages",
    })
    path = output/"selected_q_corrected_field_and_residual.npz"
    temporary = path.with_suffix(".partial.npz")
    if path.exists():
        raise FileExistsError(path)
    with temporary.open("xb") as stream:
        np.savez(stream,field=field,original_residual=residual)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary,path)
    return {"array_filename":path.name,"bytes":path.stat().st_size,"sha256":file_sha(path),
            "field_rows":int(field.size),"residual_sign":"b_minus_A_u"}


def run_selected_correction(space,cfg,modes,keys,case,manifest,scope,output,admit,geometry_seconds):
    started = monotonic()
    admit("selected_q_read_only_checkpoint",16*space.size+(64<<20),estimate_basis={
        "includes":"read-only saved field file pages counted in the task cgroup",
    })
    donor, witness = open_checkpoint(scope/"runs",case,manifest)
    evidence_identity = {
        "source_sha":manifest["source_sha"],"input_sha256":manifest["input_sha256"],
        "donor_case_id":case["donor_case_id"],"donor_step":case["donor_step"],
        "donor_receipt_sha256":case["donor_receipt_sha256"],"donor_field_sha256":case["donor_field_sha256"],
        "donor_source_sha":case["donor_source_sha"],"donor_input_sha256":case["donor_input_sha256"],
        "geometry_map_seconds":geometry_seconds,"donor_open_and_hash_seconds":monotonic()-started,
    }

    def save_evidence(data):
        atomic_json(output/"selected_q_correction.json",{**evidence_identity,**data})
    admit("selected_q_port_and_full_rhs", 5*16*space.size+(256<<20), estimate_basis={
        "includes":"all 272 ordered DtN modes and full incident RHS",
    })
    port_started = monotonic()
    surface_order = (case["dtn_surface_quadrature_degree"]+2)//2
    dtn = FourierDtn(space,cfg,modes,minimum_order=surface_order)
    rhs = incident_boundary_rhs(space,cfg,modes,minimum_order=surface_order)
    evidence_identity["ports_and_full_rhs_seconds"] = monotonic()-port_started

    def native(v):
        return space.check_action(v)+physical_surface_action(
            space,cfg,modes,v,minimum_order=surface_order+2)

    def production(v):
        return space.volume_apply(v)+dtn.apply_explicit_modes(v)

    basis_pairs = []
    basis_path = output/"selected_q_direction_basis.json"

    def write_basis_manifest(*, complete):
        atomic_json(basis_path, {
            **evidence_identity, "schema":"gate_cd_selected_q_direction_basis.v1",
            "selected_q_order":[[0,0],[1,0],[space.shape[0]-1,0]],
            "coefficient_order":"original_global_Cartesian_Nedelec_complex128",
            "n_rows":space.size, "requires_independent_W_equals_A_Z_check_before_reuse":True,
            "complete":complete, "pairs":basis_pairs,
        })

    def store_direction(q,direction,image):
        receipt = save_selected_basis_pair(output,q,direction,image,admit)
        basis_pairs.append(receipt)
        write_basis_manifest(complete=False)
        return receipt

    result,field,residual = compute_selected_correction(
        space,dtn,keys,donor,rhs,production,native,admit=admit,
        report=lambda message: print(message,flush=True),store_evidence=save_evidence,
        checkpoint_expected=(witness["original_rhs_norm"],witness["true_relative_residual"]),
        store_direction=store_direction,
    )
    began = monotonic()
    write_basis_manifest(complete=len(basis_pairs)==3)
    arrays = save_selected_arrays(output,field,residual,admit)
    improved = result["status"]=="FINITE_INDEPENDENT_IMPROVEMENT"
    summary = {**evidence_identity,**result,**arrays,
               "status":"GATE_CD_SELECTED_Q_DIAGNOSTIC_IMPROVED" if improved else "GATE_CD_SELECTED_Q_DIAGNOSTIC_FAIL",
               "direction_basis_complete":len(basis_pairs)==3,
               "direction_basis_manifest":basis_path.name,
               "direction_basis_manifest_sha256":file_sha(basis_path),
               "direction_basis_pair_count":len(basis_pairs),
               "direction_basis_sync_and_hash_seconds":sum(p["write_sync_and_hash_seconds"] for p in basis_pairs),
               "direction_basis_bytes":sum(a["bytes"] for p in basis_pairs for a in p["files"].values()),
               "snapshot_seconds":monotonic()-began,"selected_consumer_elapsed_seconds":monotonic()-started,
               "official_result":False, "completed_physical_pde":False}
    atomic_json(output/"run_summary.json",summary)
    return summary
