"""Matrix-free Cartesian N1E hex action with exact rectangular cut integrals.

Coefficients use Legendre polynomials in each component's own direction
and endpoint-inclusive Lagrange polynomials in the transverse directions.
This is the covariantly mapped first-kind tensor Nedelec space in a different
basis. A tangential basis is shared at each face. Axial basis coefficients
are physical values, so the affine derivatives include the physical widths.
"""

from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from numpy.polynomial.legendre import Legendre, leggauss


@lru_cache(maxsize=16)
def gauss(order):
    points, weights = leggauss(order)
    return (1.0 + points) / 2.0, weights / 2.0


@lru_cache(maxsize=6)
def transverse_polynomials(degree):
    nodes = np.r_[-1., Legendre.basis(degree).deriv().roots(), 1.]
    return np.linalg.inv(np.polynomial.legendre.legvander(nodes, degree))


def values(degree, component_axis, points, derivative=False):
    coordinate = 2 * points - 1
    if component_axis:
        order = degree
    else:
        order = degree + 1
    if derivative:
        table = np.column_stack([2 * Legendre.basis(j).deriv()(coordinate) for j in range(order)])
    else:
        table = np.polynomial.legendre.legvander(coordinate, order - 1)
    if component_axis:
        return table * np.sqrt(2 * np.arange(order) + 1)
    return table @ transverse_polynomials(degree)


def tensor_apply(matrices, source):
    """Three 1D products acting on the trailing tensor axes of a batch."""
    result = source
    for axis, matrix in enumerate(matrices, start=1):
        trailing = np.moveaxis(result, axis, -1)
        result = np.moveaxis(trailing @ matrix.T, -1, axis)
    return result


def relative_defect(actual, expected):
    return float(np.linalg.norm(actual - expected) / max(np.linalg.norm(expected), 1e-300))


CURL_TERMS = (((2, 1, 1), (1, 2, -1)),
              ((0, 2, 1), (2, 0, -1)),
              ((1, 0, 1), (0, 1, -1)))


@dataclass(frozen=True)
class CellGroup:
    cells: tuple
    widths: tuple
    base_epsilon: complex
    contrast_epsilon: complex
    intersection: tuple | None
    indices: np.ndarray
    phases: np.ndarray


