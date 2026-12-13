"""Hierarchical first-family Nedelec basis, complex volume terms and Maxwell residuals."""

from periodic import pairs, intersect, prolongation
import basix as bx, itertools as it, numpy as np, scipy.sparse as sp
from petsc4py import PETSc
from functools import lru_cache
from types import SimpleNamespace

if not __debug__ or PETSc.ScalarType != np.complex128 or PETSc.COMM_WORLD.size != 1:
    raise RuntimeError("requires a single rank, complex128 PETSc and enabled checks")
edges = np.array(list(it.combinations(range(4), 2)))
faces = np.array(list(it.combinations(range(4), 3)))
G = np.vstack([-np.ones(3), np.eye(3)])
ct = bx.CellType.tetrahedron


def gens(p):
    # canonical sorted local vertices. entity, index, order, Whitney endpoints, multipliers
    for i, (a, b) in enumerate(edges):
        for q in range(1, p + 1):
            yield 1, i, q, a, b, (b,) * (q - 1)
    for i, (a, b, c) in enumerate(faces):
        for j, h in ((b, c), (c, b)):
            for q in range(2, p + 1):
                for r in range(q - 1):
                    yield 2, i, q, a, j, (h,) + (b,) * r + (c,) * (q - 2 - r)
    if p == 3:
        for i in [1, 2, 3]:
            yield 3, 0, 3, 0, i, tuple(j for j in [1, 2, 3] if j != i)


def raw(p, t):
    L = np.c_[1 - t.sum(1), t]
    V = []
    for _, _, _, a, b, m in gens(p):
        V.append((L[:, a, None] * G[b] - L[:, b, None] * G[a]) * np.prod(L[:, m], axis=1)[:, None])
    return np.stack(V, axis=2)


@lru_cache(None)
def ref(p):
    e = bx.create_element(bx.ElementFamily.N1E, ct, p, bx.LagrangeVariant.legendre)
    T = e.interpolation_matrix @ raw(p, e.points).transpose(1, 0, 2).reshape(-1, e.dim)
    assert np.linalg.matrix_rank(T) == e.dim
    q, w = bx.make_quadrature(ct, 2 * p + 2, bx.QuadratureType.xiao_gimbutas)
    assert abs(e.tabulate(0, q)[0].transpose(0, 2, 1) @ T - raw(p, q)).max() < 1e-10
    return e, T


def tab(p, q, second=False):
    e, T = ref(p)
    a = e.tabulate(2 if second else 1, q).transpose(0, 1, 3, 2) @ T
    c = lambda g: np.stack(
        [g[1, :, 2] - g[2, :, 1], g[2, :, 0] - g[0, :, 2], g[0, :, 1] - g[1, :, 0]], axis=1
    )
    C = c(a[1:4])
    if not second:
        return a[0], C
    h = np.array([[4, 5, 6], [5, 7, 8], [6, 8, 9]])
    return a[0], C, a[1:4], np.array([c(a[ids]) for ids in h])


@lru_cache(None)
def volume(p, plus=0):
    q, w = bx.make_quadrature(ct, 2 * p + 2 + plus, bx.QuadratureType.xiao_gimbutas)
    E, C, dE, dC = tab(p, q, True)

    def gram(B):
        return np.einsum("qia,qjb,q->ijab", B, B, w, optimize=True).reshape(9, -1)

    return q, w, E, C, dE, dC, gram(E), gram(C)


def topology(X, T):
    assert np.all(np.diff(T, axis=1) > 0)
    n = len(T)
    ee, ie = np.unique(T[:, edges].reshape(-1, 2), axis=0, return_inverse=True)
    ie = ie.reshape(n, 6)
    ff, ic, cnt = np.unique(
        T[:, faces].reshape(-1, 3), axis=0, return_inverse=True, return_counts=True
    )
    ic = ic.reshape(n, 4)
    assert cnt.max() == 2
    order = np.argsort(ic.ravel())
    off = cnt.cumsum()
    l = order[off - cnt]
    r = order[off - 1]
    ef = np.unique(ff[cnt == 1][:, [[0, 1], [0, 2], [1, 2]]].reshape(-1, 2), axis=0)
    be = np.isin(ee[:, 0] * len(X) + ee[:, 1], ef[:, 0] * len(X) + ef[:, 1])
    # A closed manifold has two boundary faces per boundary edge.
    assert 2 * len(ef) == 3 * np.sum(cnt == 1)
    dx = X[ee[:, 1]] - X[ee[:, 0]]
    length = np.linalg.norm(dx, axis=1)
    return SimpleNamespace(ee=ee, ie=ie, ff=ff, ic=ic, cnt=cnt, l=l, r=r, be=be, length=length)


