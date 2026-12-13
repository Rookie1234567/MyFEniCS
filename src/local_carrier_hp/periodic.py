"""Translation equivalence on edges/faces, including corners. Sorted physical
vertices preserve entity orientation on all translated copies."""

import numpy as np
import scipy.sparse as sp


def orient(X, T):
    order = np.lexsort(np.round(X, 10).T[::-1])
    assert len(np.unique(np.round(X, 10), axis=0)) == len(X)
    return X[order], np.sort(np.argsort(order)[T], axis=1)


def pairs(X, t, phys):
    # Retain the entire translated tuple. Edges wrapping a period are distinct.
    def classes(entity, mask):
        ids = np.flatnonzero(mask)
        a = X[entity[ids]]
        shift = np.zeros((len(a), 3))
        for j, L in enumerate(phys.L):
            assert abs(X[:, j].min()) < 1e-9 and abs(X[:, j].max() - L) < 1e-9
            shift[np.max(abs(a[:, :, j] - L), axis=1) < 1e-9, j] = L
        key = np.round((a - shift[:, None]).reshape(len(ids), -1), 9)
        _, inv = np.unique(key, axis=0, return_inverse=True)
        labels = np.arange(len(entity))
        root = np.full(len(ids), len(entity))
        np.minimum.at(root, inv.ravel(), ids)
        labels[ids] = root[inv.ravel()]
        phase = np.ones(len(entity), complex)
        phase[ids] = np.exp(
            1j * (shift[:, :2] @ (phys.kt - getattr(phys, "carrier", np.zeros(3))[:2]))
        )
        return labels, phase

    t.ec, t.pe = classes(t.ee, t.be)
    t.fc, t.pf = classes(t.ff, t.cnt == 1)
    z = X[t.ff, 2]
    t.ports = [
        np.flatnonzero(np.max(abs(z - v), axis=1) < 1e-9) for v in (X[:, 2].max(), X[:, 2].min())
    ]
    t.side = t.cnt == 1
    for ids in t.ports:
        assert len(ids) and np.all(t.side[ids])
        t.side[ids] = False
    s = np.flatnonzero(t.side)
    u, i, c = np.unique(t.fc[s], return_inverse=True, return_counts=True)
    assert np.all(c == 2), "nonmatching periodic boundary"
    a, b = s[np.argsort(i.ravel())].reshape(-1, 2).T
    t.master = a
    t.slave = b
    assert np.max(abs((X[t.ff[a]] - X[t.ff[b]]) - (X[t.ff[a, :1]] - X[t.ff[b, :1]]))) < 1e-8
    return t


def intersect(t, ep, fp):
    for arr, root in [(ep, t.ec), (fp, t.fc)]:
        np.minimum.at(arr, root, arr.copy())
        arr[:] = arr[root]


def prolongation(t, dofs, n):
    master = np.arange(n)
    phase = np.ones(n, complex)
    for _, e, f, b in dofs:
        for D, r, p in [(e, t.ec, t.pe), (f, t.fc, t.pf)]:
            i, j = np.where(D >= 0)
            master[D[i, j]] = D[r[i], j]
            phase[D[i, j]] = p[i]
    assert master.min() >= 0
    _, col = np.unique(master, return_inverse=True)
    return sp.csr_matrix((phase, (np.arange(n), col)), shape=(n, col.max() + 1))
