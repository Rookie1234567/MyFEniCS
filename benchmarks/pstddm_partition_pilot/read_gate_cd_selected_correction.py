"""Read the selected-q artifact without creating a mesh or allocating full arrays."""

import argparse
import hashlib
import json
import math
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from numpy.lib import format as npy


def saved_array_norm(archive, member, rows, *, chunk_rows=1 << 17):
    with archive.open(member) as stream:
        version = npy.read_magic(stream)
        if version == (1, 0):
            shape, fortran, dtype = npy.read_array_header_1_0(stream)
        elif version == (2, 0):
            shape, fortran, dtype = npy.read_array_header_2_0(stream)
        else:
            raise ValueError(f"Unexpected NPY header version {version}")
        if shape != (rows,) or fortran or dtype != np.dtype("complex128"):
            raise ValueError("Unexpected saved vector shape, ordering or dtype")
        squares = []
        for lo in range(0,rows,chunk_rows):
            count = min(chunk_rows,rows-lo)
            raw = stream.read(count*dtype.itemsize)
            values = np.frombuffer(raw,dtype)
            if values.size!=count or not np.isfinite(values).all():
                raise ValueError("Missing or nonfinite saved complex values")
            squares.append(float(np.vdot(values,values).real))
        if stream.read(1):
            raise ValueError("Saved array has trailing payload")
    return math.sqrt(math.fsum(squares))



def verify_basis(run, summary):
    path = (run/summary["direction_basis_manifest"]).resolve(strict=True)
    if path.parent!=run or path.name!="selected_q_direction_basis.json":
        raise ValueError("Direction basis manifest escaped its run")
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest!=summary["direction_basis_manifest_sha256"]:
        raise ValueError("Direction basis manifest hash differs")
    basis = json.loads(path.read_text())
    if (basis.get("schema")!="gate_cd_selected_q_direction_basis.v1"
            or basis.get("coefficient_order")!="original_global_Cartesian_Nedelec_complex128"
            or basis.get("n_rows")!=summary["field_rows"] or any(
                basis[k]!=summary[k] for k in ("source_sha","input_sha256","donor_field_sha256")
            )):
        raise ValueError("Direction basis source, RHS donor or coefficient identity differs")
    pairs = basis["pairs"]
    if (len(pairs)!=summary["direction_basis_pair_count"]
            or [row["q"] for row in pairs]!=basis["selected_q_order"]
            or basis["complete"] is not True or summary["direction_basis_complete"] is not True
            or basis["requires_independent_W_equals_A_Z_check_before_reuse"] is not True):
        raise ValueError("Saved direction basis is incomplete or has the wrong q order")
    total = 0
    for row in pairs:
        q = row["q"]
        for name, role in (("Z","physical_search_direction"),("W","full_original_A_Z")):
            meta = row["files"][name]
            path = (run/meta["filename"]).resolve(strict=True)
            if (path.parent!=run or path.name!=f"basis_q{q[0]:03d}_{q[1]:03d}_{name}.npy"
                    or meta["role"]!=role or meta["shape"]!=[basis["n_rows"]] or meta["dtype"]!="complex128"
                    or path.stat().st_size!=meta["bytes"]):
                raise ValueError("Saved basis role, shape, byte count or path differs")
            with path.open("rb") as stream:
                if hashlib.file_digest(stream,"sha256").hexdigest()!=meta["sha256"]:
                    raise ValueError("Saved direction array hash differs")
            mapping = np.load(path,mmap_mode="r",allow_pickle=False)
            if list(mapping.shape)!=meta["shape"] or str(mapping.dtype)!=meta["dtype"]:
                raise ValueError("Saved direction array header differs")
            total += meta["bytes"]
    if total!=summary["direction_basis_bytes"]:
        raise ValueError("Direction basis total byte count differs")
    return {"manifest_sha256":digest,"pairs":len(pairs),"bytes":total,
            "status":"BASIS_IDENTITY_VERIFIED_EXPECT_FRESH_ORIGINAL_A_CHECK_BEFORE_REUSE"}

def read_saved(run):
    run = run.resolve(strict=True)
    summary = json.loads((run/"run_summary.json").read_text())
    supervision = json.loads((run/"supervision.json").read_text())
    if summary.get("official_result") is not False or summary.get("completed_physical_pde") is not False:
        raise ValueError("The selected correction artifact must remain an intermediate diagnostic")
    if supervision.get("remaining_descendants") != [] or supervision.get("final_cgroup_swap_current_bytes") != 0:
        raise ValueError("Missing cleanup or zero-task-swap evidence")
    if any(summary[k]!=supervision[k] for k in ("input_sha256","source_sha")):
        raise ValueError("Saved input and source differ from the supervised record")
    path = (run/summary["array_filename"]).resolve(strict=True)
    if path.parent!=run or path.name!="selected_q_corrected_field_and_residual.npz":
        raise ValueError("Saved vector file escaped its run identity")
    with path.open("rb") as stream:
        sha = hashlib.file_digest(stream, "sha256").hexdigest()
    if path.stat().st_size!=summary["bytes"] or sha!=summary["sha256"]:
        raise ValueError("Saved diagnostic artifact content identity differs")
    with ZipFile(path) as archive:
        if sorted(archive.namelist()) != ["field.npy","original_residual.npy"]:
            raise ValueError("Unexpected vector members in the diagnostic pack")
        field_norm = saved_array_norm(archive,"field.npy",summary["field_rows"])
        residual_norm = saved_array_norm(archive,"original_residual.npy",summary["field_rows"])
    rhs_norm = float(summary["rhs_norm"])
    if not math.isfinite(rhs_norm) or rhs_norm <= 0.:
        raise ValueError("Original RHS norm is invalid")
    observed = residual_norm/rhs_norm
    stated = float(summary["relative_original_residual_after"])
    if not math.isfinite(stated) or abs(observed-stated)>1e-12*max(observed,abs(stated),1.):
        raise ArithmeticError("Packed residual norm differs from the original-A audit")
    basis = verify_basis(run,summary) if summary.get("direction_basis_complete") is True else None
    return {"status":"SELECTED_CORRECTION_SAVED_VECTORS_VERIFIED","basis":basis,
            "run":str(run),"array_sha256":sha,"field_norm":field_norm,"residual_norm":residual_norm,
            "relative_original_residual":observed,"official_field":False,
            "scope":"saved-vector identity and residual norm; no repeat FE or target A application"}


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    print(json.dumps(read_saved(parser.parse_args().run),indent=2,allow_nan=False))
