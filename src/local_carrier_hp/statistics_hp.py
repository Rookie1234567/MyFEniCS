"""Read-only assessment after both runs are finished."""

from pathlib import Path
import json, numpy as np, csv, sys


def summarize(root):
    root = Path(root)

    def read(dr):
        return list(csv.DictReader((root / dr / "scores.csv").open()))

    main = read("main")
    out = []
    for n in ["granetTE", "granetTM"]:
        ref = next(float(x["error"]) for x in main if x["case"] == n and x["method"] == "p3")
        for m in ["p3", "hp", "joint"]:
            tests = (
                ["repeat/a", "repeat/b", "repeat/c"]
                if m != "joint"
                else ["opt", "joint_repeat/b", "joint_repeat/c"]
            )
            run = [x for x in main if x["method"] == m and x["case"] == n]
            j = next(i for i in range(len(run)) if all(float(x["error"]) <= ref for x in run[i:]))

            def row(dr):
                r = next(
                    x
                    for x in read(dr)
                    if x["method"] == m and x["case"] == n and int(x["step"]) == j
                )
                assert (
                    abs(float(r["error"]) - float(run[j]["error"])) < 1e-8
                    and r["ndof"] == run[j]["ndof"]
                )
                for i in range(j + 1):
                    path = Path(n) / m / f"step{i:02}.npz"
                    with np.load(root / dr / path) as a, np.load(root / "main" / path) as b:
                        for key in ["T", "M", "P", "depth", "X"] + (
                            ["label"] if m == "joint" else []
                        ):
                            assert np.array_equal(a[key], b[key])
                        assert np.max(abs(a["amp"] - b["amp"])) < 1e-7
                return r

            reps = [row(dr) for dr in tests]
            rss = [float(x["peakMiB"]) for x in reps]
            t = [float(x["seconds"]) for x in reps]
            out.append(
                dict(
                    case=n,
                    method=m,
                    step=j,
                    ndof=int(run[j]["ndof"]),
                    error=float(run[j]["error"]),
                    MiB=rss,
                    medianMiB=float(np.median(rss)),
                    median_s=float(np.median(t)),
                )
            )
    print(json.dumps(out, indent=2))
    (root / "memory.json").write_text(json.dumps(out, indent=2))


if __name__ == "__main__":
    summarize(sys.argv[1])
