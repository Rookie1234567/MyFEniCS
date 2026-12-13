"""Small 3D Maxwell benchmarks. Local propagation and optional separate metal correction."""

import numpy as np, scipy.sparse as sp
from assemble import assemble
from maxwell import linear, geometry, topology
from field import indicators
from policy import propose
from periodic import pairs
from waves import skin
from types import SimpleNamespace
from localwave import directions


def eliminate(h, f, condense=True):
    n = h.A.shape[0]
    a = len(h.inc)
    V = -1j * h.S * h.F.getH() @ h.Y
    rhs = np.r_[2 * (V @ h.inc), np.zeros(a, complex)]
    goal = np.zeros_like(rhs)
    j = np.flatnonzero((h.mn == 0).all(1)).item()
    goal[n + 2 * j : n + 2 * j + 2] = f.inc / np.vdot(f.inc, f.inc)
    G = sp.bmat([[h.A, V], [-h.F, sp.eye(a)]], format="csr")
    assert h.diag.min() > 0
    scale = np.r_[1 / np.sqrt(h.diag), np.ones(a)]
    del h.A, V
    A = G
    del G
    A.data *= scale[A.indices]
    A.data *= np.repeat(scale, np.diff(A.indptr))
    m = n - h.nw
    cond = 1.0
    if h.nw and condense:
        keep = np.r_[0:m, n : n + a]
        B = A[keep, m:n]
        C = A[m:n, keep]
        H = A[m:n, m:n].tobsr(blocksize=(3, 3))
        assert np.array_equal(H.indices, np.arange(h.nw // 3)) and (np.diff(H.indptr) == 1).all()
        cond = float(np.linalg.cond(H.data).max())
        assert cond < 1e8
        original = H.copy()
        H.data[:] = np.linalg.inv(H.data)
        IC = H @ C
        BI = B @ H
        S = (A[keep][:, keep] - B @ IC).tocsr()
        del A
        y, _, z = linear(S, (scale * rhs)[keep], (scale * goal)[keep])
        e = -IC @ y
        ez = -BI.getH() @ z
        u = np.r_[y[:m], e, y[m:]] * scale
        v = np.r_[z[:m], ez, z[m:]] * scale
        # Reconstruct both block residuals in the original, unscaled equations.
        primal = np.r_[
            (S @ y + B @ (e + IC @ y)) / scale[keep] - rhs[keep],
            (C @ y + original @ e) / scale[m:n],
        ]
        adjoint = np.r_[
            (S.getH() @ z + C.getH() @ (ez + BI.getH() @ z)) / scale[keep] - goal[keep],
            (B.getH() @ z + original.getH() @ ez) / scale[m:n],
        ]
        assert not np.any(rhs[m:n]) and not np.any(goal[m:n])
    else:
        y, _, z = linear(A, scale * rhs, scale * goal)
        u, v = scale * y, scale * z
        primal = (A @ y) / scale - rhs
        adjoint = (A.getH() @ z) / scale - goal
    norm = np.linalg.norm
    res = norm(primal) / norm(rhs)
    dual = norm(adjoint) / norm(goal)
    identity = abs(np.vdot(goal, u) - np.vdot(v, rhs))
    amp = h.F @ u[:n] - h.inc
    pin = np.vdot(h.inc, h.Y @ h.inc).real
    power = (amp.conj() * (h.Y @ amp)).real.reshape(2, -1, 2).sum(2) / pin
    loss = np.vdot(u[:n], h.loss @ u[:n]).real / (pin * h.S)
    balance = power.sum() + loss - 1
    assert max(res, dual, identity, abs(balance)) < 1e-7
    del h.loss
    return (
        u[:n],
        v[:n],
        amp.reshape(2, -1, 2),
        power,
        dict(
            ndof=n,
            base=h.n,
            skin=h.ns,
            active=h.nw // 3,
            global_field=m if condense else n,
            res=res,
            dual=dual,
            identity=identity,
            balance=balance,
            cond=cond,
        ),
    )


def compute(state, f, extra, degree, method, condense=True):
    X, T, M, P, d = state
    rays = directions(f)
    lab = np.full(len(T), -1) if extra is None else extra
    active = lab >= 0
    k = np.sqrt(f.material[M]).real[:, None] * f.k * rays[lab]
    k[~active] = 0
    if method == "zero":
        k[:] = 0
    variant = "skin" if method in ("skin", "combined") else "base"
    h = assemble(X, T, M, P, f, degree=degree, variant=variant, stream=True, local=(active, k))
    field, z, amp, power, r = eliminate(h, f, condense)
    h.rays = np.vstack([rays, np.zeros(3)])
    indicators(state, h, f, field, z, amp)
    r["trace"] = max(h.trace, h.adjoint_trace)
    h.lab = lab
    # Squared normalized correlation of the weak residual, capped for leave-one-out cases.
    scale = (h.t.length[h.t.ie].max(1) / P) ** 2
    pr = np.minimum(1, h.cor * scale[:, None] / np.maximum(1e-32, h.ind[:, None]))
    du = np.minimum(1, h.dual_cor * scale[:, None] / np.maximum(1e-32, h.dual_ind[:, None]))
    merit = 0.15 * pr + 0.85 * np.sqrt(pr * du)
    h.best = merit[:, :-1].argmax(1)
    h.value = merit[:, :-1].max(1)
    r.update(nrays=len(rays), distinct=len(set(lab[active].tolist())), eta=h.eta)
    return (
        h,
        amp,
        power,
        r,
        dict(label=lab, kcell=k, rays=rays, best=h.best, merit=h.value, field=field, adjoint=z),
    )


def skcount(state, f):
    X, T, M, P, d = state
    h = SimpleNamespace(
        t=pairs(X, topology(X, T), f), K=f.k**2 * f.material[M], B=geometry(X, T)[1]
    )
    sk = skin(X, T, h, f)
    return len(sk.keys) + len(sk.vkeys) if sk else 0


def decide(state, h, f, limit, method, details):
    w = 0.15 * h.ind / h.ind.sum() + 0.85 * h.goal_weight / h.goal_weight.sum()
    if method != "skin":
        h.utility = w * h.value
    reserve = h.ns
    for _ in range(10):
        cand, code, moves, pred = propose(state, h, f, limit - reserve, True, True)
        expect = pred + (skcount(cand, f) if h.ns else 0)
        if expect <= limit:
            break
        reserve += expect - limit + 1
    assert expect <= limit
    idx = h.parents
    lab = np.where(h.chosen[idx], h.best[idx], -1)
    details.update(chosen=h.chosen, next_parent=idx, next_label=lab)
    return cand, code, expect, lab
