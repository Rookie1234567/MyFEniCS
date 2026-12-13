"""Direct quadrature of all wave-wave and wave-FE interactions."""

from types import SimpleNamespace
import numpy as np, scipy.sparse as sp, basix as bx
from maxwell import topology, space, geometry, gens, ct, tab
from periodic import pairs
from ports import spectrum, project
from waves import travelling, skin, extra
from functools import lru_cache


@lru_cache(None)
def quad(p, degree):
    q, w = bx.make_quadrature(ct, degree, bx.QuadratureType.xiao_gimbutas)
    E, C = tab(p, q)
    ed = np.array([i for i, (kind, _, order, *_) in enumerate(gens(p)) if kind == 1 and order == 1])
    return np.c_[1 - q.sum(1), q], w, E, C, ed


def assemble(
    X,
    T,
    M,
    P,
    phys,
    degree=10,
    variant="all",
    duplicate=False,
    stream=False,
    local=None,
    patch=None,
):
    assert len(T) < 2500 and not np.any(getattr(phys, "carrier", 0))
    t = pairs(X, topology(X, T), phys)
    n, maps, U = space(t, P)
    x, B, D, W = geometry(X, T)
    h = SimpleNamespace(t=t, U=U, maps=maps, B=B, D=D, W=W, K=phys.k**2 * phys.material[M])
    z = [X[:, 2].max(), X[:, 2].min()]
    tr = travelling(phys, z, duplicate) if variant in ("all", "waves") else None
    sk = skin(X, T, h, phys) if variant in ("all", "skin") else None
    ng = len(tr.K) if tr else 0
    ns = len(sk.keys) + len(sk.vkeys) if sk else 0
    assert U.shape[1] + ng + ns <= 17000 and ng + ns <= 440
    h.tr = tr
    h.sk = sk
    h.ng = ng
    h.ns = ns
    h.n = U.shape[1]

    h.nw = 0
    if patch is not None:
        assert local is None and stream and not (ng or ns)
        h.patch = patch
        h.nw = 3 * patch.n
        assert h.n + h.nw <= 17000
    if local is not None:
        import localwave

        active, h.kcell = local
        h.center = X[T].mean(1)
        h.waveid = np.where(active, np.cumsum(active) - 1, -1)
        h.nw = 3 * int(active.sum())
        assert h.n + ng + ns + h.nw <= 17000 and stream

    def expand(I):
        return np.where(I < 0, -1, U.indices[I]), U.data[I]

    rows = []
    cols = []
    a = []
    mass = []
    shape = (h.n + ng + ns + h.nw,) * 2
    if stream:
        h.A = sp.csr_matrix(shape, dtype=complex)
        h.loss = h.A.copy()
        h.diag = np.zeros(shape[0])
    for p, (ix, I) in maps.items():
        L, w, E, C, ed = quad(p, degree)
        for start in range(0, len(ix), 32):
            s = ix[start : start + 32]
            idx = I[start : start + 32]
            f = h.B[s].transpose(0, 2, 1)[:, None] @ E
            r = h.D[s, None] @ C
            xyz = L @ X[T[s]]
            v, c, J = extra(h, s, L, xyz, f[:, :, :, ed], r[:, :, :, ed], tr, sk)
            if h.nw:
                lv, lc, lid = (patch.evaluate if patch is not None else localwave.shape)(
                    h, s, L, xyz
                )
                v, c, J = np.concatenate((v, lv), 3), np.concatenate((c, lc), 3), np.c_[J, lid]
            ii, phase = expand(idx)
            phase = phase[:, None, None, :]
            ef = np.concatenate([f * phase, v], axis=3)
            cr = np.concatenate([r * phase, c], axis=3)
            ids = np.c_[ii, np.where(J >= 0, h.n + J, -1)]

            def gram(V):
                y = V.reshape(len(s), -1, V.shape[-1])
                return (y.conj().transpose(0, 2, 1) @ (y * np.repeat(w, 3)[None, :, None])) * W[
                    s, None, None
                ]

            m = gram(ef)
            k = gram(cr)
            h0, i, j = np.where((ids[:, :, None] >= 0) & (ids[:, None, :] >= 0))
            if stream:
                I0, J0 = ids[h0, i], ids[h0, j]
                K0 = h.K[s[h0]]
                A0 = k[h0, i, j] - K0 * m[h0, i, j]
                d = I0 == J0
                np.add.at(
                    h.diag, I0[d], (k[h0[d], i[d], j[d]] + abs(K0[d]) * m[h0[d], i[d], j[d]]).real
                )
                h.A += sp.coo_matrix((A0, (I0, J0)), shape=shape).tocsr()
                keep = K0.imag != 0
                if keep.any():
                    h.loss += sp.coo_matrix(
                        (K0.imag[keep] * m[h0[keep], i[keep], j[keep]], (I0[keep], J0[keep])),
                        shape=shape,
                    ).tocsr()
                continue
            rows.append(ids[h0, i])
            cols.append(ids[h0, j])
            a.append(k[h0, i, j] - h.K[s[h0]] * m[h0, i, j])
            mass.append(m[h0, i, j] * (abs(h.K[s[h0]]) + h.K[s[h0]].real - 1j * h.K[s[h0]].imag))
    shape = (h.n + ng + ns + h.nw,) * 2
    if not stream:
        ij = (np.concatenate(rows), np.concatenate(cols))
        make = lambda vals: sp.coo_matrix((np.concatenate(vals), ij), shape=shape).tocsr()
        h.A = make(a)
        # For K=a+ib, M_w=(|K|+a-ib)M. Re gives positive metric shift; -Im gives absorption.
        # Use Hermitian parts, as individual shape functions are complex.
        Q = make(mass)
        h.H = (h.A + h.A.getH() + Q + Q.getH()) * 0.5
        h.loss = (Q.getH() - Q) / 2j
        del rows, cols, a, mass, ij, Q
    S = np.prod(phys.L)
    F = []
    inc = []
    Y = []
    for side, (ids, (mn, kt, beta, y)) in enumerate(zip(t.ports, spectrum(phys))):
        F.append(project(X, T, h, ids, kt, 20) / S)
        Y.extend(y)
        q = np.zeros((len(mn), 2), complex)
        if side == 0:
            q[(mn == 0).all(1)] = phys.inc
        inc.extend(q.ravel())
    h.mn = mn
    h.S = S
    h.inc = np.array(inc)
    h.Y = sp.block_diag(Y, format="csr")
    h.F = sp.hstack(
        [
            sp.vstack(F),
            sp.csr_matrix(tr.B) if tr else sp.csr_matrix((len(inc), 0)),
            sp.csr_matrix((len(inc), ns + h.nw)),
        ],
        format="csr",
    )
    return h