def space(t, P):
    ep = np.full(len(t.ee), 4)
    fp = np.full(len(t.ff), 4)
    np.minimum.at(ep, t.ie, P[:, None])
    np.minimum.at(fp, t.ic, P[:, None])
    intersect(t, ep, fp)
    # Shared tangential orders are intersections. Every other mode vanishes on the interface.
    n = 0
    dofs = []
    for level in (1, 2, 3):
        o = [None]
        for allowed, num in ((ep, level <= 3), (fp, 2 * (level - 1)), (P, 3 if level == 3 else 0)):
            b = np.full((len(allowed), int(num)), -1, np.int32)
            a = allowed >= level
            b[a] = np.arange(n, n + b[a].size).reshape(b[a].shape)
            n += b[a].size
            o.append(b)
        dofs.append(o)
    maps = {}
    for p in np.unique(P):
        rows = np.flatnonzero(P == p)
        local = []
        cnt = {}
        for kind, i, q, *_ in gens(int(p)):
            c = cnt.get((kind, i, q), 0)
            cnt[kind, i, q] = c + 1
            entity = t.ie[rows, i] if kind == 1 else t.ic[rows, i] if kind == 2 else rows
            local.append(dofs[q - 1][kind][entity, c])
        maps[int(p)] = (rows, np.stack(local, axis=1))
    return n, maps, prolongation(t, dofs, n)


def geometry(X, T):
    a = X[T]
    J = (a[:, 1:] - a[:, 0, None]).transpose(0, 2, 1)
    det = np.linalg.det(J)
    assert np.min(abs(det)) > 1e-13
    return a[:, 0], np.linalg.inv(J), J / det[:, None, None], abs(det)


@lru_cache(None)
def mixed(p, plus):
    _, w, E, C, *_ = volume(p, plus)
    return np.einsum("qia,qjb,q->ijab", C, E, w, optimize=True).reshape(9, -1)


def curl_gram(p, B, D, c, plus=0):
    # Physical curl = exp(i c.r) (curl + i c cross) applied to the envelope.
    M, C = volume(p, plus)[-2:]
    flat = lambda a: a.reshape(-1, 9)
    R = flat(D.transpose(0, 2, 1) @ D) @ C
    if not np.any(c):
        return R
    x, y, z = c
    W = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]]) @ B.transpose(0, 2, 1)
    cross = (flat(D.transpose(0, 2, 1) @ W) @ mixed(p, plus)).reshape(
        len(B), len(volume(p, plus)[2][0, 0]), -1
    )
    return (
        R
        + flat(W.transpose(0, 2, 1) @ W) @ M
        + 1j * (cross - cross.transpose(0, 2, 1)).reshape(len(B), -1)
    )


