"""Read saved Gate-CD fields and compare independent volume reciprocity to port amplitudes."""

import argparse
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--scope", required=True, type=Path)
args = parser.parse_args()
scope = args.scope.resolve(strict=True)
source = scope/"source"
sys.path.insert(0, str(source))

from src.common.analytic_fields_3d import _fresnel_components
from src.common.modes_3d import incident_power_3d, positive_sqrt
from src.geometry.gate_cd_rectangles import AUTHORITY_DIR, load_gate_cd_geometry
from src.io.input_loader import load_dat_input
from src.runners.gate_cd_cartesian_fft import build_config, load_materials
from src.solvers.cartesian_nedelec import CartesianNedelec, MaterialBox, gauss, values


def read_json(path):
    return json.loads(path.read_text())


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def top_channel(space, cfg, mode):
    """Unconjugated Lorentz partner for a vacuum upward propagating mode."""
    k_t = np.array((mode.alpha.real, mode.gamma.real))
    beta = mode.beta.real
    e = np.asarray(mode.e_vector.real)
    test_down = np.r_[-k_t, -beta]
    test_up = np.r_[-k_t, beta]
    reflected_e = e*np.array((1., 1., -1.))
    relation_scale = max(np.linalg.norm(e), 1.)
    if (abs(np.dot(test_down, e)) > 1e-11*relation_scale
            or abs(np.dot(test_up, reflected_e)) > 1e-11*relation_scale):
        raise ValueError("Reciprocal test polarization does not satisfy transversality")
    # Top-air reciprocity normalization from the difference of surface fluxes.
    top_normal = np.array((0., 0., 1.))
    h_out = np.cross(np.r_[k_t, beta], e)/cfg.k0
    h_test = np.cross(test_down, e)/cfg.k0
    wronskian = np.dot(np.cross(e, h_test)-np.cross(e, h_out), top_normal)
    if abs(wronskian+2*beta/cfg.k0) > 1e-13:
        raise ValueError("Incorrect incoming/outgoing polarization flux pairing")
    beta_si = positive_sqrt((cfg.k0*cfg.substrate_index)**2 - np.dot(k_t, k_t))
    if mode.polarization in ("s", "x", "y"):
        adm_air, adm_si = beta/cfg.k0, beta_si/cfg.k0
    else:
        adm_air, adm_si = cfg.k0/beta, cfg.substrate_index**2*cfg.k0/beta_si
    reflection = (adm_air-adm_si)/(adm_air+adm_si)
    incident_reference = 0j
    if mode.m == mode.n == 0:
        amp = (np.dot(e[:2], cfg.polarization_vector[:2])
               /mode.electric_tangential_norm_sq)
        incident_reference = amp*reflection*np.exp(1j*beta*cfg.physical_z_max)
    # Both reciprocal waves are normalized to an incoming unit E at the same
    # physical top plane used by the saved surface amplitudes. At z=0 the
    # reciprocal downward wave acquires its accumulated phase.
    common_phase = np.exp(1j*beta*cfg.physical_z_max)
    waves = ((test_down, common_phase*e), (test_up, common_phase*reflection*reflected_e))
    area = cfg.period_x*cfg.period_y
    normalization = -1j*cfg.k0/(area*wronskian)
    return waves, normalization, incident_reference


