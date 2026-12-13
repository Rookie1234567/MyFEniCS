"""Matched pairs of tetrahedra. Use one vector coefficient per disjoint pair.
No reference values here. The four alternatives use exactly the same graph.
"""

import numpy as np, json, sys, time, hashlib, gc
from pathlib import Path
from types import SimpleNamespace
from cases import model
from maxwell import faces, G
from carrier import compute, eliminate
from assemble import assemble
from stability import vec


def select(h, state, number):
    X, T, M, P, _ = state
    t = h.t
    left, right = t.l // 4, t.r // 4
    w = 0.15 * h.ind / h.ind.sum() + 0.85 * h.goal_weight / h.goal_weight.sum()
    rank = (w[left] + w[right]) * (0.5 + h.face / np.maximum(h.ind[left] + h.ind[right], 1e-30))
    label = np.full(len(T), -1)
    center = np.zeros_like(h.x)
    wave = np.zeros_like(h.x)
    face = np.full(len(T), -1)
    picked = []
    for i in np.argsort(-rank):
        if t.cnt[i] != 2:
            continue
        pair = np.array([left[i], right[i]])
        if (label[pair] >= 0).any():
            continue
        owner = pair[w[pair].argmax()]
        label[pair] = len(picked)
        face[pair] = [t.l[i] % 4, t.r[i] % 4]
        center[pair] = X[t.ff[i]].mean(0)
        wave[pair] = np.sqrt(h.K[owner]).real * h.rays[h.best[owner]]
        picked.append(int(i))
        if len(picked) == number:
            break
    assert len(picked) == number and np.all(np.bincount(label[label >= 0]) == 2)
    return SimpleNamespace(label=label, center=center, k=wave, face=face, selected=picked, n=number)


def scalar(L, gradL, offset, k, ids):
    # Same face vertices in both cells give identical shared traces.
    a = L[:, ids]
    coef = len(ids) ** len(ids)
    phi = coef * np.exp(1j * np.sum(offset * k[:, None], axis=2))
    poly = a.prod(1)
    deriv = np.stack([np.delete(a, i, axis=1).prod(1) for i in range(len(ids))], axis=1)
    b = phi * poly
    d = phi[:, :, None] * (deriv @ gradL[:, ids] + 1j * poly[None, :, None] * k[:, None])
    return b, d


def shape(h, s, L, x):
    p = h.patch
    label = p.label[s]
    n = 3 if np.any(label >= 0) else 0
    V = np.zeros((len(s), len(L), 3, n), complex)
    C = np.zeros_like(V)
    cols = np.full((len(s), n), -1)
    if n:
        cols = np.where(label[:, None] >= 0, 3 * label[:, None] + np.arange(3), -1)
        for j in range(4):
            a = np.where(p.face[s] == j)[0]
            if len(a) == 0:
                continue
            r = s[a]
            ids = faces[j] if p.shared else np.arange(4)
            b, d = scalar(L, G @ h.B[r], x[a] - p.center[r, None], p.wave[r], ids)
            V[a] = b[:, :, None, None] * np.eye(3)
            C[a] = np.cross(d[:, :, None, :], np.eye(3)).swapaxes(2, 3)
    return V, C, cols


def check_trace(state, h, field):
    X, T = state[:2]
    t = h.t
    q = np.array([[0.1, 0.2, 0.7], [0.6, 0.2, 0.2], [1 / 3] * 3])
    # Include all faces, both sides and Floquet phase, with polynomial part.
    from maxwell import raw

    traces = np.zeros((len(T) * 4, len(q), 3), complex)
    coeff = h.U @ field[: h.n]
    extra = field[h.n :]
    for j, F in enumerate(faces):
        L = np.zeros((len(q), 4))
        L[:, F] = q
        for order, (s, I) in h.maps.items():
            v = (
                np.einsum("qic,sc->sqi", raw(order, L[:, 1:]), np.where(I >= 0, coeff[I], 0))
                @ h.B[s]
            )
            V, _, idx = shape(h, s, L, L @ X[T[s]])
            if idx.size:
                v += np.einsum("sqic,sc->sqi", V, np.where(idx >= 0, extra[idx], 0))
            traces[4 * s + j] = v
    r = t.r.copy()
    r[t.master] = t.l[t.slave]
    factor = np.ones(len(r), complex)
    factor[t.master] = t.pf[t.master] / t.pf[t.slave]
    ab = X[t.ff[:, 1:]] - X[t.ff[:, :1]]
    normal = np.cross(ab[:, 0], ab[:, 1])
    normal /= np.linalg.norm(normal, axis=1)[:, None]
    diff = traces[t.l] - factor[:, None, None] * traces[r]
    jump = float(np.max(abs(np.cross(normal[:, None], diff))))
    assert jump < 1.0e-7
    return jump


def solve(state, f, p, shared, phase, degree=12, condense=True):
    p.shared = shared
    p.wave = p.k if phase else np.zeros_like(p.k)
    p.evaluate = shape
    h = assemble(*state[:4], f, degree=degree, variant="base", stream=True, patch=p)
    u, z, a, power, r = eliminate(h, f, condense)
    r["trace"] = max(check_trace(state, h, y) for y in [u, z])
    return a, power, r


def run(root, name, g, j):
    path = Path(root) / g / name / "hp"
    fn = f"step{int(j):02}.npz"
    assert (
        hashlib.sha256((path / fn).read_bytes()).hexdigest()
        == json.loads((path / "seal.json").read_text())[fn]
    )
    with np.load(path / fn) as z:
        state = tuple(z[k] for k in ("X", "T", "M", "P", "depth"))
        base = z["amp"]
    f = model(name, "direct")
    h, amp, power, rec, _ = compute(state, f, None, 12, "joint")
    assert np.max(abs(amp - base)) < 1e-7
    patch = select(h, state, 64)
    mn = h.mn
    del h
    out = Path(root) / "pairs" / g / name / j
    out.mkdir(parents=True)
    np.savez_compressed(out / "selection.npz", faces=patch.selected, label=patch.label, k=patch.k)
    rows = []
    for tag in ["base", "cell0", "cellK", "face0", "faceK"]:
        if tag != "base":
            amp, power, rec = solve(state, f, patch, tag.startswith("face"), tag.endswith("K"))
            assert rec["ndof"] == rows[0]["ndof"] + 3 * patch.n
            if tag == "faceK" and g == "A" and j == "2":
                full = solve(state, f, patch, True, True, 12, False)[0]
                high = solve(state, f, patch, True, True, 15, True)[0]
                rec.update(full=float(abs(amp - full).max()), high=float(abs(amp - high).max()))
                assert max(rec["full"], rec["high"]) < 1e-7
        np.savez_compressed(out / (tag + ".npz"), amp=amp, power=power, mn=mn)
        rows.append(dict(case=name, mesh=g, step=int(j), method=tag, **rec))
        print(name, g, j, tag, rec["ndof"], rec["res"], rec["trace"])
        gc.collect()
    (out / "log.json").write_text(json.dumps(rows, indent=2))
    (out / "seal.json").write_text(
        json.dumps({p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in out.iterdir()})
    )


if __name__ == "__main__":
    run(*sys.argv[1:])
