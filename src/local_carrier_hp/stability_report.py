"""Open comparison data only after predeclared decisions and all paired experiments are sealed."""

from pathlib import Path
import numpy as np, csv, hashlib, json, sys
from stability import vec, rules


def save(path, rows):
    with path.open("w", newline="") as f:
        w = csv.DictWriter(
            f, fieldnames=list(dict.fromkeys(k for row in rows for k in row)), lineterminator="\n"
        )
        w.writeheader()
        w.writerows(rows)


def verify(path):
    for key, digest in json.loads((path / "seal.json").read_text()).items():
        assert hashlib.sha256((path / key).read_bytes()).hexdigest() == digest


def target(n, ref):
    if n == "derrick":
        return np.array([0.00251, 0.01938, 0.00087, 0.00692, 0.00299, 0.96447, 0.00290])
    return np.array([complex(z["Re"], z["Im"]) for z in ref[n]["320"]])


def export(y):
    return json.dumps(np.c_[y.real, y.imag].tolist(), separators=(",", ":"))


def report(root, out):
    root, out = Path(root), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    frozen = (root / "decision.json").read_bytes()
    assert hashlib.sha256(frozen).hexdigest() == (root / "decision.sha256").read_text()
    decisions = json.loads(frozen)
    assert len(decisions) == 5
    tests = sorted((root / "pairs").glob("*/*/*/seal.json"))
    assert len(tests) == 12
    for p in tests:
        verify(p.parent)
    extra = (root / "marginal.json").read_bytes()
    assert hashlib.sha256(extra).hexdigest() == (root / "marginal.sha256").read_text()
    supplements = json.loads(extra)
    assert len(supplements) == 12
    (out / "window.json").write_bytes((root / "window.json").read_bytes())
    ref = json.loads(Path("reference_641.json").read_text())
    summary = []
    history = []
    pairs = []
    samples = []
    for key, steps in decisions.items():
        n, m = key.split("/")
        answer = target(n, ref)
        err = {}
        dof = {}
        series = []
        for g in ["A", "B"]:
            d = root / g / n / m
            verify(d)
            arr = []
            for j, r in enumerate(json.loads((d / "log.json").read_text())):
                z = np.load(d / f"step{j:02}.npz")
                y = vec(z, n)
                arr.append(y)
                e = float(np.max(abs(y - answer)))
                err[g, j] = e
                dof[g, j] = r["ndof"]
                assert max(r["res"], r["dual"], abs(r["balance"]), r["trace"]) < 1e-7
                history.append(
                    dict(
                        case=n,
                        route=m,
                        mesh=g,
                        step=j,
                        tets=r["tets"],
                        ndof=r["ndof"],
                        peakMiB=r["peakMiB"],
                        res=r["res"],
                        dual=r["dual"],
                        trace=r["trace"],
                        balance=r["balance"],
                        obs=export(y),
                        error=e,
                    )
                )
            series.append(np.asarray(arr))
        tol = steps[0]["tol"]
        assert rules(*series, tol) == steps
        for rule in ["single", "both", "stable"]:
            stop = next((row["j"] for row in steps if row[rule]), None)
            i = 7 if stop is None else stop
            result = (
                "cap"
                if stop is None
                else (
                    "ok"
                    if (err["A", i] if rule == "single" else max(err["A", i], err["B", i])) <= tol
                    else "early"
                )
            )
            row = dict(
                case=n,
                route=m,
                rule=rule,
                result=result,
                step=i,
                tol=tol,
                A=err["A", i],
                B=err["B", i],
                cross=steps[i]["cross"],
                nA=dof["A", i],
                nB=dof["B", i],
            )
            summary.append(row)
            print(n, m, rule, result, i, *[round(row[k], 7) for k in ["A", "B", "cross"]])
    for p in tests:
        d = p.parent
        g, n, j = d.parts[-3:]
        answer = target(n, ref)
        errors = {}
        for r in json.loads((d / "log.json").read_text()):
            tag = r["method"]
            y = vec(np.load(d / (tag + ".npz")), n)
            e = float(np.max(abs(y - answer)))
            assert max(r["res"], r["dual"], abs(r["balance"]), r["trace"]) < 1e-7
            errors[tag] = e
            samples.append(dict(**r, obs=export(y), error=e))
        assert len(errors) == 5
        (v,) = [r for r in supplements if r["case"] == n and r["mesh"] == g and int(j) == r["step"]]
        comp = np.asarray(v.pop("obs"))
        y = comp[:, 0] + 1j * comp[:, 1]
        errors["hp192"] = float(np.max(abs(y - answer)))
        samples.append(dict(**v, obs=export(y), error=errors["hp192"]))
        pairs.append(dict(case=n, mesh=g, step=j, **errors))
        print(n, g, j, " ".join("%s %.7g" % (k, v) for k, v in errors.items()))
    for key, rows in [
        ("history", history),
        ("stops", summary),
        ("pairs", pairs),
        ("paired_raw", samples),
    ]:
        save(out / (key + ".csv"), rows)
    (out / "decision.json").write_bytes(frozen)
    (out / "decision.sha256").write_text(hashlib.sha256(frozen).hexdigest() + "  decision.json\n")


if __name__ == "__main__":
    report(*sys.argv[1:])
