"""Small-cell Trefftz waves and loss-side edge enrichments. Unit relative permeability."""

import numpy as np
from maxwell import edges, G
from ports import spectrum
from itertools import product
from types import SimpleNamespace


def travelling(phys, ztop, duplicate=False):
    # Both transverse polarizations, with real wavevectors only. Includes incidence
    # and all propagating reflected/transmitted orders in lossless half-spaces.
    spec = list(spectrum(phys))
    zero = np.where((spec[0][0] == 0).all(1))[0].item()
    out = []
    for side, (mn, kt, beta, Y) in enumerate(spec):
        for j, b in enumerate(beta):
            if b.real < 1.0e-10 or abs(b.imag) > 1.0e-10:
                continue
            signs = ([1, -1] if j == zero else [1]) if side == 0 else [-1]
            for sign in signs:
                k = np.r_[kt[j], sign * b.real]
                s = np.r_[-k[1], k[0], 0.0]
                if np.linalg.norm(s) < 1.0e-10:
                    s = np.array([0.0, 1.0, 0.0])
                s /= np.linalg.norm(s)
                p = np.cross(k, s) / np.linalg.norm(k)
                for pol in (s, p):
                    out.append((k, pol, j))
    if duplicate:
        out.append(out[0])
    K, E, j = map(np.asarray, zip(*out))
    B = []
    for z, (mn, kt, *_) in zip(ztop, spec):
        M = np.zeros((len(mn), 2, len(K)), complex)
        M[j, :, np.arange(len(K))] = E[:, :2] * np.exp(1j * K[:, 2, None] * (z - ztop[0]))
        B.append(M.reshape(2 * len(mn), -1))
    return SimpleNamespace(K=K, E=E, C=1j * np.cross(K, E), j=j, B=np.vstack(B), z=ztop[0])


def distances(X, F, L):
    """Periodic point-to-triangle distances, including projections onto edges."""
    tri = X[F]
    A = tri[:, 0]
    U = tri[:, 1] - A
    V = tri[:, 2] - A
    dot = lambda a, b: (a * b).sum(-1)
    N = np.cross(U, V)
    N /= np.linalg.norm(N, axis=1)[:, None]
    uu, uv, vv = dot(U, U), dot(U, V), dot(V, V)
    det = uu * vv - uv**2
    best = np.full(len(X), np.inf)
    for offset in product([-1, 0, 1], repeat=2):
        Q = X - np.r_[L * offset, 0]
        for i in range(0, len(X), 128):
            x = Q[i : i + 128, None]
            r = x - A
            u, v = dot(r, U), dot(r, V)
            a = (u * vv - v * uv) / det
            b = (v * uu - u * uv) / det
            d = np.where((a >= 0) & (b >= 0) & (a + b <= 1), dot(r, N) ** 2, np.inf)
            for l, m in ((0, 1), (1, 2), (2, 0)):
                w = tri[:, m] - tri[:, l]
                r = x - tri[:, l]
                z = r - np.clip(dot(r, w) / dot(w, w), 0, 1)[:, :, None] * w
                d = np.minimum(d, dot(z, z))
            sl = slice(i, i + len(x))
            best[sl] = np.minimum(best[sl], np.sqrt(d.min(1)))
    best[np.unique(F)] = 0.0
    return best


