"""Additional exploratory score. No geometry or material IDs."""

import numpy as np
from maxwell import volume, edges


def detail(state, h):
    X, T, M, P, depth = state
    edge = X[T[:, edges[:, 1]]] - X[T[:, edges[:, 0]]]
    value = np.zeros((len(T), 6))
    # Derivatives are of the envelope, i.e. phase already represented for free
    # is excluded. Energy includes derivatives of the envelope curl.
    for p, (rows, I) in h.maps.items():
        _, w, _, _, dE, dC, *_ = volume(p)
        for j in range(0, len(rows), 80):
            s = rows[j : j + 80]
            u = h.coeff[s, : I.shape[1]]

            def grad(tab, L):
                a = np.einsum("kqia,sa->sqki", tab, u, optimize=True)
                return (h.B[s].transpose(0, 2, 1)[:, None] @ a) @ L[:, None]

            g = grad(dE, h.B[s])
            r = grad(dC, h.D[s].transpose(0, 2, 1)) + 1j * np.cross(h.c, g)

            def tensor(a):
                return np.einsum("sqli,sqji,q->slj", a.conj(), a, w, optimize=True).real

            G = abs(h.K[s, None, None]) * tensor(g) + tensor(r)
            value[s] = np.einsum("sli,sij,slj->sl", edge[s], G, edge[s])
    vmax = value.max(axis=1, keepdims=True)
    return np.clip(value / np.maximum(vmax, 1e-24), 0, 1)
