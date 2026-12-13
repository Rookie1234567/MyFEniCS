"""Total field at two planar DtN ports. exp(-i omega t), mu_r=1."""

import numpy as np
import scipy.sparse as sp
import itertools as it
import basix as bx
from copy import copy
from maxwell import assembly, estimate, faces, ct, raw, linear, volume, evaltab, norm2


def spectrum(phys):
    a, b, c, d = phys.bounds
    mn = np.array(list(it.product(range(a, b + 1), range(c, d + 1))))
    kt = phys.kt + 2 * np.pi * mn / phys.L
    for eps in phys.outer:
        beta = np.sqrt(eps * phys.k**2 - (kt**2).sum(1) + 0j)
        assert min(abs(beta)) > 1e-9 and min(beta.imag) >= -1e-11
        Y = beta[:, None, None] * np.eye(2) + kt[:, :, None] * kt[:, None, :] / beta[:, None, None]
        yield mn, kt, beta, Y


def project(X, T, h, ids, kt, degree):
    q, w = bx.make_quadrature(bx.CellType.triangle, degree)
    t = h.t
    local = t.l[ids]
    xyz = X[t.ff[ids]]
    W = np.linalg.norm(np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0]), axis=1)
    pt = np.c_[1 - q.sum(1), q] @ xyz[:, :, :2]
    B = np.zeros((2 * len(kt), h.U.shape[0]), complex)
    for p, (rows, I) in h.maps.items():
        idx = np.full(len(T), -1)
        idx[rows] = np.arange(len(rows))
        for i, F in enumerate(faces):
            sel = np.where((local % 4 == i) & (idx[local // 4] >= 0))[0]
            if not len(sel):
                continue
            E = raw(p, np.c_[1 - q.sum(1), q] @ bx.geometry(ct)[F])
            for start in range(0, len(sel), 40):
                v = sel[start : start + 40]
                s = local[v] // 4
                wave = np.exp(-1j * pt[v] @ kt.T) * W[v, None, None] * w[None, :, None]
                a = np.einsum("vqm,qja,vji->miva", wave, E, h.B[s, :, :2], optimize=True)
                jj = I[idx[s]].ravel()
                ok = jj >= 0
                np.add.at(B.T, jj[ok], a.reshape(2 * len(kt), -1).T[ok])
    return sp.csr_matrix((h.U.T @ B.T).T)


def scatter(X, T, M, P, phys, degree=16, dual=False, target=(0, 0), retain=False):
    A, _, h = assembly(X, T, M, P, phys)
    U = h.U
    A = U.conjugate().T @ A @ U
    S = np.prod(phys.L)
    F = []
    inc = []
    Y = []
    info = []
    for side, (ids, (mn, kt, beta, y)) in enumerate(zip(h.t.ports, spectrum(phys))):
        z = X[h.t.ff[ids[0], 0], 2]
        B = project(X, T, h, ids, kt - h.c[:2], degree) * (
            np.exp(1j * h.c[2] * (z - X[:, 2].max())) / S
        )
        F.append(B)
        Y.extend(y)
        incoming = np.zeros((len(mn), 2), complex)
        if not side:
            incoming[(mn == 0).all(1)] = phys.inc
        inc.extend(incoming.ravel())
        info.append((ids, kt, y, incoming, 1 - 2 * side))
    B = sp.vstack(F, format="csr")
    D = sp.block_diag(Y, format="csr")
    V = -1j * S * B.conjugate().T @ D
    G = sp.bmat([[A, V], [-B, sp.eye(B.shape[0])]], format="csr")
    rhs = np.r_[2 * (V @ inc), np.zeros(B.shape[0], complex)]
    # Goal is a linear complex projection of the reflected tangential field.
    (j,) = np.flatnonzero((mn == target).all(axis=1))
    pol = phys.inc / np.vdot(phys.inc, phys.inc).real
    goal = np.zeros_like(rhs)
    goal[A.shape[0] + 2 * j : A.shape[0] + 2 * j + 2] = pol
    y, h.res, z = linear(G, rhs, goal if dual else None)
    h.goal = np.vdot(goal, y) - np.vdot(pol, info[0][3][j])
    if retain:
        h.system = G, rhs, goal, y, z
    if dual:
        h.dual_res = float(np.linalg.norm(G.conj().T @ z - goal) / np.linalg.norm(goal))
        h.identity = float(abs(np.vdot(goal, y) - np.vdot(z, rhs)))
        assert h.identity < 1e-8
    h.ndof = A.shape[0]
    h.nnz = G.nnz
    h.coeff = np.zeros((len(P), 45), complex)
    u = U @ y[: h.ndof]
    for p, (rows, I) in h.maps.items():
        h.coeff[rows, : I.shape[1]] = np.where(I >= 0, u[I], 0)
    h.portdata = []
    h.eff = []
    h.absorb = 0.0
    pin = np.vdot(inc, D @ inc).real
    for B, (ids, kt, Y, f, sign) in zip(F, info):
        out = (B @ y[: h.ndof]).reshape(-1, 2) - f
        power = np.einsum("mi,mij,mj->m", out.conj(), Y, out).real / pin
        h.eff.append(power)
        h.portdata.append((ids, kt, Y, out, f, sign))
    h.mn = mn
    for p, (rows, I) in h.maps.items():
        _, w, E, C, *_ = volume(p)
        v = norm2(evaltab(h, rows, E, C)[0]) @ w
        h.absorb += np.dot(h.W[rows] * h.K[rows].imag, v) / (S * pin)
    h.balance = float(sum(np.sum(z) for z in h.eff) + h.absorb - 1)
    assert abs(h.balance) < 1e-7
    estimate(X, T, M, P, h, phys)
    if dual:
        adj = copy(h)
        adj.K = h.K.conj()
        adj.coeff = np.zeros_like(h.coeff)
        u = U @ z[: h.ndof]
        for p, (rows, I) in h.maps.items():
            adj.coeff[rows, : I.shape[1]] = np.where(I >= 0, u[I], 0)
        adj.adj_flux = {}
        for side, (proj, (_, _, yport, _, sign)) in enumerate(zip(F, info)):
            bz = (proj @ z[: h.ndof]).reshape(-1, 2)
            # G_red^H=A^H+i S B^H Y^H B. Boundary forcing is B^H pol.
            flux = 1j * np.einsum("mji,mj->mi", yport.conj(), bz)
            if not side:
                flux[j] -= pol / S
            adj.adj_flux[sign] = flux
        estimate(X, T, M, P, adj, phys)
        h.dual_ind = adj.ind
        h.dual_eta = adj.eta
        h.goal_weight = np.sqrt(h.ind * adj.ind)
    return h
