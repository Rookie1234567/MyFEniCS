"""Lossless rectangle import from the frozen gate_cd RCWA geometry lattice."""

from hashlib import file_digest
import json
from math import ceil
from pathlib import Path

import numpy as np


AUTHORITY_NPZ_SHA256 = "bb2072f99f83273968288dbda0cd3acbdea0611956d0830367730d9035ed00b8"
AUTHORITY_JSON_SHA256 = "9e2d6f891548171b8af1eca5acd040442c2809a7c1cc6d3cfc68bc89d2ff3163"
AUTHORITY_DIR = "gate_cd_geometry_r0.1_z1"
MATERIAL_NAMES = ("Air", "Si", "SiO2", "SiN", "SiGe")


def sha256(path):
    with Path(path).open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def layer_rectangles(labels):
    """Return x/y integer half-open rectangles and exact positive material labels."""
    open_rectangles = {}
    for x, row in enumerate(labels):
        edges = np.r_[0, 1 + np.flatnonzero(row[1:] != row[:-1]), len(row)]
        runs = {(int(lo), int(hi), int(row[lo])) for lo, hi in zip(edges[:-1], edges[1:])
                if row[lo] != 0}
        for run, start in tuple(open_rectangles.items()):
            if run not in runs:
                yield start, x, *run
                del open_rectangles[run]
        for run in sorted(runs):
            if run not in open_rectangles:
                open_rectangles[run] = x
    for run, start in open_rectangles.items():
        yield start, len(labels), *run


def material_labels(delta, beta, metadata):
    """Classify by the exact original wavelength-independent material labels."""
    if delta.shape != beta.shape:
        raise ValueError("Original delta/beta arrays differ in shape")
    unknown = np.iinfo(np.uint8).max
    labels = np.full(delta.shape, unknown, dtype=np.uint8)
    for index, name in enumerate(MATERIAL_NAMES):
        source = metadata[name]
        # The original simulator stores binary32 material labels in a binary64 grid.
        # Compare the exact encoded pairs rather than applying a nearest-label tolerance.
        d, b = np.float32(source["delta"]), np.float32(source["beta"])
        selected = (delta == d) & (beta == b)
        if np.any(labels[selected] != unknown):
            raise ValueError("More than one physical material label matches a pixel")
        labels[selected] = index
    if np.any(labels == unknown):
        raise ValueError("An original (delta,beta) pair has no exact named material")
    poly = metadata["Si_poly"]
    si = metadata["Si"]
    if (poly["delta"], poly["beta"]) != (si["delta"], si["beta"]):
        raise ValueError("This frozen geometry expects Si and Si_poly to share one label")
    return labels


def _layer_axis(archive, metadata):
    z_count = metadata["n_layers"]
    layers = {}
    for array_name, field in (("cdz", "layer_thickness_nm"), ("tz", "layer_center_z_nm")):
        array = archive[array_name]
        if (array.shape != (z_count, metadata["nx"] * metadata["ny"])
                or not np.all(array == array[:, :1]) or not np.array_equal(array[:, 0], metadata[field])):
            raise ValueError("Original z cell data differ from the frozen per-layer metadata")
        layers[array_name] = array[:, 0].copy()
    centers, widths = layers["tz"], layers["cdz"]
    lo, hi = centers-widths/2, centers+widths/2
    if (np.any(widths <= 0.) or not np.isclose(lo[0], 0., rtol=0., atol=4e-14)
            or not np.isclose(hi[-1], 230., rtol=0., atol=4e-14)
            or not np.allclose(lo[1:], hi[:-1], rtol=0., atol=4e-14)):
        raise ValueError("Original gate_cd slices do not span a contiguous 0–230 nm region")
    # At a shared face, consecutive center +/- half-thickness can differ by
    # machine rounding. The frozen RCWA plot uses each new cell's lower edge.
    return np.r_[lo, hi[-1]]


