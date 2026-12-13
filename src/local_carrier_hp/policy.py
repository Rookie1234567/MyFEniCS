"""Local hp actions. Costs count constrained field unknowns, not bytes."""

import numpy as np
from collections import defaultdict
from periodic import orient
from adaptive import count, quality, tail
from maxwell import edges, faces

opposite = [np.flatnonzero(np.isin(faces, e).sum(1) == 2) for e in edges]


def incidence(I):
    groups = defaultdict(list)
    for i, row in enumerate(I):
        for k in row:
            groups[k].append(i)
    return groups


def propose(state, h, phys, limit, goal, economic, direction=False):
    X, T, M, P, depth = state
    t = h.t
    N = len(P)
    # Product of primal and Hermitian-adjoint residual estimators, with global safeguard.
    w = h.ind / h.ind.sum()
    if goal:
        w = 0.15 * w + 0.85 * h.goal_weight / h.goal_weight.sum()
    h.weight = w
    rho = tail(h, P)
    h.rho = rho
    EC = t.ec[t.ie]
    FC = t.fc[t.ic]
    stars = incidence(t.ie)
    e_near = incidence(EC)
    f_near = incidence(FC)
    copies = defaultdict(list)
    for i, k in enumerate(t.ec):
        copies[k].append(i)
    ep = {k: min(P[v]) for k, v in e_near.items()}
    fp = {k: min(P[v]) for k, v in f_near.items()}
    # For a set of p promotions, each minimum must change on ALL incident cells.
    Q = P.copy()

    def pprice(group, apply=False):
        ekeys = {k for i in group for k in EC[i]}
        fkeys = {k for i in group for k in FC[i]}
        cost = 3 * sum(Q[i] == 2 for i in group)
        for k in ekeys:
            new = min(Q[i] + (i in group) for i in e_near[k])
            cost += new - ep[k]
            if apply:
                ep[k] = new
        for k in fkeys:
            new = min(Q[i] + (i in group) for i in f_near[k])
            cost += new * (new - 1) - fp[k] * (fp[k] - 1)
            if apply:
                fp[k] = new
        return int(cost)

    # Competing candidates: promote the blockers on a shared edge, or bisect
    # one complete edge orbit. Scores deliberately use no geometric feature labels.
    q = quality(X[T])
    diam = t.length[t.ie].max(1)
    concentration = h.jump / np.maximum(h.ind, 1e-30)
    rough = np.clip(0.75 * rho + 0.25 * concentration, 0, 1)
    if direction:
        from directional import detail

        var = detail(state, h)
        # Attenuation across one characteristic length per polynomial order.
        unresolved = np.clip(1 - np.exp(-np.sqrt(h.K).imag * diam / P), 0, 1)
    candidates = []
    seen = set()
    for k, v in e_near.items():
        if ep[k] < 3:
            group = frozenset(i for i in v if P[i] == ep[k])
            if group not in seen:
                seen.add(group)
                g = list(group)
                price = pprice(group)
                gain = sum(w[i] * (0.72 if P[i] == 1 else 0.90 - 0.67 * rough[i]) for i in g)
                candidates.append((gain / (price if economic else 1), 0, k, g, price, gain))
        if ep[k] < 2 or len(v) != len(set(v)):
            continue
        # Each old incident face becomes two faces and one new edge.
        # Each parent adds a new interior face and a second set of cell modes.
        incident = {FC[i, j] for i in v for j in opposite[np.flatnonzero(EC[i] == k)[0]]}
        price = int(
            ep[k]
            + sum(fp[a] ** 2 for a in incident)
            + sum(P[i] * (P[i] - 1) + 3 * (P[i] == 3) for i in v)
        )
        gain = np.sum(w[v] * (0.22 + 0.58 * rough[v]) * (t.length[k] / diam[v]) ** 1.6)
        if direction:
            sensitivity = var[v, np.argmax(EC[v] == k, axis=1)]
            benefit = (
                (0.22 + 0.58 * rough[v]) * (0.25 + 0.75 * sensitivity) * (1 + 1.8 * unresolved[v])
            )
            gain = np.sum(w[v] * benefit)
        candidates.append((gain / (price if economic else 1), 1, k, v, price, gain))
    if hasattr(h, "utility"):
        for i, gain in enumerate(h.utility):
            if gain > 0:
                candidates.append((gain / 3, 2, i, [i], 3, gain))
    free = limit - h.ndof
    used = np.zeros(N, bool)
    act = np.zeros(N, int)
    enrich = np.zeros(N, bool)
    pts = []
    add = []
    par = []
    moves = []
    for score, ish, k, v, price, gain in sorted(candidates, key=lambda x: -x[0]):
        if free == 0:
            break
        if ish != 2 and used[v].any():
            continue
        if ish == 2:
            if free < 3 or act[k] == 2:
                continue
            enrich[k] = True
            free -= 3
            continue
        elif not ish:
            group = set(v)
            actual = pprice(group)
            if actual > free:
                continue
            assert actual >= price
            pprice(group, True)
            Q[v] += 1
            act[v] = 1
        else:
            if price > free + 3 * sum(enrich[v]):
                continue
            patch = []
            for e in copies[k]:
                a, b = t.ee[e]
                mid = (X[a] + X[b]) / 2
                z = stars[e] * 2
                child = T[z].copy()
                mask = np.vstack([T[stars[e]] == a, T[stars[e]] == b])
                xyz = X[child]
                xyz[mask] = mid
                if quality(xyz).min() < min(0.20, 0.73 * min(q[z])):
                    break
                patch.append((mid, z, child, mask))
            if len(patch) != len(copies[k]):
                continue
            for mid, z, child, mask in patch:
                child[mask] = len(X) + len(pts)
                pts.append(mid)
                add.extend(child)
                par.extend(z)
            free += 3 * sum(enrich[v])
            enrich[v] = False
            actual = price
            act[v] = 2
        used[v] = True
        free -= actual
        moves.append([ish, int(k), price, actual, float(gain), len(copies[k])])
    blocked = act == 2
    idx = np.r_[np.flatnonzero(~blocked), np.asarray(par, int)]
    Y, S = orient(
        np.vstack([X, np.array(pts).reshape(-1, 3)]),
        np.vstack([T[~blocked], np.array(add, int).reshape(-1, 4)]),
    )
    cand = Y, S, M[idx], Q[idx], depth[idx] + blocked[idx]
    after = count(cand, phys)
    h.parents = idx
    h.chosen = enrich
    after += 3 * int(sum(enrich))
    assert after == limit - free, (after, limit - free)
    return cand, act, moves, after
