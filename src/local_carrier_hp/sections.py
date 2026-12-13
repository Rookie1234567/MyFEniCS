"""Exact tetrahedron-plane intersections. No triangulation of quadrilaterals."""

from pathlib import Path
from itertools import combinations
import numpy as np, json, sys

edges = np.array(list(combinations(range(4), 2)))


def section(path, y=0.079):
    z = np.load(path)
    X, T, P, d = z["X"], z["T"], z["P"], z["depth"]
    lab = z.get("label", np.full(len(T), -1))
    assert abs(X[:, 1] - y).min() > 1e-10
    area = 0
    rows = []
    pts = {}
    for i in np.where((X[T, 1].min(1) < y) & (X[T, 1].max(1) > y))[0]:
        a, b = X[T[i, edges]].transpose(1, 0, 2)
        k = (a[:, 1] - y) * (b[:, 1] - y) < 0
        a, b = a[k], b[k]
        v = (a + (b - a) * ((y - a[:, 1]) / (b[:, 1] - a[:, 1]))[:, None])[:, [0, 2]]
        t = v - v.mean(0)
        v = v[np.argsort(np.arctan2(t[:, 1], t[:, 0]))]
        area += 0.5 * np.linalg.det(np.stack([v, np.roll(v, -1, axis=0)], 1)).sum()
        seq = []
        for x, r in v:
            key = (round(x * 10000), round((1.32 - r) * 10000))
            seq.append(pts.setdefault(key, len(pts)))
        rows.append([int(P[i]), int(d[i]), int(lab[i]), *seq])
    assert abs(area - 1.44) < 1e-10
    return dict(
        n=len(T),
        a=int(sum(lab >= 0)),
        p=np.bincount(P, minlength=4)[1:].tolist(),
        u=int(sum(d == 0)),
        v=list(pts),
        t=rows,
    )


def make(source, target):
    root = Path(source)
    data = {}
    for name in ["TE", "TM"]:
        for m in ["hp", "joint"]:
            dr = root / ("granet" + name) / m
            log = json.loads((dr / "log.json").read_text())
            data[name + m] = [
                dict(section(dr / f"step{j:02}.npz"), dof=r["ndof"]) for j, r in enumerate(log)
            ]
    data["rays"] = np.load(dr / "step06.npz")["rays"].round(3).tolist()
    Path(target).write_text(json.dumps(data, separators=(",", ":")))


if __name__ == "__main__":
    make(*sys.argv[1:])
