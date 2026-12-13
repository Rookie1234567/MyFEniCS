import numpy as np, json, sys, csv, hashlib
from pathlib import Path


def report(folder):
    ref = json.load(open("reference_641.json"))
    rows = []
    for root in sorted(Path(folder).glob("*/*/seal.json")):
        d = root.parent
        name = d.parent.name
        for k, v in json.loads(root.read_text()).items():
            assert hashlib.sha256((d / k).read_bytes()).hexdigest() == v
        elapsed = 0
        for r in json.loads((d / "log.json").read_text()):
            elapsed += r["elapsed"]
            z = np.load(d / f"step{r['step']:02}.npz")
            ix = {tuple(m): i for i, m in enumerate(z["mn"])}
            if name == "derrick":
                R, T = z["power"]
                a = np.r_[
                    R[[ix[-1, 0], ix[0, 0]]],
                    T[[ix[m] for m in ((-1, -1), (0, -1), (-1, 0), (0, 0), (1, 0))]],
                ]
                err = np.abs(a - [0.00251, 0.01938, 0.00087, 0.00692, 0.00299, 0.96447, 0.00290])
            else:
                amp = z["amp"][0, [ix[0, 0], ix[-1, 0]]]
                amp = amp[:, 1] if name.endswith("TE") else amp[:, 0] / np.cos(np.pi / 6)
                err = np.abs(amp - [complex(v["Re"], v["Im"]) for v in ref[name]["320"]])
                r.update(e0=err[0], em=err[1])
            assert r["res"] < 1e-7 and abs(r["balance"]) < 1e-7 and r["trace"] < 1e-7
            rows.append(dict(case=name, method=d.name, seconds=elapsed, error=max(err), **r))
            print(
                name,
                d.name,
                r["step"],
                r["ndof"],
                r.get("active", "-"),
                round(r["peakMiB"], 1),
                round(elapsed, 2),
                "%.6g" % max(err),
                ("%.6g %.6g" % tuple(err)) if len(err) == 2 else "",
            )
    with open(Path(folder) / "scores.csv", "w") as out:
        w = csv.DictWriter(out, fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    report(sys.argv[1])
