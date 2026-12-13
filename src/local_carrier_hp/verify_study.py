"""Check the compact Git evidence independently from the raw run directories."""

import numpy as np, json, csv, hashlib, sys
from pathlib import Path
from stability import rules
from stability_report import target


def check(root):
    root = Path(root)

    def read(name):
        with (root / (name + ".csv")).open() as f:
            return list(csv.DictReader(f))

    def obs(r):
        z = np.asarray(json.loads(r["obs"]))
        return z[:, 0] + 1j * z[:, 1]

    ref = json.loads(Path(__file__).with_name("reference_641.json").read_text())

    def checkrow(r):
        actual = np.max(abs(obs(r) - target(r["case"], ref)))
        assert abs(actual - float(r["error"])) < 1e-12
        assert max(abs(float(r[k])) for k in ("res", "dual", "balance", "trace")) < 1e-7

    hist = read("history")
    samples = read("paired_raw")
    stops = read("stops")
    pairs = read("pairs")
    assert [len(x) for x in [hist, samples, stops, pairs]] == [80, 72, 15, 12]
    for r in hist + samples:
        checkrow(r)
    frozen = (root / "decision.json").read_bytes()
    assert hashlib.sha256(frozen).hexdigest() == (root / "decision.sha256").read_text().split()[0]
    decisions = json.loads(frozen)
    assert len(decisions) == 5
    for key, steps in decisions.items():
        name, route = key.split("/")

        def bymesh(g):
            rows = [r for r in hist if r["mesh"] == g and r["route"] == route and r["case"] == name]
            assert [int(r["step"]) for r in rows] == list(range(8))
            return np.array([obs(r) for r in rows])

        x, y = bymesh("A"), bymesh("B")
        tol = 3.0e-4 if name == "derrick" else 0.01
        expected = rules(x, y, tol)
        ans = target(name, ref)
        for s, t in zip(steps, expected, strict=True):
            for k, v in t.items():
                if isinstance(v, float):
                    assert abs(s[k] - v) < 1.0e-12
                else:
                    assert s[k] == v
        for rule in ("single", "both", "stable"):
            (row,) = [
                s for s in stops if s["rule"] == rule and s["case"] == name and s["route"] == route
            ]
            j = next((t["j"] for t in expected if t[rule]), None)
            i = 7 if j is None else j
            a = max(abs(x[i] - ans))
            b = max(abs(y[i] - ans))
            status = (
                "cap"
                if j is None
                else "ok" if (a if rule == "single" else max(a, b)) <= tol else "early"
            )
            assert int(row["step"]) == i and row["result"] == status
            assert abs(float(row["A"]) - a) < 1e-12 and abs(float(row["B"]) - b) < 1e-12
    for row in pairs:
        test = [r for r in samples if all(r[k] == row[k] for k in ("case", "mesh", "step"))]
        assert len(test) == 6
        (base,) = [r for r in test if r["method"] == "base"]
        for r in test:
            assert abs(float(row[r["method"]]) - float(r["error"])) < 1e-12
            if r["method"] == "hp192":
                assert (
                    int(r["ndof"]) - int(base["ndof"]) == int(r["add"]) and 0 < int(r["add"]) <= 192
                )
            else:
                assert int(r["ndof"]) == int(base["ndof"]) + (0 if r is base else 192)
            for k in ["high", "full"]:
                if r.get(k):
                    assert float(r[k]) < 1e-7
    wins = json.loads((root / "window.json").read_text())
    assert len(wins) == 5
    for row in wins:
        (r,) = [
            z
            for z in hist
            if z["case"] == row["case"]
            and z["route"] == row["route"]
            and z["mesh"] == "A"
            and int(z["step"]) == row["step"]
        ]
        v = np.array(row["obs"])
        assert abs(np.max(abs(v[:, 0] + 1j * v[:, 1] - obs(r))) - row["change"]) < 1e-12
    print("PASS: 80 mesh states, 15 stopping decisions, 72 paired controls, 5 DtN window checks")


if __name__ == "__main__":
    check(sys.argv[1])