def assembly(X, T, M, P, phys, plus=0):
    t = pairs(X, topology(X, T), phys)
    n, maps, U = space(t, P)
    assert n <= 56000
    x, B, D, W = geometry(X, T)
    c = getattr(phys, "carrier", np.zeros(3))
    K = phys.k**2 * phys.material[M]
    rhs = np.zeros(n, complex)
    ai = []
    aj = []
    av = []
    for p, (rows, I) in maps.items():
        q, w, E, C, _, _, MM, KK = volume(p, plus)
        for left in range(0, len(rows), 256):
            s = rows[left : left + 256]
            idx = I[left : left + 256]
            H = curl_gram(p, B[s], D[s], c, plus)
            L = (B[s] @ B[s].transpose(0, 2, 1)).reshape(-1, 9) @ MM
            A = ((H - K[s, None] * L) * W[s, None]).reshape(len(s), idx.shape[1], -1)
            xyz = x[s, None] + q @ np.linalg.inv(B[s]).transpose(0, 2, 1)
            F = phys.source(xyz.reshape(-1, 3), np.repeat(M[s], len(w))).reshape(xyz.shape)
            b = ((F @ B[s].transpose(0, 2, 1)) * w[None, :, None]).reshape(len(s), -1) @ E.reshape(
                -1, idx.shape[1]
            )
            valid = idx >= 0
            np.add.at(rhs, idx[valid], (b * W[s, None])[valid])
            h, i, j = np.where(valid[:, :, None] & valid[:, None, :])
            ai.append(idx[h, i])
            aj.append(idx[h, j])
            av.append(A[h, i, j])
    A = sp.coo_matrix(
        (np.concatenate(av), (np.concatenate(ai), np.concatenate(aj))), shape=(n, n)
    ).tocsr()
    A.sort_indices()
    return A, rhs, SimpleNamespace(c=c, U=U, t=t, x=x, B=B, D=D, W=W, maps=maps, K=K)


def linear(A, b, goal=None):
    A.sort_indices()
    Q = PETSc.Mat().createAIJWithArrays(
        A.shape, (A.indptr, A.indices, A.data), comm=PETSc.COMM_SELF
    )
    k = PETSc.KSP().create(comm=PETSc.COMM_SELF)
    k.setOperators(Q)
    k.setType("preonly")
    pc = k.getPC()
    pc.setType("lu")
    pc.setFactorSolverType("mumps")
    u, v = Q.createVecs()
    v.array[:] = b
    k.solve(v, u)
    assert k.getConvergedReason() > 0
    y = u.array.copy()
    z = None
    if goal is not None:
        v.array[:] = goal.conj()
        k.solveTranspose(v, u)
        assert k.getConvergedReason() > 0
        z = u.array.copy().conj()
        assert np.linalg.norm(A.conj().T @ z - goal) < 1e-8 * np.linalg.norm(goal)
    for obj in (u, v, k, Q):
        obj.destroy()
    res = float(np.linalg.norm(A @ y - b) / np.linalg.norm(b))
    assert res < 1e-8
    return y, res, z


def evaltab(h, s, E, C):
    U = h.coeff[s, : E.shape[-1]]
    return np.einsum("qia,sa->sqi", E, U, optimize=True) @ h.B[s], np.einsum(
        "qia,sa->sqi", C, U, optimize=True
    ) @ h.D[s].transpose(0, 2, 1)


def norm2(v):
    return np.sum(abs(v) ** 2, axis=-1)


