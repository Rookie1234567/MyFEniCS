"""Compact evidence for actual physical iterates on the regular Gate-CD grid."""

import hashlib
import os
from pathlib import Path

import numpy as np

from src.common.strict_json import atomic_json


def make_restart_observer(output: Path, source_sha: str, input_sha: str, admit):
    def save(step, field, residual, rhs_norm, sector_ranking):
        name = f"restart_{step:03d}_field.npy"
        path = output / name
        tmp = path.with_suffix(".partial.npy")
        admit("physical_iterate_snapshot", field.nbytes + (32 << 20), estimate_basis={
            "step": step, "includes": "new field file dirty pages and bounded I/O",
        })
        if path.exists():
            raise FileExistsError(path)
        with tmp.open("xb") as stream:
            np.save(stream, field, allow_pickle=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        atomic_json(output / f"restart_{step:03d}.json", {
            "kind": "intermediate_physical_E_independent_original_equation",
            "source_sha": source_sha, "input_sha256": input_sha, "step": step,
            "field_path": name, "field_sha256": digest, "field_shape": list(field.shape),
            "field_dtype": str(field.dtype), "original_rhs_norm": rhs_norm,
            "true_relative_residual": float(np.linalg.norm(residual)) / rhs_norm,
            "residual_by_transverse_fft_block": sector_ranking,
            "official_field": False,
        })
    return save
