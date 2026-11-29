"""Horizontal FFT blocks of a homogeneous Cartesian N1E background operator."""

from dataclasses import dataclass

import numpy as np
from scipy.linalg import lu_factor, lu_solve
from scipy.sparse import csr_matrix

from .cartesian_nedelec import dense_cell_matrix, gauss, values


@dataclass
class Elimination:
    """Block Gaussian elimination, preserving nonsymmetric couplings."""

    factor: tuple
    interior_boundary: np.ndarray
    boundary_interior: np.ndarray
    schur: np.ndarray
    stores_response: bool = False

    @classmethod
    def build(cls, interior, interior_boundary, boundary_interior, boundary, *, store_response=False):
        factor = lu_factor(interior, check_finite=False)
        response = lu_solve(factor, interior_boundary, check_finite=False)
        return cls(factor, response if store_response else interior_boundary, boundary_interior,
                   boundary - boundary_interior @ response, store_response)

    def reduce(self, internal_rhs):
        return self.boundary_interior @ lu_solve(self.factor, internal_rhs, check_finite=False)

    def recover(self, internal_rhs, boundary):
        if self.stores_response:
            return lu_solve(self.factor, internal_rhs, check_finite=False) - self.interior_boundary @ boundary
        return lu_solve(self.factor, internal_rhs - self.interior_boundary @ boundary,
                        check_finite=False)


