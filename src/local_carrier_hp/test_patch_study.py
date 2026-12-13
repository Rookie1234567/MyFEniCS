"""Analytic checks use actual input geometry. No PDE solution or reference is required."""

import numpy as np
from cases import start, model
from maxwell import geometry, G, faces, topology
from patch_study import scalar
from stability import rules
from localwave import directions


def test_gradient_and_trace():
    X, T, M, P, _ = start("granetTE")
    t = topology(X, T)
    cells = np.flatnonzero((t.cnt == 2) & (M[t.l // 4] != M[t.r // 4]))
    assert len(cells) > 0
    origin, B, *_ = geometry(X, T)
    k = 2 * np.pi * directions(model("granetTE", "direct"))[0:1]
    for face in cells[::15]:
        center = X[t.ff[face]].mean(0)
        values = []
        for side in [t.l[face], t.r[face]]:
            i, j = divmod(side, 4)
            shape = faces[j]

            def evaluate(x):
                y = B[i] @ (x - origin[i])
                L = np.r_[1 - y.sum(), y][None, :]
                return scalar(L, (G @ B[i])[None], (x - center)[None, None], k, shape)

            pt = np.array([0.2, 0.35, 0.45]) @ X[t.ff[face]]
            val, grad = evaluate(pt)
            values.append(val)
            e = 1.0e-7
            fd = np.array(
                [
                    (evaluate(pt + d)[0] - evaluate(pt - d)[0]).item() / (2 * e)
                    for d in e * np.eye(3)
                ]
            )
            np.testing.assert_allclose(grad[0, 0], fd, rtol=5e-7, atol=1e-7)
            for other in range(4):
                if other != j:
                    assert abs(evaluate(X[T[i, faces[other]]].mean(0))[0].item()) < 1e-11
        np.testing.assert_allclose(values[0], values[1], atol=1e-12, rtol=0)


def test_past_only():
    x = np.array([[1], [0.2], [0.205], [0.204], [0.1]], complex)
    y = x.copy()
    r = rules(x, y, 0.01)
    assert [v["stable"] for v in r] == [False, False, False, True, False]
    for i in range(len(r)):
        assert r[: i + 1] == rules(x[: i + 1], y[: i + 1], 0.01)
    assert not any(z["stable"] for z in rules(x, y + 0.02, 0.01))
