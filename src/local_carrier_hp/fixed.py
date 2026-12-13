"""Each cell makes its own choice on a fixed uniform P2 space."""

from cases import model, start
from carrier import compute
import numpy as np, sys, json, resource, hashlib, time
from pathlib import Path


def run(name, folder):
    f = model(name, "direct")
    state = start(name, 2)
    X, T, M, P, d = state
    lab = None
    for method in ["base", "zero", "incident", "local", "reselect"]:
        t0 = time.monotonic()
        if method == "zero":
            lab = chosen
        elif method == "incident":
            ki = np.r_[f.kt, -np.sqrt(f.k**2 - f.kt @ f.kt)] / f.k
            j = np.argmin(np.linalg.norm(ki - rays, axis=1))
            assert np.linalg.norm(rays[j] - ki) < 1e-8
            lab = np.full(len(T), j)
        elif method == "local":
            lab = chosen
        elif method == "reselect":
            lab = second
        h, amp, power, r, details = compute(state, f, lab, 12, method)
        if method == "base":
            chosen = h.best.copy()
            rays = h.rays[:-1]
        if method == "local":
            second = h.best.copy()
        out = Path(folder) / name / method
        out.mkdir(parents=True)
        np.savez_compressed(
            out / "step00.npz",
            X=X,
            T=T,
            M=M,
            P=P,
            depth=d,
            amp=amp,
            power=power,
            mn=h.mn,
            **details
        )
        r.update(
            step=0,
            elapsed=time.monotonic() - t0,
            tets=len(T),
            peakMiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
        )
        if method == "reselect":
            r["changed"] = int((lab != chosen).sum())
        (out / "log.json").write_text(json.dumps([r], indent=2))
        (out / "seal.json").write_text(
            json.dumps({p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in out.iterdir()})
        )
        print(name, method, r["ndof"], r["active"], r["distinct"], r.get("changed", ""))
        del h


if __name__ == "__main__":
    run(*sys.argv[1:])
