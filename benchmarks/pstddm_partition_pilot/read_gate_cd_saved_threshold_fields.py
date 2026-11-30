"""Re-evaluate powers and the physical E-field L2 change for saved Gate-CD iterates."""
import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import sys
from time import monotonic

import numpy as np


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, indent=2, allow_nan=False))
    os.replace(tmp, path)


def field_changes(space, reference, comparisons):
    from src.solvers.cartesian_nedelec import apply_mass
    energies = {}
    for label, field in {"final": reference, **comparisons}.items():
        energies[label] = []
        for group in space.groups:
            for start in range(0, len(group.indices), 32):
                rows = group.indices[start:start+32]
                values = field[rows]
                if label != "final":
                    values -= reference[rows]
                values *= group.phases[start:start+32]
                action = np.zeros_like(values)
                apply_mass(space.degree, group.widths, None, values, action,
                           space.local_shapes, space.component_slices, 1.)
                integral = float(np.vdot(values, action).real)
                if not math.isfinite(integral) or integral < 0:
                    raise ValueError("Invalid volume mass norm")
                energies[label].append(integral)
    norm = math.fsum(energies["final"])
    return {k:math.sqrt(math.fsum(energies[k])/norm) for k in comparisons}


def audit(scope, case, output):
    source = scope/"source"
    sys.path.insert(0, str(source))
    run = scope/"runs"/case
    prep = scope/"preparation"
    records = json.loads((run/"artifact_hashes.json").read_text())
    def checked(name):
        path = run/name
        if path.resolve(strict=True).parent != run or digest(path) != records[name]["sha256"]:
            raise ValueError(f"Corrupt run artifact {name}")
        return path
    def read(name):
        return json.loads(checked(name).read_text())
    started = monotonic()
    manifest, identity = read("run_manifest.json"), read("supervisor_identity.json")
    accepted = json.loads((prep/"gate_cd_shortwave_resident_terminal.json").read_text())
    if not (accepted["official_qualification_verified"] and manifest["case_id"] == case
            and accepted["run_summary_sha256"] == records["run_summary.json"]["sha256"]
            and manifest["source_sha"] == identity["source_sha"]
            and manifest["input_sha256"] == identity["input_sha256"]):
        raise ValueError("Official terminal identity differs")
    files = ["src/runners/gate_cd_cartesian_shortwave.py","src/solvers/gate_cd_continuous_cartesian.py",
             "src/solvers/cartesian_nedelec.py","src/solvers/cartesian_fft_pilot.py",
             "src/solvers/cartesian_fft_background.py","src/common/analytic_fields_3d.py","src/common/modes_3d.py"]
    for name in files:
        if digest(source/name) != identity["source_hashes"][name]:
            raise ValueError(f"Scientific source changed for {name}")
    from src.runners.gate_cd_cartesian_shortwave import build_shortwave_config
    from src.solvers.cartesian_fft_background import FourierDtn
    from src.solvers.cartesian_fft_pilot import modal_observables
    from src.solvers.gate_cd_continuous_cartesian import ContinuousGateCd
    terminal_power = read("run_summary.json")["power"]
    terminal_modes = read("gate_cd_modes.json")
    snapshots = {}
    hashes = {}
    residual = {}
    for step in (30,60):
        label = str(step)
        receipt = read(f"restart_{step:03d}.json")
        name = f"restart_{step:03d}_field.npy"
        if (receipt["step"] != step or receipt["field_path"] != name
                or receipt["source_sha"] != manifest["source_sha"] or receipt["input_sha256"] != manifest["input_sha256"]
                or receipt["field_sha256"] != records[name]["sha256"]):
            raise ValueError(f"Checkpoint identity differs for {step}")
        snapshots[label] = np.load(checked(name), mmap_mode="r", allow_pickle=False)
        hashes[label] = receipt["field_sha256"]
        residual[label] = receipt["true_relative_residual"]
    with np.load(checked("gate_cd_vectors.npz"), allow_pickle=False) as zipped:
        final = zipped["solution"]
    hashes["final_npz"] = records["gate_cd_vectors.npz"]["sha256"]
    residual["final"] = accepted["full_residual_relative"]
    for v in [*snapshots.values(), final]:
        if v.shape != (manifest["independent_fe_rows"],) or v.dtype != np.dtype("complex128"):
            raise ValueError("Field layout differs")
    axes = tuple(np.array(v) for v in manifest["axes_nm"])
    indices = {key:complex(*nk) for key,nk in manifest["refractive_indices"].items()}
    cfg,modes = build_shortwave_config(manifest,indices,axes)
    geometry = read("volume_geometry.json")
    def check_geometry(value):
        if value != geometry:
            raise ValueError("Reconstructed geometry differs")
    before_geometry = monotonic()
    space = ContinuousGateCd(axes,manifest["degree"],(cfg.kx,cfg.ky),indices=indices,k0=cfg.k0,audit=check_geometry)
    dtn = FourierDtn(space,cfg,modes,minimum_order=(manifest["dtn_surface_quadrature_degree"]+2)//2)
    times = {"load":before_geometry-started, "geometry_ports":monotonic()-before_geometry}
    powers = {}
    by_mode = {}
    modekey = lambda r: (r["side"],r["m"],r["n"],r["polarization"])
    expected = {modekey(r) for r in terminal_modes}
    if len(expected) != manifest["dtn_mode_count"]:
        raise ValueError("Incomplete mode list")
    for label,field in {**snapshots,"final":final}.items():
        start = monotonic()
        power = modal_observables(space,dtn,field,total_field=True)
        entries = power.pop("modes")
        by_mode[label] = {modekey(r):r for r in entries}
        if len(entries)!=len(expected) or set(by_mode[label])!=expected:
            raise ValueError("Mode identities differ")
        if set(power["A_volume_by_region"])!=set(terminal_power["A_volume_by_region"]):
            raise ValueError("Absorbing region inventory differs")
        powers[label] = power
        times["power_"+label] = monotonic()-start
    np.testing.assert_allclose([by_mode["final"][modekey(r)]["power_fraction"] for r in terminal_modes],
                               [r["power_fraction"] for r in terminal_modes],rtol=1e-11,atol=1e-20)
    for metric in ("R_total","T_total","A_volume_total","energy_defect"):
        np.testing.assert_allclose(powers["final"][metric],terminal_power[metric],rtol=1e-11,atol=5e-14)
    for region,x in powers["final"]["A_volume_by_region"].items():
        np.testing.assert_allclose(x,terminal_power["A_volume_by_region"][region],rtol=1e-11,atol=1e-17)
    begin = monotonic()
    l2 = field_changes(space,final,snapshots)
    times["volume_field_norms"] = monotonic()-begin
    csvpath = output.with_suffix(".csv")
    with csvpath.open("w",newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["side","m","n","polarization","propagating"]+
                       [s+"_"+key for s in by_mode for key in ("power","amplitude_re","amplitude_im")])
        for key in sorted(expected):
            row = list(key)+[by_mode["final"][key]["propagating"]]
            for label in by_mode:
                value = by_mode[label][key]
                row.extend([value["power_fraction"],*value["amplitude"]])
            writer.writerow(row)
    end = dict(case_id=case,source=manifest["source_sha"],input=manifest["input_sha256"],hashes=hashes,
               comparison_script_sha256=digest(Path(__file__)),accepted_terminal_sha256=digest(prep/"gate_cd_shortwave_resident_terminal.json"),
               residual=residual,powers=powers,relative_E_volume_L2_against_final=l2,
               mode_csv_sha256=digest(csvpath),mode_count=len(expected),seconds=times,wall_seconds=monotonic()-started)
    write_json(output,end)
    print(json.dumps({"residual":residual,"relative_E_volume_L2_against_final":l2,"seconds":times}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--scope", required=True, type=Path)
    parser.add_argument("--case", required=True)
    parser.add_argument("--output", required=True, type=Path)
    opts = parser.parse_args()
    audit(opts.scope,opts.case,opts.output)

