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
    return {"status":"SELECTED_CORRECTION_SAVED_VECTORS_VERIFIED",
            "run":str(run),"array_sha256":sha,"field_norm":field_norm,"residual_norm":residual_norm,
            "relative_original_residual":observed,"official_field":False,
            "scope":"saved-vector identity and residual norm; no repeat FE or target A application"}


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    print(json.dumps(read_saved(parser.parse_args().run),indent=2,allow_nan=False))
