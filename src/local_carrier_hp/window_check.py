"""Re-solve on the same A mesh with two more orders on each side of each DtN window."""

from pathlib import Path
import json, hashlib, sys, numpy as np
from cases import model
from ports import scatter
from carrier import compute
from stability import vec


def audit(root):
    root = Path(root)
    blob = (root / "decision.json").read_bytes()
    assert hashlib.sha256(blob).hexdigest() == (root / "decision.sha256").read_text()
    rows = []
    for key, steps in json.loads(blob).items():
        name, route = key.split("/")
        j = next((s["j"] for s in steps if s["stable"]), 7)
        f = model(name, "direct")
        a, b, c, d = f.bounds
        f.bounds = (a - 2, b + 2, c - 2, d + 2)
        z = np.load(root / "A" / name / route / f"step{j:02}.npz")
        state = tuple(z[k] for k in ["X", "T", "M", "P", "depth"])
        if route == "hp":
            h = scatter(*state[:4], f, degree=20)
            amp = np.stack([v[3] for v in h.portdata])
            power = np.asarray(h.eff)
            res, trace, balance = h.res, h.trace, h.balance
        else:
            h, amp, power, r, _ = compute(state, f, None, 12, "skin")
            res, trace, balance = r["res"], r["trace"], r["balance"]
        assert max(res, trace, abs(balance)) < 1e-7
        y = vec(dict(mn=h.mn, amp=amp, power=power), name)
        change = float(np.max(abs(y - vec(z, name))))
        result = dict(
            case=name,
            route=route,
            step=j,
            original_modes=len(z["mn"]),
            expanded_modes=len(h.mn),
            change=change,
            tol=steps[j]["tol"],
            res=res,
            balance=balance,
            trace=trace,
            obs=np.c_[y.real, y.imag].tolist(),
        )
        print(key, j, change)
        rows.append(result)
        del h
    (root / "window.json").write_text(json.dumps(rows, indent=2))


if __name__ == "__main__":
    audit(sys.argv[1])
