"""Independently assembled Cartesian Nedelec reference with cell elimination."""

from time import monotonic

import numpy as np
from scipy.sparse import bmat, coo_matrix, csc_matrix, eye

from .cartesian_fft_background import Elimination
from .cartesian_fft_pilot import (
    modal_observables, physical_surface_action, quadrature_apply, tables,
)
from .cartesian_nedelec import CURL_TERMS, gauss, relative_defect, tensor_apply, values
from .pstddm_bounded_aux_factor import ExactBoundedAuxiliaryFactor


def sampled_basis(tables):
    return np.einsum("ia,jb,kc->ijkabc", *tables).reshape(
        np.prod([axis.shape[0] for axis in tables]), np.prod([axis.shape[1] for axis in tables]))


def independent_local_matrix(space, group):
    """Conventional full 3D quadrature assembly independent of separable Gram apply."""
    full_box = tuple((0., h) for h in group.widths)
    points, weight, basis = tables(space, group.widths, full_box, space.degree+2)
    matrix = np.zeros((space.local_size, space.local_size), dtype=np.complex128)
    for terms in CURL_TERMS:
        curl = np.zeros((weight.size, space.local_size), dtype=float)
        for c, axis, sign in terms:
            derivative = list(basis[c])
            derivative[axis] = values(space.degree, c == axis, points[axis], True)/group.widths[axis]
            derivative_basis = sampled_basis(derivative)
            if np.any(derivative_basis.imag != 0):
                raise ValueError("Cartesian basis derivatives must be real")
            curl[:, space.component_slices[c]] = sign*derivative_basis.real
        matrix += curl.T @ (weight.ravel()[:, None] * curl)

    def mass(scale, weight, bases):
        for comp, sl in enumerate(space.component_slices):
            field = sampled_basis(bases[comp])
            matrix[sl, sl] -= scale * (field.T @ (weight.ravel()[:, None] * field))

    mass(space.k0**2*group.base_epsilon, weight, basis)
    if group.intersection is not None:
        _, cut_weight, cut_basis = tables(space, group.widths, group.intersection, space.degree+2)
        mass(space.k0**2*group.contrast_epsilon, cut_weight, cut_basis)
    return matrix


def partition_element(space):
    mask = []
    for comp, shape in enumerate(space.local_shapes):
        coordinates = np.indices(shape)
        component_interior = np.ones(shape, dtype=bool)
        for axis in range(3):
            if axis != comp:
                component_interior &= (0 < coordinates[axis]) & (coordinates[axis] < space.degree)
        mask.append(component_interior.ravel())
    internal = np.concatenate(mask)
    return np.flatnonzero(internal), np.flatnonzero(~internal)


def direct_port_matrices(space, cfg, modes, reduced_lookup, trace_count):
    """Build physical-space C and D separately, including every alias."""
    from src.solvers.pstddm_dtn_coupling import normalized_columns

    p = space.degree
    points, weights = gauss(28)
    coords = tuple(ax[:-1] for ax in space.axes[:2])
    widths = tuple(np.diff(ax) for ax in space.axes[:2])
    rows = {}
    for side, iz, zface in (("top", space.shape[2]-1, p), ("bottom", 0, 0)):
        side_rows, side_phases = [], []
        for c, sl in enumerate(space.component_slices[:2]):
            cells = np.arange(np.prod(space.shape)).reshape(space.shape)[:, :, iz].ravel()
            inds = space.indices[cells, sl].reshape(-1, *space.local_shapes[c])
            phases = space.phases[cells, sl].reshape(-1, *space.local_shapes[c])
            side_rows.append(reduced_lookup[inds[:, :, :, zface].ravel()])
            side_phases.append(phases[:, :, :, zface].ravel())
        rows[side] = (side_rows, side_phases)

    c_rows, c_vals, d_rows, d_vals = [], [], [], []
    c_ptr, d_ptr = [0], [0]
    previous = None
    components = None
    for mode in modes:
        key = (mode.side, mode.m, mode.n)
        if key != previous:
            mode_rows, mode_phases = rows[mode.side]
            factors = []
            for axis, k in enumerate((mode.alpha, mode.gamma)):
                h = widths[axis][:, None]
                x = coords[axis][:, None] + h*points
                weighted = weights*h*np.exp(1j*k*x)
                factors.append([weighted @ values(p, comp == axis, points)
                                for comp in (0, 1)])
            components = []
            for i in (0, 1):
                v = np.einsum("ia,jb->ijab", factors[0][i], factors[1][i]).ravel()
                v *= mode_phases[i].conj()
                load = np.zeros(trace_count, dtype=np.complex128)
                np.add.at(load, mode_rows[i], v)
                components.append(load)
            previous = key
        c, d = normalized_columns(*components, mode, cfg)
        c /= cfg.mu_r
        ic, id_ = np.flatnonzero(c), np.flatnonzero(d)
        c_rows.append(ic)
        c_vals.append(c[ic])
        c_ptr.append(c_ptr[-1] + len(ic))
        d_rows.append(id_)
        d_vals.append(d[id_])
        d_ptr.append(d_ptr[-1] + len(id_))
    shape = (trace_count, len(modes))
    c = csc_matrix((np.concatenate(c_vals), np.concatenate(c_rows), c_ptr), shape=shape)
    d = csc_matrix((np.concatenate(d_vals), np.concatenate(d_rows), d_ptr), shape=shape).T
    return c, d