def skin(X, T, h, phys):
    # One Whitney mode per equivalence class of interface edges.
    # A continuous nodal distance is zero on all facets of the interface.
    t = h.t
    metallic = (h.K.real < 0) & (h.K.imag > 0)
    ids = np.flatnonzero((t.cnt == 2) & (metallic[t.l // 4] != metallic[t.r // 4]))
    if not len(ids):
        return None
    if len(np.unique(h.K[metallic])) != 1:
        raise ValueError("one connected material law supported for metal")
    F = t.ff[ids]
    d = distances(X, F, phys.L)
    edge_index = {tuple(a): i for i, a in enumerate(t.ee)}
    ie = np.array([edge_index[tuple(e)] for e in F[:, [[0, 1], [0, 2], [1, 2]]].reshape(-1, 2)])
    active = (
        np.isin(t.ec[t.ie], t.ec[ie]) & metallic[:, None] & (np.max(d[T], axis=1) > 1e-11)[:, None]
    )
    # Ports carry only the polynomial trace and travelling modes.
    for v in t.ports:
        assert not set(t.ff[v].ravel()).intersection(F.ravel())
    keys = np.unique(t.ec[t.ie[active]])
    if not len(keys):
        return None
    labels = np.where(active, np.searchsorted(keys, t.ec[t.ie]), -1)
    depth = d[T]
    grad = (depth @ G)[:, None, :] @ h.B
    # A gradient of a continuous scalar enrichment can carry a normal jump.
    vh = np.zeros(len(X), bool)
    vh[F.ravel()] = True
    shift = np.where(np.abs(X[:, :2] - phys.L) < 1e-9, phys.L, 0.0)
    canonical = X.copy()
    canonical[:, :2] -= shift
    _, classes = np.unique(np.round(canonical, 9), axis=0, return_inverse=True)
    vactive = vh[T] & metallic[:, None] & (np.max(depth, axis=1) > 1e-11)[:, None]
    vkeys = np.unique(classes[T[vactive]])
    vlabels = np.where(vactive, np.searchsorted(vkeys, classes[T]) + len(keys), -1)
    return SimpleNamespace(
        vlabels=vlabels,
        vphase=np.exp(1j * shift @ phys.kt)[T],
        vkeys=vkeys,
        labels=labels,
        depth=depth,
        grad=grad[:, 0, :],
        keys=keys,
        phase=t.pe[t.ie],
        k=np.sqrt(h.K[metallic][0]),
        d=d,
        faces=len(ids),
    )


def extra(h, s, L, x, E, C, trav, skin):
    # Local shape order is global plane waves, then the active interface edges.
    nv = len(s)
    nq = len(L)
    ng = len(trav.K) if trav else 0
    which = np.empty((nv, 0), int)
    if skin:
        labels = skin.labels[s]
        ne = int((labels >= 0).sum(1).max())
        which = np.argsort(-labels, axis=1)[:, :ne]
    wv = np.empty((nv, 0), int)
    if skin:
        vc = skin.vlabels[s]
        wv = np.argsort(-vc, axis=1)[:, : int((vc >= 0).sum(1).max())]
    m = ng + which.shape[1] + wv.shape[1]
    f = np.zeros((nv, nq, 3, m), complex)
    rot = np.zeros_like(f)
    ids = np.broadcast_to(np.arange(m), (nv, m)).copy()
    if trav:
        phase = np.exp(1j * ((x - [0, 0, trav.z]) @ trav.K.T))
        f[:, :, :, :ng] = phase[:, :, None, :] * trav.E.T
        rot[:, :, :, :ng] = phase[:, :, None, :] * trav.C.T
    if which.size:
        e, j = np.where(np.take_along_axis(labels, which, axis=1) >= 0)
        edge = which[e, j]
        idx = s[e]
        ids[:, ng:] = -1
        ids[e, ng + j] = ng + labels[e, edge]
        u = E[e, :, :, edge]
        r = C[e, :, :, edge]
        a = skin.phase[idx, edge, None]
        dist = skin.depth[idx] @ L.T
        z = np.exp(1j * skin.k * dist)
        scale = (a * (z - 1))[:, :, None]
        g = (a * z * (1j * skin.k))[:, :, None] * skin.grad[idx, None, :]
        f[e, :, :, ng + j] = u * scale
        rot[e, :, :, ng + j] = r * scale + np.cross(g, u)
    if wv.size:
        e, j = np.where(np.take_along_axis(vc, wv, axis=1) >= 0)
        vertex = wv[e, j]
        idx = s[e]
        offset = ng + which.shape[1]
        ids[e, offset + j] = ng + vc[e, vertex]
        a = skin.vphase[idx, vertex, None]
        z = np.exp(1j * skin.k * (skin.depth[idx] @ L.T))
        grad = (G[vertex, None, :] @ h.B[idx])[:, 0, :]
        f[e, :, :, offset + j] = (a * (z - 1) / skin.k)[:, :, None] * grad[:, None, :] + (
            a * 1j * z * L.T[vertex]
        )[:, :, None] * skin.grad[idx, None, :]
    return f, rot, ids