def _horizontal_axis(archive, metadata, axis):
    step = float(archive["cdx0" if axis == "x" else "cdy0"])
    count = metadata["nx" if axis == "x" else "ny"]
    centers = archive[f"{axis}_grid"]
    edges = -25. + step*np.arange(count+1, dtype=float)
    if (count != 500 or step != 0.1 or edges[-1] != 25.
            or not np.allclose(centers, edges[:-1]+0.5*step, rtol=0., atol=2e-14)):
        raise ValueError("The RCWA voxel centers do not match the frozen 50 nm cell")
    return edges


def load_gate_cd_geometry(directory):
    """Validate the original geometry and verify its rectangle representation pixelwise."""
    path = Path(directory)
    archive_path, metadata_path = [path/f"geometry_r0.1_z1.{suffix}" for suffix in ("npz", "json")]
    if sha256(archive_path) != AUTHORITY_NPZ_SHA256 or sha256(metadata_path) != AUTHORITY_JSON_SHA256:
        raise ValueError("Frozen gate_cd authority hashes differ")
    meta = json.loads(metadata_path.read_text())
    if (meta.get("n_layers"), meta.get("nx"), meta.get("ny")) != (39, 500, 500):
        raise ValueError("Unexpected gate_cd array dimensions")
    with np.load(archive_path, allow_pickle=False) as saved:
        x, y = [_horizontal_axis(saved, meta, axis) for axis in ("x", "y")]
        z = _layer_axis(saved, meta)
        if not np.array_equal(saved["pitch"], [50., 50.]):
            raise ValueError("The frozen geometry does not have a 50×50 nm period")
        labels = material_labels(saved["delta"], saved["beta"], meta["physical_materials"])
        labels = labels.reshape(39, 500, 500)
    rectangles = []
    material_counts = np.bincount(labels.ravel(), minlength=len(MATERIAL_NAMES))
    for k, layer in enumerate(labels):
        rebuilt = np.zeros_like(layer)
        for ix, jx, iy, jy, code in layer_rectangles(layer):
            if np.any(rebuilt[ix:jx, iy:jy]):
                raise ArithmeticError("Gate_cd rectangular pieces overlap")
            rebuilt[ix:jx, iy:jy] = code
            rectangles.append({
                "region": MATERIAL_NAMES[code], "layer": k,
                "bounds_nm": [[float(x[ix]), float(x[jx])], [float(y[iy]), float(y[jy])],
                              [float(z[k]), float(z[k+1])]],
            })
        if not np.array_equal(rebuilt, layer):
            raise ArithmeticError("The rectangular representation differs from the original labels")
    # Keep every material plane. Split only layers where a single interval
    # would be wider than the 10 nm trial FE mesh length.
    zz = [-10., float(z[0])]
    for lo, hi in zip(z[:-1], z[1:]):
        divisions = ceil((hi-lo)/10.)
        zz.extend(float(lo + (hi-lo)*i/divisions) for i in range(1, divisions))
        zz.append(float(hi))
    zz.append(240.)
    xy = list(range(-25, 26, 10))
    axes = [xy, xy, zz]
    rectangles.append({"region": "Si", "layer": None,
                       "bounds_nm": [[-25., 25.], [-25., 25.], [-10., 0.]]})
    return axes, rectangles, {
        "authority_geometry_sha256": AUTHORITY_NPZ_SHA256,
        "authority_metadata_sha256": AUTHORITY_JSON_SHA256,
        "original_input_sha256": meta["input_sha256"],
        "original_lattice_shape": list(labels.shape),
        "original_array_axis_order": "z,x,y",
        "original_material_voxel_counts": dict(zip(MATERIAL_NAMES, map(int, material_counts))),
        "original_layers_nm": z.tolist(),
        "original_devices": meta["device_names"],
        "source_translation": "preserved_rcwa_centred_xy_and_material_boundaries",
        "finite_element_geometry_rule": "pixelwise_verified_rectangles_exact_intersection",
        "substrate_top_nm": 0., "top_termination_plane_nm": 240., "bottom_termination_plane_nm": -10.,
        "rectangle_count_with_explicit_substrate": len(rectangles),
        "Si_poly_geometry_label": "Si",
        "old_delta_beta_role": "exact_binary32_original_geometry_labels_in_binary64_grid_only",
    }
