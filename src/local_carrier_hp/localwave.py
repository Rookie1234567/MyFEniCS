"""One independent cell phase, three vector amplitudes, zero trace on every facet."""

import numpy as np
from maxwell import G
from ports import spectrum


def directions(f):
    # Ray directions from both half spaces, both signs of normal propagation,
    # plus a tetrahedron-independent spherical stencil.
    rays = []
    for _, k, b, _ in spectrum(f):
        for t, v in zip(k, b):
            if v.real > 1.0e-10 and abs(v.imag) < 1.0e-10:
                for sign in (1, -1):
                    rays.append(np.r_[t, sign * v.real])
    for a in np.ndindex(3, 3, 3):
        v = np.asarray(a) - 1
        if v.any():
            rays.append(v)
    D = np.array(rays)
    D /= np.linalg.norm(D, axis=1)[:, None]
    return D[np.sort(np.unique(np.round(D, 10), axis=0, return_index=True)[1])]


def bubble(L, g, x, k, second=False):
    # φ=256 prod(lambda_i) exp(i k·(x-xc)). No division by zero on facets.
    ph = 256 * np.exp(1j * np.sum(x * k[:, None], axis=2))
    b = np.prod(L, axis=1)
    d = np.stack([np.prod(np.delete(L, i, axis=1), axis=1) for i in range(4)], axis=1) @ g
    ik = 1j * k[:, None]
    val = b * ph
    grad = ph[:, :, None] * (d + b[None, :, None] * ik)
    if not second:
        return val, grad
    H = np.zeros((len(L), 4, 4))
    for i in range(4):
        for j in range(i):
            H[:, i, j] = H[:, j, i] = np.prod(np.delete(L, [i, j], axis=1), axis=1)
    hess = g.transpose(0, 2, 1)[:, None] @ H @ g[:, None]
    t = d[:, :, :, None] * ik[:, :, None, :]
    hess = ph[:, :, None, None] * (
        hess
        + t
        + t.swapaxes(-1, -2)
        + b[None, :, None, None] * ik[:, :, :, None] * ik[:, :, None, :]
    )
    return val, grad, hess


def shape(h, s, L, xyz):
    idx = h.waveid[s]
    a = np.flatnonzero(idx >= 0)
    n = 3 if len(a) else 0
    V = np.zeros((len(s), len(L), 3, n), complex)
    C = np.zeros_like(V)
    ids = np.full((len(s), n), -1, int)
    if n:
        i = s[a]
        phi, d = bubble(L, G @ h.B[i], xyz[a] - h.center[i, None], h.kcell[i])
        V[a] = phi[:, :, None, None] * np.eye(3)
        C[a] = np.cross(d[:, :, None, :], np.eye(3)).swapaxes(-1, -2)
        ids[a] = h.ng + h.ns + 3 * idx[a, None] + np.arange(3)
    return V, C, ids


def jets(h, s, L):
    i = h.waveid[s]
    a = np.flatnonzero(i >= 0)
    shape = (len(s), len(L), 3)
    v, c, cc = (np.zeros(shape, complex) for _ in range(3))
    div = np.zeros(shape[:2], complex)
    if len(a):
        u = h.enrich[h.ng + h.ns :].reshape(-1, 3)[i[a], None]
        r = s[a]
        x = L @ h.vertices[r] - h.center[r, None]
        phi, d, H = bubble(L, G @ h.B[r], x, h.kcell[r], True)
        v[a] = phi[:, :, None] * u
        c[a] = np.cross(d, u)
        cc[a] = (H @ u[:, :, :, None])[..., 0] - np.trace(H, axis1=2, axis2=3)[:, :, None] * u
        div[a] = np.sum(d * u, axis=2)
    return v, c, cc, div


def probe(h, s, q, w, residual):
    # Leave out the existing interior mode before testing a replacement.
    L = np.c_[1 - q.sum(1), q]
    b = 256 * L.prod(1)
    x = L @ h.vertices[s] - h.center[s, None]
    phase = (x @ h.rays.T) * np.abs(np.sqrt(h.K[s]).real)[:, None, None]
    Q = np.exp(-1j * phase) * (w * b)[None, :, None]
    proj = Q.transpose(0, 2, 1) @ residual
    h.cor[s] = (abs(proj) ** 2).sum(2) / np.dot(w, b * b) * h.W[s, None]
