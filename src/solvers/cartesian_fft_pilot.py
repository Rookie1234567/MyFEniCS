"""13.5 nm cut-cell H(curl) pilot and independently contracted residual."""

from time import monotonic

import numpy as np
from scipy.sparse.linalg import gmres, LinearOperator

from src.common.analytic_fields_3d import _fresnel_components
from src.common.modes_3d import incident_power_3d

from .cartesian_fft_background import (FFTBackgroundInverse, FourierDtn, LayeredBackgroundVolume,
                                       layered_bank_budget)
from .cartesian_nedelec import (CURL_TERMS, gauss, relative_defect, tensor_apply,
                                values)


def tables(space, widths, bounds, order):
    nodes, weights = gauss(order)
    points = [(lower + (upper - lower) * nodes)/h for (lower, upper), h in zip(bounds, widths)]
    scaled_weights = [(hi-lo)*weights for lo, hi in bounds]
    weight = np.einsum("i,j,k->ijk", *scaled_weights)
    components = [tuple(values(space.degree, c == a, x) for a, x in enumerate(points))
                  for c in range(3)]
    return points, weight, components


def quadrature_apply(space, source):
    """Independent evaluate-and-integrate volume residual on the same FE space."""
    out = np.zeros(space.size, dtype=np.complex128)
    for group in space.groups:
        bounds = tuple((0., h) for h in group.widths)
        points, weight, shape = tables(space, group.widths, bounds, space.degree + 2)
        # The production action integrates products in 1D first. This checks
        # the electric field and curl in the full 3D quadrature grid instead.
        local = group.phases * source[group.indices]
        coefficients = [local[:, sl].reshape(-1, *dims)
                        for sl, dims in zip(space.component_slices, space.local_shapes)]
        result = [-space.k0**2*group.base_epsilon*tensor_apply(
            tuple(t.T for t in basis), weight*tensor_apply(basis, c))
            for basis, c in zip(shape, coefficients)]
        for terms in CURL_TERMS:
            curl = 0
            gradients = []
            for comp, axis, sign in terms:
                derivative = list(shape[comp])
                derivative[axis] = values(space.degree, comp == axis, points[axis], True)/group.widths[axis]
                gradients.append(derivative)
                curl = curl + sign*tensor_apply(derivative, coefficients[comp])
            for (comp, _, sign), derivative in zip(terms, gradients):
                result[comp] += sign*tensor_apply(tuple(t.T for t in derivative), weight*curl)
        for bounds, delta in group.material_corrections:
            _, weights_cut, shape_cut = tables(space, group.widths, bounds, space.degree+2)
            for c in range(3):
                result[c] -= space.k0**2*delta * tensor_apply(
                    tuple(t.T for t in shape_cut[c]),
                    weights_cut*tensor_apply(shape_cut[c], coefficients[c]))
        cell_residual = np.concatenate([r.reshape(len(local), -1) for r in result], axis=1)
        np.add.at(out, group.indices, group.phases.conj()*cell_residual)
    return out


