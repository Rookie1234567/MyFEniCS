"""Physical enrichment jets in Cartesian coordinates, with zero base carrier."""

import numpy as np
from maxwell import G, edges, estimate
from ports import spectrum
from copy import copy


def jets(h, s, q):
    L = np.c_[1 - q.sum(1), q]
    shape = (len(s), len(q), 3)
    V, R, cc = (np.zeros(shape, complex) for _ in range(3))
    div = np.zeros(shape[:2], complex)
    tr = h.tr
    if tr:
        x = L @ h.vertices[s]
        a = np.exp(1j * ((x - [0, 0, tr.z]) @ tr.K.T)) * h.enrich[: h.ng]
        V += a @ tr.E
        R += a @ tr.C
        cc += a @ ((tr.K**2).sum(1)[:, None] * tr.E)
    sk = h.sk
    if sk:
        c = h.enrich[h.ng :]
        pick = lambda lab, phase: np.where(lab >= 0, c[lab] * phase, 0)
        w = pick(sk.labels[s], sk.phase[s])
        v = pick(sk.vlabels[s], sk.vphase[s])
        g = G @ h.B[s]
        a, b = edges.T
        u = np.einsum("se,qe,sei->sqi", w, L[:, a], g[:, b]) - np.einsum(
            "se,qe,sei->sqi", w, L[:, b], g[:, a]
        )
        r = 2 * np.einsum("se,sei->si", w, np.cross(g[:, a], g[:, b]))[:, None, :]
        l = (v @ L.T)[:, :, None] / sk.k
        p = np.einsum("si,sij->sj", v, g)[:, None, :] / sk.k
        z = np.exp(1j * sk.k * (sk.depth[s] @ L.T))[:, :, None]
        normal = sk.grad[s, None, :]
        grad = 1j * sk.k * z * normal
        lap = -sk.k**2 * z * (normal**2).sum(-1, keepdims=True)
        V += (z - 1) * (u + p) + l * grad
        R += (z - 1) * r + np.cross(grad, u)
        cc += (
            1.5 * np.cross(grad, r)
            - lap * u
            - sk.k**2 * z * normal * (normal * u).sum(-1, keepdims=True)
        )
        div += ((u + 2 * p) * grad).sum(-1) + (l * lap)[:, :, 0]
    if getattr(h, "nw", 0):
        from localwave import jets as localjets

        v, r, t, d = localjets(h, s, L)
        return V + v, R + r, cc + t, div + d
    return V, R, cc, div


def indicators(state, h, f, primal, dual, amp):
    X, T, M, P, d = state
    h.vertices = X[T]
    h.x = X[T[:, 0]]
    h.c = np.zeros(3)
    h.ndof = h.n
    pol = f.inc / np.vdot(f.inc, f.inc).real
    h.portdata = []
    port = {}
    for side, (idx, (mn, k, b, Y)) in enumerate(zip(h.t.ports, spectrum(f))):
        sign = 1 - 2 * side
        h.portdata.append((idx, k, Y, amp[side], h.inc.reshape(2, -1, 2)[side], sign))
        bz = (h.F @ dual).reshape(2, -1, 2)[side]
        flux = 1j * np.einsum("mji,mj->mi", Y.conj(), bz)
        if side == 0:
            flux[(mn == 0).all(1)] -= pol / h.S
        port[sign] = flux
    adj = copy(h)
    adj.K = h.K.conj()
    adj.adj_flux = port
    for H, y in [(h, primal), (adj, dual)]:
        un = h.U @ y[: h.n]
        H.enrich = y[h.n :]
        H.coeff = np.zeros((len(T), 45), complex)
        for p, (rows, I) in h.maps.items():
            H.coeff[rows, : I.shape[1]] = np.where(I >= 0, un[I], 0)
        H.jets = jets
        if hasattr(h, "rays"):
            H.cor = np.empty((len(P), len(h.rays)))
        estimate(X, T, M, P, H, f)
    if hasattr(h, "rays"):
        h.dual_cor = adj.cor
        h.dual_ind = adj.ind
    h.goal_weight = np.sqrt(h.ind * adj.ind)
    h.adjoint_trace = adj.trace
    return h