def canonical_direct_csr(matrix):
    """Keep every finite nonzero contribution, including subnormals."""
    matrix.sum_duplicates()
    matrix.sort_indices()
    if not np.isfinite(matrix.data).all():
        raise ValueError("Independent direct CSR contains nonfinite entries")
    slots = matrix.nnz
    matrix.eliminate_zeros()
    return slots - matrix.nnz


def assemble_reference(space, cfg, modes, rhs, *, admit, report):
    cell_internal, cell_trace = partition_element(space)
    all_trace = np.unique(space.indices[:, cell_trace])
    reduced = np.full(space.size, -1, dtype=np.int32)
    reduced[all_trace] = np.arange(len(all_trace))
    slots = len(space.indices)*len(cell_trace)**2
    estimate = slots*72 + (1 << 29)
    admit("fft_direct_assembly", estimate, estimate_basis={
        "rows": len(all_trace)+len(modes), "cell_contributions": slots,
        "includes": "COO and CSR assembly copies, local factors, and port entries",
    })
    diag = np.empty(slots, dtype=np.complex128)
    rows = np.empty(slots, dtype=np.int32)
    cols = np.empty_like(rows)
    positions = 0
    br = rhs[all_trace].copy()
    recovery = []
    for group in space.groups:
        dense = independent_local_matrix(space, group)
        elimination = Elimination.build(
            dense[np.ix_(cell_internal, cell_internal)], dense[np.ix_(cell_internal, cell_trace)],
            dense[np.ix_(cell_trace, cell_internal)], dense[np.ix_(cell_trace, cell_trace)],
        )
        for indices, phases in zip(group.indices, group.phases):
            inner_global, trace_global = indices[cell_internal], indices[cell_trace]
            inner_phase, trace_phase = phases[cell_internal], phases[cell_trace]
            if np.any(reduced[inner_global] >= 0):
                raise RuntimeError("Element interiors unexpectedly appear in trace inventory")
            trace_map = reduced[trace_global]
            inner_rhs = inner_phase[:, None]*rhs[inner_global]
            np.add.at(br, trace_map, -trace_phase.conj()[:, None]*elimination.reduce(inner_rhs))
            cell_values = trace_phase.conj()[:, None] * elimination.schur * trace_phase
            part = slice(positions, positions+cell_values.size)
            rows[part] = np.repeat(trace_map, trace_map.size)
            cols[part] = np.tile(trace_map, trace_map.size)
            diag[part] = cell_values.ravel()
            positions = part.stop
            recovery.append((elimination, inner_global, trace_global,
                             inner_phase, trace_phase, inner_rhs))
        report(f"Independent direct assembled {len(recovery)}/{len(space.indices)} cells")
    s = coo_matrix((diag, (rows, cols)), shape=(len(all_trace),)*2).tocsr()
    del diag, rows, cols
    c, d = direct_port_matrices(space, cfg, modes, reduced, len(all_trace))
    matrix = bmat([[s, c], [d, eye(len(modes), dtype=np.complex128)]], format="csr")
    zeros = canonical_direct_csr(matrix)
    report(f"Independent direct removed {zeros} exact stored zeros")
    br = np.vstack((br, np.zeros((len(modes), rhs.shape[1]), dtype=np.complex128)))

    def recover(result, rhs_index):
        scattered = np.zeros_like(rhs[:, rhs_index])
        scattered[all_trace] = result[:len(all_trace)]
        for elim, inner, trace, iphase, tphase, bi in recovery:
            scattered[inner] = iphase.conj()*elim.recover(bi[:, rhs_index], tphase*scattered[trace])
        return scattered

    return matrix, br, recover


