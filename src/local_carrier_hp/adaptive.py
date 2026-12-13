import numpy as np
from maxwell import curl_gram, topology, space, volume, gens, edges
from periodic import pairs


def tail(h, P):
    """Cell-local energy outside the embedded lower order space. Basis invariant."""
    ratio = np.ones(len(P))
    for p, (rows, I) in h.maps.items():
        if p == 1:
            continue
        low = np.array([i for i, (_, _, k, *_) in enumerate(gens(p)) if k < p])
        M, C = volume(p)[-2:]
        for j in range(0, len(rows), 100):
            s = rows[j : j + 100]
            u = h.coeff[s, : I.shape[1]]
            H = curl_gram(p, h.B[s], h.D[s], h.c)
            L = (h.B[s] @ h.B[s].transpose(0, 2, 1)).reshape(-1, 9) @ M
            G = (H + abs(h.K[s, None]) * L).reshape(len(s), I.shape[1], -1)
            norm = lambda a: np.einsum("bi,bij,bj->b", a.conj(), G, a).real
            R = u.copy()
            R[:, low] -= np.linalg.solve(G[:, low][:, :, low], G[:, low] @ u[:, :, None])[:, :, 0]
            ratio[s] = np.sqrt(np.maximum(0, norm(R)) / np.maximum(norm(u), 1e-40))
    return ratio


def quality(a):
    e = a[:, edges[:, 1]] - a[:, edges[:, 0]]
    return (
        12 * (np.abs(np.linalg.det(a[:, 1:] - a[:, 0, None])) / 2) ** (2 / 3) / (e * e).sum((1, 2))
    )


def count(state, phys):
    x, t, m, p, d = state
    return space(pairs(x, topology(x, t), phys), p)[2].shape[1]