def normalization_controls(space, cfg, selected):
    """Analytic flat Fresnel and an independent E/H sheet jump control."""
    controls = {}
    for polarization in ("s", "p"):
        normal = next(m for m in selected if m.m == m.n == 0 and m.polarization == polarization)
        specific = replace(cfg, polarization_kind=polarization)
        _, kr, _, _, reflected_e0, _ = _fresnel_components(specific)
        expected = (np.vdot(normal.e_vector[:2], reflected_e0[:2])
                    /normal.electric_tangential_norm_sq
                    *np.exp(1j*kr[2]*cfg.physical_z_max))
        _, _, background = top_channel(space, specific, normal)
        flat_error = float(abs(background-expected))

        m = next(m for m in selected if (m.m, m.n, m.polarization) == (0,-2,polarization))
        waves, normalization, no_background = top_channel(space, cfg, m)
        assert no_background == 0j
        plane_z = 37.125
        e_t = m.e_vector[:2].real
        length_t = np.linalg.norm(e_t)
        e_unit = np.r_[e_t/length_t,0.]
        sheet = (5e-6+3e-6j)*e_unit
        area = cfg.period_x*cfg.period_y
        volume_test = area*sum(np.dot(sheet,e)*np.exp(1j*k[2]*plane_z) for k,e in waves)
        reciprocity_amplitude = normalization*volume_test
        # Tangential H jump from J_sheet = -i*k0*P:
        # E_t just above equals E_down(1 + r exp(2i beta z_sheet));
        # n x (H_above - H_below) equals -2Y*E_down.
        beta = m.beta.real
        beta_si = positive_sqrt((cfg.k0*cfg.substrate_index)**2-m.alpha**2-m.gamma**2)
        if polarization == "s":
            y1, y2 = beta/cfg.k0, beta_si/cfg.k0
        else:
            y1, y2 = cfg.k0/beta, cfg.substrate_index**2*cfg.k0/beta_si
        reflection = (y1-y2)/(y1+y2)
        sheet_tangent_amplitude = 1j*cfg.k0*np.dot(sheet,e_unit)/(2*y1)
        amplitude_at_top = (sheet_tangent_amplitude*(1+reflection*np.exp(2j*beta*plane_z))
                           *np.exp(1j*beta*(cfg.physical_z_max-plane_z))/length_t)
        sheet_relative = float(abs(amplitude_at_top-reciprocity_amplitude)/abs(amplitude_at_top))
        tangential_flux_check = float(abs(y1*length_t**2-beta/cfg.k0))
        if flat_error > 1e-12 or sheet_relative > 1e-12 or tangential_flux_check > 1e-12:
            raise ArithmeticError("Reciprocity amplitude/phase/flux normalization control failed")
        controls[polarization] = {
            "flat_fresnel_amplitude_abs_error": flat_error,
            "weak_nonzero_sheet_amplitude": [amplitude_at_top.real, amplitude_at_top.imag],
            "weak_sheet_amplitude_relative_error": sheet_relative,
            "tangential_power_abs_error": tangential_flux_check,
            "sheet_order": [m.m,m.n], "sheet_z_nm": plane_z,
        }
    return controls


def volume_readout(space, cfg, field, modes, order):
    node, weight = gauss(order)
    cache = {}

    def integral_1d(axis, width, bound, comp, frequency):
        key = (axis, width, bound, comp, frequency)
        if key not in cache:
            low, high = bound
            offset = low + (high-low)*node
            basis = values(space.degree, axis == comp, offset/width)
            cache[key] = basis.T @ ((high-low)*weight*np.exp(1j*frequency*offset))
        return cache[key]

    channels = [top_channel(space, cfg, mode) for mode in modes]
    integral = np.zeros(len(channels), dtype=np.complex128)
    for material in space.materials:
        if material.bounds[2][1] <= 0.:
            # The explicit substrate shares the reference silicon epsilon.
            if material.epsilon != cfg.substrate_index**2:
                raise ValueError("Volume source below the reference silicon plane")
            continue
        if material.bounds[2][0] < 0.:
            raise ValueError("A material region crosses the reference interface")
        contrast = material.epsilon-complex(cfg.n_air)**2
        for cell, lower, widths, bounds in space.material_boxes(material.name):
            local = space.phases[cell]*field[space.indices[cell]]
            coefficients = [local[sl].reshape(shape) for sl, shape in
                            zip(space.component_slices, space.local_shapes)]
            for j, (waves, _, _) in enumerate(channels):
                value = 0j
                for k, vector in waves:
                    start_phase = np.exp(1j*np.dot(k, lower))
                    for comp, c in enumerate(coefficients):
                        if vector[comp] == 0.:
                            continue
                        p = [integral_1d(a, widths[a], bounds[a], comp, k[a]) for a in range(3)]
                        value += start_phase*vector[comp]*np.einsum("i,j,k,ijk->", *p, c)
                integral[j] += contrast*value
    return { (mode.m, mode.n, mode.polarization): bg + norm*v
            for mode, (_, norm, bg), v in zip(modes, channels, integral)}


