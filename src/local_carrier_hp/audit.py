"""Cross-check complete and condensed systems, projections, and analytic jets."""

from cases import model
from carrier import compute
from localwave import bubble
from maxwell import G, geometry
from pathlib import Path
import numpy as np, sys, json


def derivatives(state, k):
    X, T = state[:2]
    v = X[T]
    B = geometry(X, T)[1]
    g = G @ B
    x = v.mean(1)

    def ev(t):
        r = np.einsum("nij,nj->ni", B, t - v[:, 0])
        L = np.c_[1 - r.sum(1), r]
        return np.array(
            [
                np.r_[z[0].ravel(), z[1].ravel()]
                for i in range(len(v))
                for z in [
                    bubble(
                        L[i : i + 1],
                        g[i : i + 1],
                        t[i : i + 1, None] - x[i : i + 1, None],
                        k[i : i + 1],
                    )
                ]
            ]
        )

    v0, d, H = bubble(np.full((1, 4), 0.25), g, np.zeros_like(x[:, None]), k, True)
    delta = 1e-6
    fd = np.stack([(ev(x + e) - ev(x - e)) / (2 * delta) for e in delta * np.eye(3)], axis=1)
    exact = np.concatenate((d[:, 0, :, None], H[:, 0]), axis=2)
    return float(np.linalg.norm(fd - exact) / np.linalg.norm(exact))


def run(root):
    results = []
    for n in ["granetTE", "granetTM", "derrick"]:
        f = model(n, "direct")
        for method in (["joint", "combined"] if n != "derrick" else ["joint"]):
            folder = Path(root) / n / method
            for j in [1, 6]:
                z = np.load(folder / f"step{j:02}.npz")
                state = tuple(z[k] for k in ("X", "T", "M", "P", "depth"))
                tags = z["label"]
                h, A, p, r, info = compute(state, f, tags, 12, method, False)
                rel = lambda a, b: float(np.linalg.norm(a - b) / np.linalg.norm(b))
                field = rel(info["field"], z["field"])
                adj = rel(info["adjoint"], z["adjoint"])
                err = float(abs(A - z["amp"]).max())
                assert max(err, field, adj) < 1e-7
                del h
                h, A, p, r, info = compute(state, f, tags, 15, method)
                high = float(abs(A - z["amp"]).max())
                jet = derivatives(state, z["kcell"])
                assert jet < 1e-6
                rec = dict(
                    case=n,
                    method=method,
                    step=j,
                    field=field,
                    adj=adj,
                    amp=err,
                    quad15=high,
                    derivative=jet,
                )
                print(rec)
                results.append(rec)
                del h
                Path(root, "audit.json").write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    run(sys.argv[1])
