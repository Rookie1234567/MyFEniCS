"""Reference-free replay of simultaneous stopping rules. Only past and present are used."""

import numpy as np, json, sys, hashlib
from pathlib import Path


def vec(z, name):
    ix = {tuple(m): i for i, m in enumerate(z["mn"])}
    top = [ix[0, 0], ix[-1, 0]]
    if name == "derrick":
        r, t = z["power"]
        return np.r_[r[top[::-1]], t[[ix[m] for m in ((-1, -1), (0, -1), (-1, 0), (0, 0), (1, 0))]]]
    amp = z["amp"][0, top]
    return amp[:, 1] if name.endswith("TE") else amp[:, 0] / np.cos(np.pi / 6)


def rules(x, y, tol):
    m = lambda a: float(np.max(np.abs(a)))
    rows = []
    for j in range(len(x)):
        cross = m(x[j] - y[j])
        a = m(x[j] - x[j - 1]) if j else None
        b = m(y[j] - y[j - 1]) if j else None
        single = j > 0 and a < tol
        both = single and b < tol and cross < tol
        rows.append(
            dict(
                j=j,
                tol=tol,
                cross=cross,
                a=a,
                b=b,
                single=single,
                both=both,
                stable=j >= 2 and both and rows[-1]["both"],
            )
        )
    return rows


def decide(root):
    root = Path(root)
    out = {}
    for dr in sorted((root / "A").glob("*/*/seal.json")):
        n, m = dr.parts[-3:-1]
        series = []
        for g in ["A", "B"]:
            d = root / g / n / m
            for key, v in json.loads((d / "seal.json").read_text()).items():
                assert hashlib.sha256((d / key).read_bytes()).hexdigest() == v
            series.append(np.array([vec(np.load(d / f"step{j:02}.npz"), n) for j in range(8)]))
        out[n + "/" + m] = rules(*series, 3e-4 if n == "derrick" else 0.01)
    assert len(out) == 5
    (root / "decision.json").write_text(json.dumps(out, indent=2))
    (root / "decision.sha256").write_text(
        hashlib.sha256((root / "decision.json").read_bytes()).hexdigest()
    )


if __name__ == "__main__":
    decide(sys.argv[1])