def solve_direct(space, cfg, modes, rhs_pairs, *, tolerance, admit, output, task_cap, host_floor,
                 report, save_solution):
    stages = {}
    start = monotonic()
    rhs = np.column_stack([vector for _, vector in rhs_pairs])
    matrix, reduced_rhs, recover = assemble_reference(space, cfg, modes, rhs,
                                                       admit=admit, report=report)
    stages["independent_direct_assembly"] = monotonic()-start
    report(f"Independent direct augmented rows={matrix.shape[0]} stored_nnz={matrix.nnz}")
    start = monotonic()
    owner = ExactBoundedAuxiliaryFactor(
        matrix, observe=lambda name: admit(name, 0, estimate_basis="direct factor ownership"),
        admit=admit, directory=output/"independent_direct_mumps",
        available_floor_bytes=host_floor, mumps_task_limit_bytes=task_cap,
        probe_relative_limit=tolerance, probe_rhs=(
            np.random.default_rng(1497).normal(size=matrix.shape[0]).astype(np.complex128)
        ),
    )
    stages["mumps_factor_and_probe"] = monotonic()-start
    solutions = []
    reduced_residuals = []
    try:
        for i, (name, _) in enumerate(rhs_pairs):
            start = monotonic()
            solved, reduced_residual = owner.solve_checked(reduced_rhs[:, i])
            stages[f"mumps_{name}_solve"] = monotonic()-start
            solutions.append(solved)
            reduced_residuals.append(reduced_residual)
    finally:
        start = monotonic()
        owner.close()
        stages["mumps_destroy"] = monotonic()-start

    from .cartesian_fft_background import FourierDtn
    dtn = FourierDtn(space, cfg, modes)
    checks = {}
    for i, (name, b) in enumerate(rhs_pairs):
        start = monotonic()
        field = recover(solutions[i], i)
        residual = quadrature_apply(space, field) + physical_surface_action(space, cfg, modes, field) - b
        full_residual = float(np.linalg.norm(residual)/np.linalg.norm(b))
        stages[f"{name}_full_residual"] = monotonic()-start
        report(f"Independent direct {name} true original residual {full_residual:.9e}")
        start = monotonic()
        power = modal_observables(space, dtn, field, total_field=(name == "total"))
        port_defect = relative_defect(dtn.amplitudes(space.to_sectors(field)),
                                      solutions[i][-len(modes):])
        stages[f"{name}_power"] = monotonic()-start
        checks[name] = {
            "full_residual_relative": full_residual,
            "condensed_residual_relative": reduced_residuals[i],
            "independent_port_coefficient_defect": port_defect,
            "numerical_gate_pass": bool(np.isfinite(full_residual) and full_residual <= tolerance
                                        and np.isfinite(port_defect) and port_defect <= tolerance),
            "power": power,
        }
        save_solution(name, checks[name], field, b, residual)
    return {
        "algorithm": "independent_volume_quadrature_exact_cell_static_condensation_mumps",
        "parent_stage_seconds": stages, "mode_count": len(modes), "fe_rows": space.size,
        "augmented_condensed_rows": matrix.shape[0], "matrix_stored_nnz": matrix.nnz,
        "solutions": checks,
    }


def field_errors(space, actual, expected):
    """Relative physical L2 norms without interpolating to a visualization grid."""
    norms = np.zeros((2, 2))
    for group in space.groups:
        bounds = tuple((0., h) for h in group.widths)
        points, weight, basis = tables(space, group.widths, bounds, space.degree+2)
        widths = group.widths
        for i, vector in enumerate((actual - expected, expected)):
            local = group.phases*vector[group.indices]
            coefficients = [local[:, sl].reshape(-1, *dims)
                            for sl, dims in zip(space.component_slices, space.local_shapes)]
            for comp in range(3):
                e = tensor_apply(basis[comp], coefficients[comp])
                norms[i, 0] += np.sum(weight*abs(e)**2)
            for terms in CURL_TERMS:
                curl = 0
                for comp, axis, sign in terms:
                    grads = list(basis[comp])
                    grads[axis] = values(space.degree, comp == axis, points[axis], True)/widths[axis]
                    curl += sign*tensor_apply(grads, coefficients[comp])
                norms[i, 1] += np.sum(weight*abs(curl)**2)
    return {"electric_L2_relative": float(np.sqrt(norms[0, 0]/norms[1, 0])),
            "curl_L2_relative": float(np.sqrt(norms[0, 1]/norms[1, 1]))}