def estimate(X, T, M, P, h, phys):
    # mu=1, piecewise constant epsilon, divergence-free impressed current with continuous normal flux
    n = len(P)
    t = h.t
    scale = t.length[t.ie].max(axis=1) / P
    vol = np.zeros(n)
    jump = np.zeros(n)
    en = np.zeros(n)
    c = h.c
    for p, (rows, I) in h.maps.items():
        q, w, E, C, dE, dC, *_ = volume(p, max(0, 10 - 2 * p - 2) if hasattr(h, "rays") else 0)
        for left in range(0, len(rows), 180):
            s = rows[left : left + 180]
            U = h.coeff[s, : I.shape[1]]
            V, R = evaltab(h, s, E, C)
            if hasattr(h, "jets"):
                e0, c0, cc0, d0 = h.jets(h, s, q)
                V += e0
                R += c0
            en[s] = (norm2(R + 1j * np.cross(c, V)) + abs(h.K[s, None]) * norm2(V)) @ w * h.W[s]

            def derivative(D, L):
                a = np.einsum("kqia,sa->sqki", D, U, optimize=True)
                return (h.B[s].transpose(0, 2, 1)[:, None] @ a) @ L[:, None]

            d = derivative(dC, h.D[s].transpose(0, 2, 1))
            cc = d[:, :, [1, 2, 0], [2, 0, 1]] - d[:, :, [2, 0, 1], [1, 2, 0]]
            grad = derivative(dE, h.B[s])
            div = np.trace(grad, axis1=-2, axis2=-1)
            if hasattr(h, "jets"):
                cc += cc0
                div += d0
            if np.any(c):
                cc += 1j * (
                    np.cross(c, R) + div[:, :, None] * c - np.einsum("i,sqij->sqj", c, grad)
                ) - np.cross(c, np.cross(c, V))
                div = div + 1j * (V @ c)
            xyz = h.x[s, None] + q @ np.linalg.inv(h.B[s]).transpose(0, 2, 1)
            F = phys.source(xyz.reshape(-1, 3), np.repeat(M[s], len(w))).reshape(xyz.shape)
            if hasattr(h, "rays"):
                import localwave

                residual = F + h.K[s, None, None] * V - cc
                if h.nw:
                    v, _, rot2, _ = localwave.jets(h, s, np.c_[1 - q.sum(1), q])
                    residual += rot2 - h.K[s, None, None] * v
                localwave.probe(h, s, q, w, residual)
            val = norm2(F + h.K[s, None, None] * V - cc) + abs(h.K[s, None]) * abs(div) ** 2
            vol[s] = (val @ w) * h.W[s] * scale[s] ** 2
    q, w = bx.make_quadrature(bx.CellType.triangle, 6)
    E = np.empty((4 * n, len(q), 3), complex)
    C = np.empty_like(E)
    for i, F in enumerate(faces):
        r = np.c_[1 - q.sum(1), q] @ bx.geometry(ct)[F]
        for p, (s, I) in h.maps.items():
            E[4 * s + i], C[4 * s + i] = evaltab(h, s, *tab(p, r))
            if hasattr(h, "jets"):
                e0, c0, *_ = h.jets(h, s, r)
                E[4 * s + i] += e0
                C[4 * s + i] += c0
    C += 1j * np.cross(c, E)
    f = X[t.ff]
    ab = f[:, 1:] - f[:, :1]
    a = np.cross(ab[:, 0], ab[:, 1])
    d = np.linalg.norm(a, axis=1)
    normal = a[:, None] / d[:, None, None]
    l = t.l
    r = t.r
    # Each pair contributes once. Transport both fields into the same Bloch frame.
    a, b = t.master, t.slave
    r = r.copy()
    r[a] = l[b]
    phase = np.ones(len(l), complex)
    phase[a] = t.pf[a] / t.pf[b]
    phase = phase[:, None, None]
    V = E[l] - phase * E[r]
    h.trace = float(np.max(np.abs(np.cross(normal, V))))
    assert h.trace < 1e-7
    JJ = norm2(np.cross(normal, C[l] - phase * C[r]))
    kl = h.K[l // 4, None, None]
    kr = h.K[r // 4, None, None]
    JN = abs(np.sum((kl * E[l] - phase * kr * E[r]) * normal, axis=2)) ** 2 / np.maximum(
        abs(kl[:, :, 0]), abs(kr[:, :, 0])
    )
    face = (JJ + JN) @ w * d * 0.5 * np.minimum(scale[l // 4], scale[r // 4])
    for i in (l, r):
        np.add.at(jump, i // 4, face)
    for port in h.portdata:
        ids, kt, Y, out, inc, sign = port
        pos = np.c_[1 - q.sum(1), q] @ f[ids, :, :2]
        plane = np.exp(1j * pos @ (kt - c[:2]).T - 1j * c[2] * (f[ids[0], 0, 2] - X[:, 2].max()))
        if hasattr(h, "adj_flux"):
            flux = plane @ h.adj_flux[sign]
        else:
            flux = -1j * (plane @ np.einsum("mij,mj->mi", Y, out - inc))
        rot = np.cross([0, 0, sign], C[l[ids]])[:, :, :2]
        defect = norm2(rot - flux) @ w * d[ids] * scale[l[ids] // 4]
        np.add.at(jump, l[ids] // 4, defect)
    h.energy = en
    h.vol = vol
    h.jump = jump
    h.face = face
    h.ind = vol + jump
    h.eta = float(np.sqrt(h.ind.sum() / en.sum()))
    assert np.isfinite(h.eta)