class CartesianNedelec:
    """Structured periodic-xy coefficient map, cut material, and volume action."""

    def __init__(self, axes, degree, kxy, *, substrate_z, eps_air, eps_substrate,
                 block, eps_block, k0):
        self.axes = tuple(np.array(axis, dtype=float) for axis in axes)
        if len(self.axes) != 3 or any(
            axis.ndim != 1 or len(axis) < 2 or np.any(~np.isfinite(axis))
            or np.any(np.diff(axis) <= 0) for axis in self.axes
        ):
            raise ValueError("Expected three strictly increasing Cartesian axes")
        if not all(np.all(np.diff(axis) == np.diff(axis)[0]) for axis in self.axes[:2]):
            raise ValueError("The horizontal axes must be exactly uniform for FFT blocks")
        if np.count_nonzero(self.axes[2] == substrate_z) != 1:
            raise ValueError("The substrate interface must be a mesh plane")
        self.shape = tuple(len(axis) - 1 for axis in self.axes)
        self.degree = degree
        self.kxy = tuple(kxy)
        self.k0 = k0
        self.block = tuple(tuple(v) for v in block)
        self.substrate_z = substrate_z
        self.eps_substrate = eps_substrate
        self.eps_air = eps_air
        self.eps_block = eps_block
        p = degree
        self.local_shapes = [tuple(p + (axis != c) for axis in range(3)) for c in range(3)]
        self.component_slices = []
        at = 0
        zsize = self.shape[2] * p
        self.vertical_sizes = (zsize + 1, zsize + 1, zsize)
        self.sector_sizes = tuple(p * p * n for n in self.vertical_sizes)
        for shape in self.local_shapes:
            next_at = at + int(np.prod(shape))
            self.component_slices.append(slice(at, next_at))
            at = next_at
        self.local_size = at
        self.nsectors = self.shape[0] * self.shape[1]
        self.size = self.nsectors * sum(self.sector_sizes)
        periods = [axis[-1] - axis[0] for axis in self.axes[:2]]
        self.phase = np.exp(1j * (
            np.arange(self.shape[0])[:, None] * np.diff(self.axes[0])[0] * kxy[0]
            + np.arange(self.shape[1])[None, :] * np.diff(self.axes[1])[0] * kxy[1]
        ))[:, :, None]
        self.wrap = np.exp(1j * np.asarray(kxy) * periods)
        indices, phases = [], []
        group_cells = {}
        for cell in np.ndindex(self.shape):
            widths, rectangle, base, contrast = self.cell_material(cell)
            idx, phase = self._mapping(cell)
            indices.append(idx)
            phases.append(phase)
            group_cells.setdefault((widths, rectangle, base, contrast), []).append(len(indices) - 1)
        self.indices = np.stack(indices)
        self.phases = np.stack(phases)
        self.groups = []
        for (widths, rectangle, base, contrast), group in group_cells.items():
            cells = tuple(np.unravel_index(j, self.shape) for j in group)
            record = CellGroup(cells, widths, base, contrast, rectangle,
                               self.indices[group], self.phases[group])
            self.groups.append(record)
        self.face_indices = tuple(self._face_indices(k) for k in (0, zsize))
        size = np.prod([axis[-1] - axis[0] for axis in self.axes])
        bounds = [max(0, min(hi, a[-1]) - max(lo, a[0]))
                  for a, (lo, hi) in zip(self.axes, self.block)]
        substrate_fraction = (substrate_z - self.axes[2][0]) / (
            self.axes[2][-1] - self.axes[2][0])
        block_fraction = np.prod(bounds) / size
        self.material_fractions = (float(substrate_fraction), float(block_fraction))
        self.background_epsilon = (
            eps_air + substrate_fraction * (eps_substrate - eps_air)
            + block_fraction * (eps_block - eps_air)
        )

    def cell_material(self, cell):
        lo = [axis[i] for axis, i in zip(self.axes, cell)]
        hi = [axis[i+1] for axis, i in zip(self.axes, cell)]
        widths = tuple(b - a for a, b in zip(lo, hi))
        if hi[2] <= self.substrate_z:
            return widths, None, self.eps_substrate, 0j
        cut = tuple((max(a, l) - a, min(b, u) - a)
                    for a, b, (l, u) in zip(lo, hi, self.block))
        if any(b <= a for a, b in cut):
            return widths, None, self.eps_air, 0j
        if all(a == 0.0 and b == h for (a, b), h in zip(cut, widths)):
            return widths, None, self.eps_block, 0j
        return widths, cut, self.eps_air, self.eps_block - self.eps_air

    def _mapping(self, cell):
        p = self.degree
        ix, iy, iz = cell
        nx, ny, _ = self.shape
        offsets = np.cumsum((0, *self.sector_sizes[:-1]))
        rows, phases = [], []
        for c, shape in enumerate(self.local_shapes):
            a, b, k = np.indices(shape)
            xcell, ycell = (ix + a // p) % nx, (iy + b // p) % ny
            owned = offsets[c] + ((a % p)*p + (b % p))*self.vertical_sizes[c] + iz*p + k
            rows.append(((xcell * ny + ycell) * sum(self.sector_sizes) + owned).ravel())
            phase = np.broadcast_to(np.where(ix + a // p == nx, self.wrap[0], 1.0)
                                  * np.where(iy + b // p == ny, self.wrap[1], 1.0), shape)
            phases.append(phase.ravel())
        return np.concatenate(rows), np.concatenate(phases)

    def _face_indices(self, zrow):
        p = self.degree
        return np.concatenate([c * self.sector_sizes[0]
                               + self.vertical_sizes[c]*np.arange(p*p) + zrow
                               for c in (0, 1)])

    def pack(self, vector):
        return vector.reshape(*self.shape[:2], sum(self.sector_sizes))

    def to_sectors(self, vector):
        return np.fft.fft2(self.pack(vector) * self.phase.conj(), axes=(0, 1), norm="ortho")

    def from_sectors(self, sectors):
        return (self.phase * np.fft.ifft2(sectors, axes=(0, 1), norm="ortho")).ravel()

    def volume_apply(self, source, epsilon=None):
        out = np.zeros(self.size, dtype=np.complex128)
        for group in self.groups:
            value = group.phases * source[group.indices]
            base = group.base_epsilon if epsilon is None else epsilon
            local = volume_action(self.degree, group.widths, self.k0, base, value,
                                  self.local_shapes, self.component_slices)
            if epsilon is None and group.intersection is not None:
                apply_mass(self.degree, group.widths, group.intersection, value, local,
                           self.local_shapes, self.component_slices,
                           -self.k0**2 * group.contrast_epsilon)
            np.add.at(out, group.indices, group.phases.conj() * local)
        return out

    def material_boxes(self, material):
        """Yield physical cell offsets and reference bounds of integration boxes."""
        for cell in np.ndindex(self.shape):
            lower = np.array([axis[i] for axis, i in zip(self.axes, cell)])
            upper = np.array([axis[i+1] for axis, i in zip(self.axes, cell)])
            if material == "substrate":
                bounds = tuple((0., h) for h in upper - lower)
                if upper[2] > self.substrate_z:
                    continue
            elif material == "block":
                bounds = tuple((max(a, l) - a, min(b, u) - a)
                               for a, b, (l, u) in zip(lower, upper, self.block))
                if any(b <= a for a, b in bounds):
                    continue
            else:
                raise ValueError("Unknown material integration region")
            yield np.ravel_multi_index(cell, self.shape), lower, upper - lower, bounds


@lru_cache(maxsize=1024)
def gram(degree, widths, axis, test_component, trial_component, test_deriv,
         trial_deriv, bounds=None):
    x, weights = gauss(degree + 1)
    h = widths[axis]
    if bounds is None:
        lo, hi = 0., h
    else:
        lo, hi = bounds[axis]
    x = (lo + (hi - lo)*x) / h
    test = values(degree, test_component == axis, x, test_deriv)
    trial = values(degree, trial_component == axis, x, trial_deriv)
    scale = (hi - lo) / h**(test_deriv + trial_deriv)
    return test.T @ ((scale * weights)[:, None] * trial)


def volume_terms(degree, widths, k0, epsilon):
    for derivatives in CURL_TERMS:
        for i, test_deriv, sign_i in derivatives:
            for j, trial_deriv, sign_j in derivatives:
                mats = tuple(gram(degree, widths, a, i, j, a == test_deriv, a == trial_deriv)
                             for a in range(3))
                yield i, j, sign_i * sign_j, mats
    for c in range(3):
        mats = tuple(gram(degree, widths, a, c, c, False, False) for a in range(3))
        yield c, c, -k0**2 * epsilon, mats


def volume_action(degree, widths, k0, epsilon, source, shapes, slices):
    out = np.zeros_like(source)
    for i, j, factor, mats in volume_terms(degree, widths, k0, epsilon):
        result = tensor_apply(mats, source[:, slices[j]].reshape(-1, *shapes[j]))
        out[:, slices[i]] += factor * result.reshape(len(source), -1)
    return out


def apply_mass(degree, widths, bounds, source, out, shapes, slices, coefficient):
    for c in range(3):
        mats = tuple(gram(degree, widths, a, c, c, False, False, bounds) for a in range(3))
        result = tensor_apply(mats, source[:, slices[c]].reshape(-1, *shapes[c]))
        out[:, slices[c]] += coefficient * result.reshape(len(source), -1)


def dense_cell_matrix(discrete, widths, epsilon, intersection=None, contrast=0j):
    """Local matrix used for FFT background blocks, never by target matvecs."""
    matrix = np.zeros((discrete.local_size, discrete.local_size), dtype=np.complex128)
    for i, j, factor, (a, b, c) in volume_terms(discrete.degree, widths, discrete.k0, epsilon):
        matrix[discrete.component_slices[i], discrete.component_slices[j]] += (
            factor * np.kron(np.kron(a, b), c)
        )
    if intersection is not None:
        for component, rows in enumerate(discrete.component_slices):
            a, b, c = (gram(discrete.degree, widths, axis, component, component,
                            False, False, intersection) for axis in range(3))
            matrix[rows, rows] -= discrete.k0**2 * contrast * np.kron(np.kron(a, b), c)
    return matrix
