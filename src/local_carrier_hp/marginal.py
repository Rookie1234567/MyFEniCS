"""Allocate up to the 192 paired coefficients to ordinary local hp on the same starting grids."""

import json, sys, gc, hashlib
from pathlib import Path
import numpy as np
from cases import model
from policy import propose
from ports import scatter
from stability import vec


def study(root):
    root = Path(root)
    rows = []
    for d in sorted(
        (root / g / n / "hp") for n in ("granetTE", "granetTM", "derrick") for g in ("A", "B")
    ):
        g, n = d.parts[-3:-1]
        f = model(n, "direct")
        for j in [2, 5]:
            z = np.load(d / f"step{j:02}.npz")
            state = tuple(z[k] for k in ("X", "T", "M", "P", "depth"))
            h = scatter(*state[:4], f, degree=20, dual=True)
            assert np.max(abs(np.stack([v[3] for v in h.portdata]) - z["amp"])) < 1e-7
            cap = h.ndof + 192
            new, code, _, expected = propose(state, h, f, cap, True, True)
            assert h.ndof < expected <= cap
            del h
            h = scatter(*new[:4], f, degree=20, dual=True)
            assert h.ndof == expected
            y = vec(dict(amp=np.stack([v[3] for v in h.portdata]), mn=h.mn, power=h.eff), n)
            rows.append(
                dict(
                    case=n,
                    mesh=g,
                    step=j,
                    method="hp192",
                    ndof=h.ndof,
                    add=h.ndof - cap + 192,
                    split=int(sum(code == 2)),
                    promote=int(sum(code == 1)),
                    res=h.res,
                    dual=h.dual_res,
                    trace=h.trace,
                    balance=h.balance,
                    obs=np.c_[y.real, y.imag].tolist(),
                )
            )
            print(n, g, j, h.ndof, rows[-1]["add"])
            del h
            gc.collect()
    dest = root / "marginal.json"
    dest.write_text(json.dumps(rows, indent=2))
    (root / "marginal.sha256").write_text(hashlib.sha256(dest.read_bytes()).hexdigest())


if __name__ == "__main__":
    study(sys.argv[1])