def physical_surface_action(space, cfg, modes, source, *, minimum_order=0):
    """Audit DtN in physical cells without the FFT block lookup or its coefficients."""
    out = np.zeros(space.size, dtype=np.complex128)
    p = space.degree
    area = np.prod([a[-1] - a[0] for a in space.axes[:2]])
    face_size = 2*p*(p+1)
    traces = {}
    for side, nz, zk in (("bottom", 0, 0), ("top", space.shape[2]-1, p)):
        cell_rows, cell_phases = [], []
        for ix, iy in np.ndindex(space.shape[:2]):
            cell = np.ravel_multi_index((ix, iy, nz), space.shape)
            rows = np.concatenate([space.indices[cell, sl].reshape(*shape)[:, :, zk].ravel()
                                   for sl, shape in zip(space.component_slices[:2],
                                                        space.local_shapes[:2])])
            phase = np.concatenate([space.phases[cell, sl].reshape(*shape)[:, :, zk].ravel()
                                    for sl, shape in zip(space.component_slices[:2],
                                                         space.local_shapes[:2])])
            cell_rows.append(rows)
            cell_phases.append(phase)
        indices, phase = np.array(cell_rows), np.array(cell_phases)
        traces[side] = indices, phase, phase * source[indices]
    for mode in modes:
        indices, phase, local = traces[mode.side]
        factors = []
        frequencies = (mode.alpha, mode.gamma)
        half_phase = max(abs(k)*max(np.diff(axis))/2 for k, axis in zip(frequencies, space.axes[:2]))
        gx, weights = gauss(max(minimum_order, 22, 2*p+10+int(np.ceil(half_phase))))
        for axis, frequency in enumerate(frequencies):
            low = space.axes[axis][:-1]
            width = np.diff(space.axes[axis])
            exp_weight = width[:, None] * weights * np.exp(
                1j * frequency * (low[:, None] + width[:, None]*gx))
            factors.append([(exp_weight @ values(p, c == axis, gx)) for c in (0, 1)])
        wave_loads = [np.einsum("ia,jb->ijab", factors[0][c], factors[1][c]).reshape(
                          space.nsectors, face_size//2) for c in (0, 1)]
        ell = np.concatenate([mode.e_vector[c]*wave_loads[c] for c in (0, 1)], axis=1)
        amp = np.vdot(ell, local) / (area*mode.electric_tangential_norm_sq)
        normal = np.array((0., 0., float(mode.vertical_sign)))
        traction = np.cross(1j*np.cross(mode.k_vector, mode.e_vector), normal)
        projected = np.concatenate([-traction[c]*wave_loads[c]/cfg.mu_r for c in (0, 1)], axis=1)
        np.add.at(out, indices, phase.conj()*projected*amp)
    return out


def waves_for_domain(cfg, domain):
    ki, kr, kt, ei, er, et = _fresnel_components(cfg)
    if domain == "block":
        return (ki, ei), (kr, er)
    return ((kt, et),)


def contrast_rhs(space, cfg):
    rhs = np.zeros(space.size, dtype=np.complex128)
    nodes, weights = gauss(15)
    scales = space.k0**2 * (space.material_by_name["block"].epsilon - space.eps_air)
    for cell_index, lower, widths, bounds in space.material_boxes("block"):
        parts = []
        for comp in range(3):
            load = 0
            for k, polarization in waves_for_domain(cfg, "block"):
                factors = []
                for axis, (lo, hi) in enumerate(bounds):
                    x = lo + (hi-lo)*nodes
                    test = values(space.degree, comp == axis, x/widths[axis])
                    factors.append(test.T @ ((hi-lo)*weights*np.exp(1j*k[axis]*(lower[axis]+x))))
                load = load + polarization[comp]*np.einsum("i,j,k->ijk", *factors)
            parts.append((scales*load).ravel())
        np.add.at(rhs, space.indices[cell_index],
                  space.phases[cell_index].conj()*np.concatenate(parts))
    return rhs


def incident_boundary_rhs(space, cfg, modes, *, minimum_order=0):
    """Original total-field Sommerfeld load on the top port."""
    ki, _, _, ei, _, _ = _fresnel_components(cfg)
    normal = np.array((0., 0., 1.))
    traction = np.cross(1j*np.cross(ki, ei), normal)
    outgoing = [mode for mode in modes if mode.side == "top" and mode.m == mode.n == 0]
    if len(outgoing) != 2:
        raise ValueError("Both zero-order tangential polarizations are required")
    for mode in outgoing:
        amplitude = np.vdot(mode.e_vector[:2], ei[:2]) / mode.electric_tangential_norm_sq
        traction -= amplitude*np.cross(1j*np.cross(mode.k_vector, mode.e_vector), normal)
    traction *= np.exp(1j*ki[2]*cfg.physical_z_max)/cfg.mu_r
    rhs = np.zeros(space.size, dtype=np.complex128)
    points, weights = gauss(max(28, minimum_order))
    p = space.degree
    for ix, iy in np.ndindex(space.shape[:2]):
        cell = np.ravel_multi_index((ix, iy, space.shape[2]-1), space.shape)
        for comp, sl in enumerate(space.component_slices[:2]):
            matrices = []
            for axis, index in enumerate((ix, iy)):
                lo, hi = space.axes[axis][index:index+2]
                phase = np.exp(1j*ki[axis]*(lo+(hi-lo)*points))
                matrices.append(values(p, comp == axis, points).T @ ((hi-lo)*weights*phase))
            indices = space.indices[cell, sl].reshape(space.local_shapes[comp])[:, :, p]
            phases = space.phases[cell, sl].reshape(space.local_shapes[comp])[:, :, p]
            np.add.at(rhs, indices, phases.conj()*traction[comp]*np.outer(*matrices))
    return rhs


def absorption(space, cfg, field, region, epsilon, *, total_field=False):
    integral = 0.
    for row, lower, widths, bounds in space.material_boxes(region):
        points, weights, basis = tables(space, widths, bounds, 15)
        position = np.meshgrid(*(o+h*x for o, h, x in zip(lower, widths, points)), indexing="ij")
        background = [(np.exp(1j*sum(kj*xj for kj, xj in zip(k, position))), amp)
                      for k, amp in waves_for_domain(cfg, region)] if not total_field else []
        local = space.phases[row]*field[space.indices[row]]
        for c, (sl, shape) in enumerate(zip(space.component_slices, space.local_shapes)):
            electric = tensor_apply(basis[c], local[sl].reshape(1, *shape))[0]
            electric += sum(phase * amp[c] for phase, amp in background)
            integral += float(np.sum(weights*np.abs(electric)**2))
    return 0.5*space.k0*float(np.imag(epsilon))*integral/incident_power_3d(cfg)


def modal_observables(space, dtn, field, *, total_field=False):
    cfg = dtn.cfg
    alpha = dtn.amplitudes(space.to_sectors(field))
    ki, kr, kt, ei, er, et = _fresnel_components(cfg)
    modes = []
    incident = incident_power_3d(cfg)
    for mode, value in zip(dtn.modes, alpha):
        total = value
        if mode.m == mode.n == 0:
            if total_field and mode.side == "top":
                phase, vector = np.exp(1j*ki[2]*cfg.physical_z_max), -ei
            elif total_field:
                phase, vector = 0., ei
            elif mode.side == "top":
                phase, vector = np.exp(1j*kr[2]*cfg.physical_z_max), er
            else:
                phase, vector = np.exp(1j*kt[2]*cfg.physical_z_min), et
            total += phase*np.vdot(mode.e_vector[:2], vector[:2])/mode.electric_tangential_norm_sq
        power = abs(total)**2 * mode.power_per_unit_amplitude / incident
        modes.append({
            "side": mode.side, "m": mode.m, "n": mode.n,
            "polarization": mode.polarization, "propagating": bool(mode.propagating),
            "amplitude": [float(total.real), float(total.imag)],
            "field_amplitude": [float(value.real), float(value.imag)],
            "power_fraction": float(power),
        })
    r = sum(row["power_fraction"] for row in modes if row["side"] == "top")
    t = sum(row["power_fraction"] for row in modes if row["side"] == "bottom")
    if total_field and hasattr(space, "volume_absorption"):
        absorption_by_region = space.volume_absorption(field, incident)
    else:
        absorption_by_region = {
            region.name: absorption(space, cfg, field, region.name, region.epsilon, total_field=total_field)
            for region in space.materials
        }
    a_total = sum(absorption_by_region.values())
    return {"R_total": r, "T_total": t, "A_volume_total": a_total,
            "A_volume_grating": absorption_by_region.get("block"),
            "A_volume_substrate": absorption_by_region.get("substrate"),
            "A_volume_by_region": absorption_by_region,
            "energy_defect": r+t+a_total-1., "modes": modes}


def refine_background_once(initial, rhs, action, solve, *, residual=None):
    """Fixed same-factor residual correction, used identically for all RHS."""
    if residual is None:
        residual = rhs - action(initial)
    initial += solve(residual)
    return initial


def background_sector_ranking(space, residual, rhs):
    """Parseval-consistent absolute and relative norms of the true background defect."""
    residual_norms = np.linalg.norm(space.to_sectors(residual), axis=-1)
    rhs_norms = np.linalg.norm(space.to_sectors(rhs), axis=-1)
    total_rhs = float(np.linalg.norm(rhs_norms))
    if (not np.isfinite(residual_norms).all() or not np.isfinite(rhs_norms).all()
            or not np.isfinite(total_rhs) or total_rhs <= 0.):
        return {"status": "NONFINITE_OR_ZERO_RHS_NORM"}
    ranking = np.argsort(-residual_norms, axis=None)
    return {
        "status": "EVALUATED",
        "sector_count": int(residual_norms.size),
        "rhs_norm": total_rhs,
        "residual_norm": float(np.linalg.norm(residual_norms)),
        "top_by_absolute_residual": [
            {"q": list(q), "residual_norm": float(residual_norms[q]), "rhs_norm": float(rhs_norms[q]),
             "relative_to_total_rhs": float(residual_norms[q])/total_rhs}
            for q in (tuple(map(int, np.unravel_index(row, residual_norms.shape))) for row in ranking[:16])
        ],
        "absolute_residual_norm_by_sector": residual_norms.tolist(),
        "rhs_norm_by_sector": rhs_norms.tolist(),
    }


def solve_pilot(space, cfg, modes, *, tolerance, admit, report, total_field=False,
                minimum_surface_order=0, batch_layer_rhs=False, observe_solution=None,
                background_refinement=False, observe_background_checks=None, observe_restart_field=None,
                layer_keys=None, observe_incident_background=None,
                initial_physical_field=None, initial_residual_expected=None, max_steps=100,
                streamed_bank_root=None, streamed_bank_identity=None, observe_streamed_bank=None,
                qualify_streamed_qwise=False,resident_archive_complete_sha256=None,
                streamed_existing_archive_complete_sha256=None, gmres_stop_fraction=0.25):
    archive_required = (resident_archive_complete_sha256 is not None
                        or streamed_existing_archive_complete_sha256 is not None)
    if resident_archive_complete_sha256 is not None and streamed_existing_archive_complete_sha256 is not None:
        raise ValueError("Resident and single-slot FFT archive policies are mutually exclusive")
    if archive_required and (
        streamed_bank_root is None or layer_keys is None or qualify_streamed_qwise
        or not total_field or not background_refinement or observe_background_checks is None
    ):
        raise ValueError("Required complete archived factors retain the original layered full physical correction")
    if qualify_streamed_qwise and (streamed_bank_root is None or layer_keys is None
                                   or not total_field or not background_refinement
                                   or observe_background_checks is None):
        raise ValueError("Q-wise qualification requires the streamed layered total-field comparison")
    stages = {}
    start = monotonic()
    report("Building Fourier-DtN blocks and the incident load")
    dtn = FourierDtn(space, cfg, modes, minimum_order=minimum_surface_order)
    rhs = (incident_boundary_rhs(space, cfg, modes, minimum_order=minimum_surface_order)
           if total_field else contrast_rhs(space, cfg))
    volume_check = getattr(space, "check_action", None)
    if volume_check is None:
        def volume_check(vector):
            return quadrature_apply(space, vector)

    def independently_apply(vector):
        return volume_check(vector) + physical_surface_action(
            space, cfg, modes, vector, minimum_order=minimum_surface_order + (2 if minimum_surface_order else 0))
    stages["port_and_rhs"] = monotonic()-start
    report(f"Ports {len(modes)}, independent FE rows {space.size}, RHS norm {np.linalg.norm(rhs):.9e}")

    iteration_rhs = rhs
    start_ratio = 1.
    if initial_physical_field is not None:
        began = monotonic()
        if (initial_physical_field.shape != rhs.shape or initial_physical_field.dtype != rhs.dtype
                or not np.isfinite(initial_physical_field).all()):
            raise ValueError("Initial physical field differs from the target coefficient space")
        admit("restart_original_residual", 6*rhs.nbytes, estimate_basis={
            "includes": "donor field pages, independent original action and residual",
        })
        iteration_rhs = rhs - independently_apply(initial_physical_field)
        start_ratio = float(np.linalg.norm(iteration_rhs) / np.linalg.norm(rhs))
        if (initial_residual_expected is None or not np.isfinite([start_ratio, initial_residual_expected]).all()
                or abs(start_ratio - initial_residual_expected) > 1e-11):
            raise ArithmeticError("Initial field failed independent donor residual replay")
        stages["initial_field_true_residual"] = monotonic()-began
        report(f"Original residual on the adopted physical field {start_ratio:.9e}")

    def action(vector):
        return space.volume_apply(vector) + space.from_sectors(
            dtn.apply_in_sectors(space.to_sectors(vector)))

    p = space.degree
    q_count = space.nsectors
    bound = q_count * (
        (3*p**3 + 2*p**2)**2*2
        + (space.shape[2]+1)**2*(2*p*p)**2*2
    ) * 16
    layered_volume = None
    bank_budget = None
    if layer_keys is None:
        if streamed_bank_root is not None:
            raise ValueError("The streamed bank is only qualified for exact layered backgrounds")
        admit("fft_background_setup", bound, estimate_basis={
            "sector_count": q_count, "degree": p,
            "includes": "duplicated layer and group matrices plus interface workspace",
        })
    else:
        layered_volume = LayeredBackgroundVolume(space, layer_keys)
        bound, bank_budget = layered_bank_budget(space, layer_keys)
        # The future GMRES/snapshot owner bounds are checked again at their live gates.
        remaining_workspace = 45*16*space.size
        if streamed_bank_root is None:
            admit("layered_fft_background_setup", bound+remaining_workspace, estimate_basis={
                **bank_budget, "bank_future_bytes": bound,
                "future_krylov_and_scratch_bytes": remaining_workspace, "degree": p,
            })
    start = monotonic()
    def report_factor(q):
        count = int(np.ravel_multi_index(q, space.shape[:2])) + 1
        if not batch_layer_rhs or count == 1 or count % 16 == 0 or count == q_count:
            report(f"Background factor q={q} ready ({count}/{q_count})")

    if streamed_bank_root is None:
        report(f"Building {q_count} two-level FFT background blocks")
        inverse = FFTBackgroundInverse(space, dtn, layers_per_group=6, report=report_factor,
                                       batch_layer_rhs=batch_layer_rhs, layer_keys=layer_keys)
    else:
        from .cartesian_fft_streamed_bank import StreamedFFTBackgroundInverse

        if not batch_layer_rhs or streamed_bank_identity is None:
            raise ValueError("Streamed bank requires the frozen batched exact q representation")
        if resident_archive_complete_sha256 is not None:
            report(f"Validating and decoding {q_count} complete exact archived FFT factors into memory")
        elif streamed_existing_archive_complete_sha256 is not None:
            report(f"Validating {q_count} complete exact archived FFT factors for a single read-only slot")
        else:
            report(f"Building or reopening {q_count} exact streamed two-level FFT background blocks")
        inverse = StreamedFFTBackgroundInverse(
            space,dtn,layer_keys,streamed_bank_root,admit=admit,report=report,
            consumer_identity=streamed_bank_identity,publish_receipt=observe_streamed_bank,
            read_only=archive_required,
            resident_complete_sha256=resident_archive_complete_sha256,
            required_complete_sha256=streamed_existing_archive_complete_sha256,
        )
    stages["background_setup"] = monotonic()-start
    start = monotonic()
    report("Checking the background inverse and independent original volume and ports")
    rng = np.random.default_rng(31801)
    probe = rng.normal(size=space.size) + 1j*rng.normal(size=space.size)
    background_work = {
        "initial_solve_seconds": 0., "initial_solve_calls": 0,
        "correction_solve_seconds": 0., "correction_solve_calls": 0,
        "true_action_seconds": 0., "true_action_calls": 0,
        "qwise_sweep_seconds": 0., "qwise_sweep_calls": 0,
    }

    def background_action(vector):
        began = monotonic()
        if layered_volume is None:
            applied = space.volume_apply(vector, epsilon=space.background_epsilon)
        else:
            applied = layered_volume.apply(vector)
        applied += dtn.apply_explicit_modes(vector)
        background_work["true_action_calls"] += 1
        background_work["true_action_seconds"] += monotonic()-began
        return applied

    def background_solve(vector, *, is_correction=False):
        began = monotonic()
        solution = inverse.solve(vector)
        key = "correction_solve" if is_correction else "initial_solve"
        background_work[key + "_calls"] += 1
        background_work[key + "_seconds"] += monotonic()-began
        return solution

    def correction_solve(vector):
        return background_solve(vector, is_correction=True)

    use_qwise = False

    def qwise_solve(vector,*,return_initial=False):
        began = monotonic()
        solution = inverse.solve_qwise(vector,return_initial=return_initial)
        background_work["qwise_sweep_calls"] += 1
        background_work["qwise_sweep_seconds"] += monotonic()-began
        return solution

    def start_background_qualification(vector):
        if not qualify_streamed_qwise:
            return background_solve(vector),None,None
        baseline,trial = qwise_solve(vector,return_initial=True)
        first_sweep = dict(inverse.last_qwise_sweep)
        if first_sweep["complete_q"]!=q_count:
            raise ArithmeticError("Q-wise qualification did not apply every frozen archive block")
        return baseline,trial,first_sweep

    def inverse_for_all_rhs(vector):
        if use_qwise:
            return qwise_solve(vector)
        solution = background_solve(vector)
        if background_refinement:
            refine_background_once(solution, vector, background_action, correction_solve)
        return solution

    if background_refinement:
        admit("fixed_background_refinement_workspace", 12*16*space.size, estimate_basis={
            "includes": "probe, original/refined residual audit, rank FFT and correction workspace",
        })
    recovered,random_trial,random_first_sweep = start_background_qualification(probe)
    physical_started = monotonic()
    applied = background_action(recovered)
    physical_middle_seconds = monotonic()-physical_started
    initial_background_error = relative_defect(applied, probe)
    background_receipt = {}

    def record_background(label, error, residual, audit_rhs, audit_started):
        if observe_background_checks is not None:
            rank_started = monotonic()
            ranking = background_sector_ranking(space, residual, audit_rhs)
            background_receipt[label] = {
                "true_residual_relative": error if np.isfinite(error) else None,
                "ranking_seconds": monotonic()-rank_started,
                "sector_ranking": ranking,
                "background_work": dict(background_work),
                "seconds_since_independent_check_start": monotonic()-audit_started,
            }
            observe_background_checks(background_receipt)

    def compare_qwise(label,trial,reference,gate_rhs,legacy_error,first_sweep,
                      legacy_correction_seconds,legacy_physical_middle_seconds,*,check_target=False):
        began = monotonic()
        finite = bool(np.isfinite(trial).all())
        residual = gate_rhs-background_action(trial) if finite else None
        rhs_norm = float(np.linalg.norm(gate_rhs))
        absolute = float(np.linalg.norm(residual)) if residual is not None else None
        relative = absolute/max(rhs_norm,1e-300) if absolute is not None else None
        p_pass = relative is not None and np.isfinite(relative) and relative<=1e-10
        true_p_elapsed = monotonic()-began
        target = None
        target_seconds = None
        if check_target and p_pass:
            started_target = monotonic()
            target = relative_defect(action(trial),independently_apply(trial))
            target_seconds = monotonic()-started_target
        target_pass = not check_target or (target is not None and np.isfinite(target) and target<=1e-11)
        difference = relative_defect(trial,reference) if finite else None
        row = {
            "qwise_first_archive_sweep":first_sweep,
            "legacy_same_factor_second_sweep_seconds":legacy_correction_seconds,
            "legacy_full_physical_between_sweeps_seconds":legacy_physical_middle_seconds,
            "legacy_full_P_residual_relative":legacy_error if np.isfinite(legacy_error) else None,
            "qwise_full_P_residual_relative":relative if relative is not None and np.isfinite(relative) else None,
            "qwise_full_P_residual_absolute":absolute if absolute is not None and np.isfinite(absolute) else None,
            "original_full_rhs_norm":rhs_norm,
            "qwise_full_physical_P_parent_seconds":true_p_elapsed,
            "qwise_independent_target_action_defect":target if target is not None and np.isfinite(target) else None,
            "qwise_independent_target_action_seconds":target_seconds,
            "qwise_to_legacy_coefficient_difference":difference if difference is not None and np.isfinite(difference) else None,
            "qwise_P_gate_pass":bool(p_pass),"qwise_target_gate_pass_when_applicable":bool(target_pass),
            "qwise_qualified_on_this_rhs":bool(p_pass and target_pass),
            "background_work_snapshot":dict(background_work),
        }
        background_receipt.setdefault("qwise_comparison",{})[label] = row
        observe_background_checks(background_receipt)
        report(f"Q-wise full physical P {label} residual "
               + (f"{relative:.9e}" if relative is not None else "NONFINITE")
               + f" legacy={legacy_error:.9e} qualified={row['qwise_qualified_on_this_rhs']}")
        return row,residual

    background_error = initial_background_error
    random_qwise = None
    if background_refinement:
        initial_residual = probe-applied
        record_background("before_fixed_correction", initial_background_error, initial_residual, probe, start)
        report(f"Uncorrected FFT background true residual {initial_background_error:.9e}")
        correction_before = background_work["correction_solve_seconds"]
        refine_background_once(recovered, probe, background_action, correction_solve,
                               residual=initial_residual)
        del initial_residual
        applied = background_action(recovered)
        background_error = relative_defect(applied, probe)
        record_background("after_fixed_correction", background_error, probe-applied, probe, start)

    original_action_error = relative_defect(action(recovered), independently_apply(recovered))
    if qualify_streamed_qwise:
        random_qwise,trial_residual = compare_qwise(
            "random_probe",random_trial,recovered,probe,background_error,random_first_sweep,
            background_work["correction_solve_seconds"]-correction_before,
            physical_middle_seconds,check_target=True,
        )
        del trial_residual
    del random_trial
    stages["independent_checks"] = monotonic()-start
    if observe_background_checks is not None:
        background_receipt["independent_target_action_defect"] = (
            original_action_error if np.isfinite(original_action_error) else None)
        observe_background_checks(background_receipt)
    report(f"Background inverse true residual {background_error:.9e}")
    report(f"Target tensor vs independent quadrature action {original_action_error:.9e}")
    if (not np.isfinite([background_error, original_action_error]).all()
            or background_error > 1e-10 or original_action_error > 1e-11):
        raise ArithmeticError("Background inverse/action qualification failed")
    del probe, recovered, applied

    incident_background_error = None
    legacy_incident_error = None
    if layer_keys is not None:
        if not total_field or not background_refinement or observe_background_checks is None:
            raise ValueError("The layered route requires saved full-space incident correction evidence")
        report("Checking the entire physical incident RHS with all FFT blocks")
        started_incident = monotonic()
        admit("layered_full_incident_background_gate", 12*16*space.size, estimate_basis={
            "includes": "nontruncated physical RHS, both residuals, all-q rankings and live bank",
        })
        field,incident_trial,incident_first_sweep = start_background_qualification(rhs)
        physical_started = monotonic()
        applied = background_action(field)
        physical_middle_seconds = monotonic()-physical_started
        raw_error = relative_defect(applied, rhs)
        raw_residual = rhs-applied
        record_background("incident_before_fixed_correction", raw_error, raw_residual, rhs, started_incident)
        correction_before = background_work["correction_solve_seconds"]
        refine_background_once(field, rhs, background_action, correction_solve, residual=raw_residual)
        del raw_residual
        applied = background_action(field)
        incident_background_error = relative_defect(applied, rhs)
        corrected_residual = rhs-applied
        record_background("incident_after_fixed_correction", incident_background_error, corrected_residual,
                          rhs, started_incident)
        legacy_incident_error = incident_background_error
        legacy_pass = bool(np.isfinite(legacy_incident_error) and legacy_incident_error<=1e-10)
        if qualify_streamed_qwise:
            incident_qwise,trial_residual = compare_qwise(
                "full_incident",incident_trial,field,rhs,legacy_incident_error,incident_first_sweep,
                background_work["correction_solve_seconds"]-correction_before,physical_middle_seconds,
            )
            compared = (random_qwise,incident_qwise)
            qwise_increment = sum(row["qwise_first_archive_sweep"]["projected_P_seconds"]
                                  + row["qwise_first_archive_sweep"]["correction_solve_seconds"]
                                  for row in compared)
            legacy_increment = sum(row["legacy_full_physical_between_sweeps_seconds"]
                                   + row["legacy_same_factor_second_sweep_seconds"] for row in compared)
            numerical_qualification = all(row["qwise_qualified_on_this_rhs"] for row in compared)
            qwise_faster = qwise_increment<legacy_increment
            use_qwise = bool(legacy_pass and numerical_qualification and qwise_faster)
            background_receipt["qwise_selection"] = {
                "selected":use_qwise,"both_candidate_numerical_checks_pass":numerical_qualification,
                "legacy_full_P_gates_pass":legacy_pass,"candidate_increment_faster":qwise_faster,
                "qwise_projection_and_second_local_solve_seconds":qwise_increment,
                "legacy_middle_physical_P_and_second_archive_sweep_seconds":legacy_increment,
                "timing_scope":"sum of nonoverlapping incremental work for random and incident RHS",
                "strategy":("single_archive_sweep_same_q_fixed_correction" if use_qwise
                            else "legacy_two_sweeps_physical_fixed_correction" if legacy_pass
                            else "blocked_by_legacy_physical_background_gate"),
            }
            observe_background_checks(background_receipt)
            if use_qwise:
                field,corrected_residual = incident_trial,trial_residual
                incident_background_error = incident_qwise["qwise_full_P_residual_relative"]
            del trial_residual
        del incident_trial
        if observe_incident_background is not None:
            observe_incident_background(field, corrected_residual, float(np.linalg.norm(rhs)),
                                        incident_background_error)
        del corrected_residual
        stages["full_incident_background_gate"] = monotonic()-started_incident
        report(f"Full incident FFT background true residual {incident_background_error:.9e}")
        if not legacy_pass:
            raise ArithmeticError("Layered full incident background residual exceeded 1e-10")
        del field, applied

    gmres_seconds = {"action": 0., "background_inverse": 0.}
    calls = {"action": 0, "background_inverse": 0}

    def full_field(correction):
        if initial_physical_field is not None:
            correction += initial_physical_field
        return correction

    checkpoint_count = 0
    checkpoint_seconds = 0.
    def save_physical_iterate(step, field):
        nonlocal checkpoint_count, checkpoint_seconds
        began = monotonic()
        residual = independently_apply(field) - rhs
        norm_rhs = float(np.linalg.norm(rhs))
        ratio = float(np.linalg.norm(residual))/norm_rhs
        observe_restart_field(step, field, residual, norm_rhs,
                              background_sector_ranking(space, residual, rhs))
        checkpoint_count += 1
        checkpoint_seconds += monotonic()-began
        report(f"Saved physical iterate {step}; independent original residual {ratio:.9e}")

    def right_operator(unknown):
        began = monotonic()
        direction = inverse_for_all_rhs(unknown)
        gmres_seconds["background_inverse"] += monotonic()-began
        calls["background_inverse"] += 1
        began = monotonic()
        result = action(direction)
        gmres_seconds["action"] += monotonic()-began
        calls["action"] += 1
        if observe_restart_field is not None and calls["action"] == 1:
            from .cartesian_gmres_checkpoint import first_step_field
            save_physical_iterate(1, full_field(first_step_field(direction, result, iteration_rhs)))
        return result

    # With a donor, solve AP^{-1} y = b-Au0. All reported residuals use ||b||.
    start = monotonic()
    planned_vectors = 40 + (5 if background_refinement else 0)
    admit("right_gmres", space.size * 16 * planned_vectors, estimate_basis={
        "restart": 30, "krylov_plus_workspace_vectors": planned_vectors,
    })
    history = [start_ratio]
    previous_step = start
    previous_inverse = previous_action = 0.

    def report_iteration(estimate):
        nonlocal previous_step, previous_inverse, previous_action
        now = monotonic()
        history.append(float(estimate)*start_ratio)
        inv = gmres_seconds["background_inverse"]
        act = gmres_seconds["action"]
        report(f"FFT right-GMRES iter={len(history)-1} residual_estimate={history[-1]:.9e} "
               f"step_s={now-previous_step:.3f} cumulative_s={now-start:.3f} "
               f"inverse_s={inv-previous_inverse:.3f} target_action_s={act-previous_action:.3f}")
        previous_step, previous_inverse, previous_action = now, inv, act

    right_matrix = LinearOperator((space.size, space.size), right_operator, dtype=np.complex128)
    if not 0 < gmres_stop_fraction <= 1:
        raise ValueError("GMRES stopping fraction must be positive and at most one")
    target_estimate = tolerance * gmres_stop_fraction
    solve_tolerance = target_estimate/start_ratio if start_ratio else target_estimate
    if start_ratio <= target_estimate:
        y, info = np.zeros_like(rhs), 0
    elif observe_restart_field is None:
        y, info = gmres(right_matrix, iteration_rhs, rtol=solve_tolerance, atol=0., restart=30, maxiter=max_steps,
                        callback=report_iteration, callback_type="legacy")
    else:
        from .cartesian_gmres_checkpoint import solve_restart_cycles
        y, info = solve_restart_cycles(
            right_matrix, iteration_rhs, tolerance=solve_tolerance, restart=30, max_steps=max_steps,
            report=report_iteration,
            evaluate=lambda step, value: save_physical_iterate(step, full_field(inverse_for_all_rhs(value))),
        )
    stages["gmres"] = monotonic()-start

    start = monotonic()
    report("Reconstructing the field and evaluating the independent original residual")
    scattered = full_field(inverse_for_all_rhs(y))
    independent = independently_apply(scattered)
    residual = independent - rhs
    true_rel = relative_defect(independent, rhs)
    finite = bool(np.isfinite(scattered).all() and np.isfinite(true_rel))
    report(f"FFT right-GMRES true original residual {true_rel:.9e} status={info}")
    numerical_pass = finite and true_rel <= tolerance
    stages["original_residual"] = monotonic()-start
    start = monotonic()
    if observe_solution is not None:
        observe_solution(scattered, rhs, residual, true_rel)
        stages["solution_snapshot"] = monotonic()-start
    start = monotonic()
    report("Evaluating every outgoing mode and continuous material absorption")
    observables = modal_observables(space, dtn, scattered, total_field=total_field) if finite else None
    stages["power"] = monotonic()-start
    result = {
        "field_formulation": "total_field_dtn_port" if total_field else "layered_scattered_contrast_rhs",
        "algorithm": "matrix-free_cartesian_nedelec_right_gmres_xyfft_two_level_z_condensation",
        "epsilon_0": ([space.background_epsilon.real, space.background_epsilon.imag]
                      if layer_keys is None else None),
        "background_permittivity_model": ("uniform_total_volume_average" if layer_keys is None
                                          else "z_slab_horizontal_volume_average"),
        "layered_bank_budget": bank_budget if streamed_bank_root is None else None,
        "streamed_fft_bank": inverse.evidence() if streamed_bank_root is not None else None,
        "substrate_volume_fraction": space.material_fractions.get("substrate"),
        "grating_volume_fraction": space.material_fractions.get("block"),
        "material_volume_fractions": space.material_fractions,
        "mode_count": len(modes), "fe_rows": space.size, "xy_fft_block_count": q_count,
        "minimum_surface_quadrature_points": minimum_surface_order,
        "batched_exact_layer_rhs": batch_layer_rhs,
        "aliased_port_modes": {str(q): sum(alias[0] == q for alias in dtn.aliases)
                               for q in inverse.blocks},
        "local_factor_count": sum(block.layer_factor_count for block in inverse.blocks.values()),
        "group_factor_count": sum(block.group_factor_count for block in inverse.blocks.values()),
        "actions": calls, "gmres_child_seconds": gmres_seconds,
        "physical_checkpoint_count": checkpoint_count, "physical_checkpoint_child_seconds": checkpoint_seconds,
        "parent_stage_seconds": stages, "independent_action_defect": original_action_error,
        "background_inverse_true_residual": background_error,
        "uncorrected_background_inverse_true_residual": initial_background_error,
        "full_incident_background_inverse_true_residual": incident_background_error,
        "legacy_full_incident_background_inverse_true_residual": legacy_incident_error,
        "qwise_fixed_correction_requested":qualify_streamed_qwise,
        "qwise_fixed_correction_selected":use_qwise,
        "resident_archive_complete_sha256":resident_archive_complete_sha256,
        "streamed_existing_archive_complete_sha256":streamed_existing_archive_complete_sha256,
        "fixed_background_refinement_steps": int(background_refinement),
        "background_inverse_child_work": background_work,
        "scipy_gmres_info": int(info), "gmres_target_estimate_on_original_rhs": target_estimate,
        "initial_field_independent_residual": start_ratio if initial_physical_field is not None else None,
        "outer_residual_history": history, "outer_iterations": len(history)-1,
        "full_residual_relative": true_rel, "numerical_gate_pass": numerical_pass,
        "power": observables,
    }
    return result, scattered, rhs, residual