def horizontal_embedding(space, kappa, *, face=False):
    """Cell gathering map for a single Bloch-shifted discrete FFT block."""
    p = space.degree
    column_count = 0
    columns, coefficients = [], []
    shapes = space.local_shapes[:2] if face else space.local_shapes
    for shape in shapes:
        a, b, k = np.indices(shape if not face else (*shape[:2], 1))
        column = (a % p*p + b % p) * len(k[0, 0]) + k
        columns.append((column_count + column).ravel())
        coefficients.append(np.exp(1j*(kappa[0]*(a // p) + kappa[1]*(b // p))).ravel())
        column_count += p*p*len(k[0, 0])
    columns = np.concatenate(columns)
    return csr_matrix((np.concatenate(coefficients), (np.arange(len(columns)), columns)),
                      shape=(len(columns), column_count))


def block_phases(space, q):
    return tuple(space.kxy[a] * np.diff(space.axes[a])[0] + 2*np.pi*q[a]/space.shape[a]
                 for a in (0, 1))


class FourierDtn:
    """Independent physical aliases grouped by the discrete FFT indices."""

    def __init__(self, discrete, cfg, modes, *, minimum_order=0):
        self.space = discrete
        self.cfg = cfg
        self.modes = list(modes)
        p = discrete.degree
        self.side_names = ("bottom", "top")
        self.blocks = np.zeros((*discrete.shape[:2], 2, 2*p*p, 2*p*p),
                               dtype=np.complex128)
        h = tuple(np.diff(ax)[0] for ax in discrete.axes[:2])
        self.area = (discrete.axes[0][-1] - discrete.axes[0][0]) * (
            discrete.axes[1][-1] - discrete.axes[1][0])
        self.aliases = []
        scale = np.sqrt(discrete.nsectors)
        projections = {}
        for mode in self.modes:
            key = (mode.m, mode.n)
            if key not in projections:
                q = mode.m % discrete.shape[0], mode.n % discrete.shape[1]
                embedding = horizontal_embedding(discrete, block_phases(discrete, q), face=True)
                axes = (mode.alpha, mode.gamma)
                half_phase = max(abs(k*width)/2 for k, width in zip(axes, h))
                points, weights = gauss(max(minimum_order, 15, p+6+int(np.ceil(half_phase))))
                face_loads = []
                for component in (0, 1):
                    load = [values(p, component == j, points).T @ (
                        h[j]*weights*np.exp(1j*axes[j]*(discrete.axes[j][0] + h[j]*points)))
                            for j in (0, 1)]
                    face_loads.append(np.outer(*load).ravel())
                projections[key] = (q, tuple(embedding.conj().T @ np.concatenate([
                    face_loads[0] if c == 0 else np.zeros_like(face_loads[0]),
                    face_loads[1] if c == 1 else np.zeros_like(face_loads[1]),
                ]) for c in (0, 1)))
            q, (vx, vy) = projections[key]
            side = self.side_names.index(mode.side)
            normal = np.array((0., 0., float(mode.vertical_sign)))
            traction = np.cross(1j * np.cross(mode.k_vector, mode.e_vector), normal)
            c = -scale * (traction[0]*vx + traction[1]*vy) / cfg.mu_r
            ell = mode.e_vector[0]*vx + mode.e_vector[1]*vy
            d = -scale * ell.conj() / (self.area * mode.electric_tangential_norm_sq)
            self.blocks[q + (side,)] -= np.outer(c, d)
            self.aliases.append((q, side, c, d))

    def apply_in_sectors(self, sectors):
        out = np.zeros_like(sectors)
        for side, rows in enumerate(self.space.face_indices):
            out[..., rows] = (self.blocks[..., side, :, :] @ sectors[..., rows, None])[..., 0]
        return out

    def amplitudes(self, sectors):
        return np.asarray([-d @ sectors[q][self.space.face_indices[side]]
                           for q, side, _, d in self.aliases])

    def apply_explicit_modes(self, source):
        sectors = self.space.to_sectors(source)
        amplitudes = self.amplitudes(sectors)
        out = np.zeros_like(sectors)
        for (q, side, c, _), amplitude in zip(self.aliases, amplitudes):
            out[q][self.space.face_indices[side]] += c*amplitude
        return self.space.from_sectors(out)


def layer_rows(space):
    p = space.degree
    row_parts = []
    bottom, top = [], []
    start = 0
    for rows, axial in zip(space.sector_sizes, space.vertical_sizes):
        c = len(row_parts)
        index = start + np.arange(p*p)[:, None] * axial + np.arange(p + (c != 2))
        row_parts.append(index.ravel())
        if c != 2:
            first = sum(len(part) for part in row_parts[:-1]) + np.arange(p*p)*(p+1)
            bottom.extend(first.tolist())
            top.extend((first+p).tolist())
        start += rows
    first_layer = np.concatenate(row_parts)
    sides = np.array(bottom+top)
    interior = np.setdiff1d(np.arange(len(first_layer)), sides)
    layer_maps = np.arange(space.shape[2])[:, None]*p + first_layer
    z_faces = p*np.arange(space.shape[2] + 1)[:, None] + first_layer[bottom]
    return layer_maps[:, interior], z_faces, sides, interior


def build_group(schurs):
    face_size = schurs[0].shape[0] // 2
    group = np.zeros(((len(schurs)+1)*face_size,)*2, dtype=np.complex128)
    for index, schur in enumerate(schurs):
        rows = slice(index*face_size, (index+2)*face_size)
        group[rows, rows] += schur
    if len(schurs) == 1:
        return None, group
    ends = np.r_[0:face_size, len(schurs)*face_size:(len(schurs)+1)*face_size]
    internal = np.arange(face_size, len(schurs)*face_size)
    elim = Elimination.build(group[np.ix_(internal, internal)], group[np.ix_(internal, ends)],
                             group[np.ix_(ends, internal)], group[np.ix_(ends, ends)])
    return elim, elim.schur


class VerticalBlock:
    """Two exact z eliminations and a block-tridiagonal interface solve."""

    def __init__(self, space, dtn, q, layers_per_group, backgrounds, *, batch_layer_rhs=False):
        embedding = horizontal_embedding(space, block_phases(space, q))
        self.layer_maps, self.faces, sides, interior = layer_rows(space)
        widths = np.diff(space.axes[2])
        layer_cache = {}
        self.layers = []
        same_width = {}
        for z, dz in enumerate(widths):
            if dz not in layer_cache:
                local = embedding.conj().T @ backgrounds[dz] @ embedding
                layer_cache[dz] = Elimination.build(
                    local[np.ix_(interior, interior)], local[np.ix_(interior, sides)],
                    local[np.ix_(sides, interior)], local[np.ix_(sides, sides)],
                    store_response=batch_layer_rhs)
            same_width.setdefault(dz, []).append(z)
            self.layers.append(layer_cache[dz])
        self.layer_factor_count = len(layer_cache)
        self.layer_batches = (tuple((np.asarray(indices), layer_cache[dz]) for dz, indices in same_width.items())
                              if batch_layer_rhs else ())
        self.group_ranges = [(lo, min(lo+layers_per_group, len(widths)))
                             for lo in range(0, len(widths), layers_per_group)]
        group_cache = {}
        self.groups = []
        schurs = []
        for lo, hi in self.group_ranges:
            key = tuple(widths[lo:hi])
            if key not in group_cache:
                group_cache[key] = build_group([layer.schur for layer in self.layers[lo:hi]])
            group, schur = group_cache[key]
            self.groups.append(group)
            schurs.append(schur)
        self.group_factor_count = sum(group is not None for group, _ in group_cache.values())
        face_size = len(self.faces[0])
        diagonals = np.zeros((len(schurs)+1, face_size, face_size), dtype=np.complex128)
        high, low = [], []
        for idx, schur in enumerate(schurs):
            diagonals[idx] += schur[:face_size, :face_size]
            diagonals[idx+1] += schur[face_size:, face_size:]
            high.append(schur[:face_size, face_size:])
            low.append(schur[face_size:, :face_size])
        diagonals[0] += dtn.blocks[q + (0,)]
        diagonals[-1] += dtn.blocks[q + (1,)]
        self.interface_factors = [lu_factor(diagonals[0], check_finite=False)]
        self.coupling = []
        for idx, (lower, upper) in enumerate(zip(low, high)):
            reduced_upper = lu_solve(self.interface_factors[-1], upper, check_finite=False)
            self.coupling.append((lower, reduced_upper))
            self.interface_factors.append(
                lu_factor(diagonals[idx+1] - lower @ reduced_upper, check_finite=False))
        self.size = sum(space.sector_sizes)

    def solve(self, rhs):
        """Keep arbitrary RHS contributions at both elimination levels."""
        faces = rhs[self.faces].copy()
        local_rhs = rhs[self.layer_maps]
        if self.layer_batches:
            solved = np.empty_like(local_rhs)
            reductions = np.empty((len(local_rhs), 2, faces.shape[1]), dtype=np.complex128)
            for indices, layer in self.layer_batches:
                z = lu_solve(layer.factor, local_rhs[indices].T, check_finite=False).T
                solved[indices] = z
                reductions[indices] = (z @ layer.boundary_interior.T).reshape(len(indices), 2, -1)
            for z, reduction in enumerate(reductions):
                faces[z:z+2] -= reduction
        else:
            for z, (layer, b) in enumerate(zip(self.layers, local_rhs)):
                faces[z:z+2] -= layer.reduce(b).reshape(2, -1)

        groups_rhs = [faces[0], *(faces[hi] for _, hi in self.group_ranges)]
        groups_rhs = np.stack(groups_rhs)
        for idx, ((lo, hi), group) in enumerate(zip(self.group_ranges, self.groups)):
            if group is not None:
                groups_rhs[idx:idx+2] -= group.reduce(faces[lo+1:hi].ravel()).reshape(2, -1)

        merged = [lu_solve(self.interface_factors[0], groups_rhs[0], check_finite=False)]
        for idx, (lower, _) in enumerate(self.coupling):
            merged.append(lu_solve(self.interface_factors[idx+1],
                                   groups_rhs[idx+1] - lower @ merged[-1], check_finite=False))
        for idx in range(len(self.coupling)-1, -1, -1):
            merged[idx] -= self.coupling[idx][1] @ merged[idx+1]

        for idx, ((lo, hi), group) in enumerate(zip(self.group_ranges, self.groups)):
            faces[lo], faces[hi] = merged[idx], merged[idx+1]
            if group is not None:
                inner = group.recover(faces[lo+1:hi].ravel(), faces[[lo, hi]].ravel())
                faces[lo+1:hi] = inner.reshape(hi-lo-1, -1)

        result = np.empty(self.size, dtype=np.complex128)
        result[self.faces] = faces
        if self.layer_batches:
            for indices, layer in self.layer_batches:
                boundary = np.concatenate((faces[indices], faces[indices+1]), axis=1)
                result[self.layer_maps[indices]] = solved[indices] - boundary @ layer.interior_boundary.T
        else:
            for z, (layer, b) in enumerate(zip(self.layers, local_rhs)):
                result[self.layer_maps[z]] = layer.recover(b, faces[z:z+2].ravel())
        return result


class FFTBackgroundInverse:
    def __init__(self, space, dtn, *, layers_per_group, report=None, batch_layer_rhs=False):
        self.space = space
        h = tuple(np.diff(ax)[0] for ax in space.axes[:2])
        backgrounds = {dz: dense_cell_matrix(space, (*h, dz), space.background_epsilon)
                       for dz in set(np.diff(space.axes[2]))}
        self.blocks = {}
        for q in np.ndindex(space.shape[:2]):
            self.blocks[q] = VerticalBlock(space, dtn, q, layers_per_group, backgrounds,
                                           batch_layer_rhs=batch_layer_rhs)
            if report is not None:
                report(q)

    def solve(self, rhs):
        sectors = self.space.to_sectors(rhs)
        for q, block in self.blocks.items():
            sectors[q] = block.solve(sectors[q])
        return self.space.from_sectors(sectors)
