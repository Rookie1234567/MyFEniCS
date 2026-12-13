"""Secondary, retrospective sensitivity check. Does not change the primary rules."""

import numpy as np, csv, sys, json
from pathlib import Path
from stability import rules
from stability_report import save


def sweep(root):
    root = Path(root)
    with (root / "history.csv").open() as src:
        rows = list(csv.DictReader(src))
    trials = []
    for n, m in sorted({(v["case"], v["route"]) for v in rows}):

        def data(g):
            rs = sorted(
                [v for v in rows if (v["case"], v["route"], v["mesh"]) == (n, m, g)],
                key=lambda v: int(v["step"]),
            )
            a = np.array([json.loads(r["obs"]) for r in rs])
            return a[:, :, 0] + 1j * a[:, :, 1], np.array([float(r["error"]) for r in rs])

        x, a = data("A")
        y, b = data("B")
        for ratio in [0.25, 0.5, 1.0, 2.0]:
            tol = ratio * (0.0003 if n == "derrick" else 0.01)
            decisions = rules(x, y, tol)
            for rule in ("single", "both", "stable"):
                j = next((v["j"] for v in decisions if v[rule]), None)
                result = (
                    "cap"
                    if j == None
                    else "ok" if (a[j] if rule == "single" else max(a[j], b[j])) <= tol else "early"
                )
                trials.append(
                    dict(case=n, route=m, rule=rule, ratio=ratio, tol=tol, step=j, result=result)
                )
    save(root / "sweep.csv", trials)
    from collections import Counter

    for rule in ["single", "both", "stable"]:
        print(rule, Counter(t["result"] for t in trials if t["rule"] == rule))
        for t in trials:
            if t["result"] == "early" and t["rule"] == rule:
                print(t)


if __name__ == "__main__":
    sweep(sys.argv[1])