input_dir = source/"input/pstddm_p6_convergence_workstation"
axes, rectangles, authority = load_gate_cd_geometry(scope/"preparation"/AUTHORITY_DIR)
index, indices_receipt = load_materials(input_dir/"gate_cd_13p5_materials.json")
document = load_dat_input(input_dir/"gate_cd_13p5_p6_h10_fft.dat").document
cfg, all_modes = build_config(document, index, axes)
space = CartesianNedelec(axes, 6, (cfg.kx, cfg.ky), materials=tuple(
    MaterialBox(f"{r['region']}_{i:04d}", index[r["region"]]**2, r["bounds_nm"])
    for i, r in enumerate(rectangles)), eps_air=1.+0j, k0=cfg.k0)
orders = {(0, 0), (0, -2), (1, -2), (1, -1)}
selected = [mode for mode in all_modes if mode.side == "top" and (mode.m, mode.n) in orders]
if len(selected) != 2*len(orders) or not all(m.propagating for m in selected):
    raise ValueError("Diagnostic orders must all be physical top propagating s/p channels")

controls = normalization_controls(space, cfg, selected)
result = {}
for name in ("gate_cd_13p5_p6_h10_fft", "gate_cd_13p5_p6_h10_direct_retry1"):
    directory = scope/"runs"/name
    path, modes_path = directory/"gate_cd_vectors.npz", directory/"gate_cd_modes.json"
    evidence = read_json(directory/"artifact_hashes.json")
    manifest, stats = [read_json(directory/f"{stem}.json") for stem in ("run_manifest", "run_summary")]
    for member in (path, modes_path, directory/"run_summary.json", directory/"run_manifest.json"):
        if sha(member) != evidence[member.name]["sha256"]:
            raise ValueError(f"Saved gate_cd/readback input hash differs {member}")
    if (not stats["numerical_gate_pass"] or manifest["geometry"]["authority_geometry_sha256"]
            != authority["authority_geometry_sha256"] or manifest["field_formulation"] != "total_field_dtn_port"):
        raise ValueError("Need a numerically qualified total field with the same rectangles")
    with np.load(path, allow_pickle=False) as saved:
        field = saved["solution"]
        if field.shape != (space.size,) or field.dtype != np.complex128 or not np.isfinite(field).all():
            raise ValueError("Saved total field shape/type is inconsistent")
    stored = {(m["m"],m["n"],m["polarization"]): m for m in read_json(modes_path) if m["side"] == "top"}
    diagnostic = [volume_readout(space,cfg,field,selected,order) for order in (15,20)]
    manifest_rows = []
    for mode in selected:
        k = mode.m, mode.n, mode.polarization
        a_surface = complex(*stored[k]["amplitude"])
        a_volume = diagnostic[1][k]
        scale = mode.power_per_unit_amplitude/incident_power_3d(cfg)
        manifest_rows.append({
            "order_polarization": list(k), "beta_nm_inverse": mode.beta.real,
            "surface_amplitude": [a_surface.real,a_surface.imag],
            "volume_amplitude": [a_volume.real,a_volume.imag],
            "amplitude_absolute_difference": abs(a_surface-a_volume),
            "higher_quadrature_absolute_difference": abs(diagnostic[0][k]-a_volume),
            "surface_reflectance": float(abs(a_surface)**2*scale),
            "volume_reflectance": float(abs(a_volume)**2*scale),
            "reflectance_absolute_difference": float(abs(abs(a_volume)**2-abs(a_surface)**2)*scale),
        })
    result[name] = {"source_sha": manifest["source_sha"], "field_sha256": sha(path),
                    "phase_plane_top_nm": cfg.physical_z_max, "rows": manifest_rows}

out = scope/"preparation/gate_cd_13p5_volume_reciprocity_diagnostic.json"
with out.open("x") as stream:
    json.dump({"status": "DIAGNOSTIC_SAVED_FIELDS_ONLY", "quadrature_orders_used": [15,20],
               "source": result, "analytic_normalization_controls": controls}, stream, indent=2, allow_nan=False)
    stream.write("\n")
print(out, sha(out))
print(json.dumps(result, allow_nan=False))
