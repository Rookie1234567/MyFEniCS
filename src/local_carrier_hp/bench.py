"""Fresh process per route. No reference files are read here."""

from cases import model, start
from policy import propose, count
from ports import scatter
from pathlib import Path
import numpy as np, json, sys, resource, time, hashlib, gc

budgets = [2800, 4800, 6800, 9000, 11500, 14000]


def run(name, method, folder, nstep=6, degree=12, *, initial=start, caps=budgets):
    root = Path(folder) / name / method
    root.mkdir(parents=True)
    if method not in ("p1", "p2", "p3", "hp", "joint", "combined", "skin"):
        raise ValueError(method)
    if not 0 <= int(nstep) <= len(caps):
        raise ValueError(nstep)
    uni = method.startswith("p")
    state = initial(name, int(method[1]) if uni else 1)
    f = model(name, "direct")
    logs = []
    limits = [] if uni else caps[: int(nstep)]
    extra = None
    for j, limit in enumerate(limits + [None]):
        t0 = time.monotonic()
        X, T, M, P, d = state
        details = {}
        if uni or method == "hp":
            h = scatter(X, T, M, P, f, dual=not uni, degree=20)
            amp = np.stack([p[3] for p in h.portdata])
            power = np.array(h.eff)
            r = dict(
                ndof=h.ndof,
                res=h.res,
                dual=getattr(h, "dual_res", None),
                balance=h.balance,
                trace=h.trace,
            )
        else:
            from carrier import compute, decide

            h, amp, power, r, details = compute(state, f, extra, int(degree), method)
        if j:
            assert r["ndof"] == expect and expect <= limits[j - 1]
        code = np.zeros(len(T), int)
        if limit:
            if method == "hp":
                new, code, _, expect = propose(state, h, f, limit, True, True)
            else:
                new, code, expect, extra = decide(state, h, f, limit, method, details)
            r.update(expected=expect, split=int(sum(code == 2)), promote=int(sum(code == 1)))
        vol = np.bincount(M, weights=h.W / 6)
        if not j:
            initial = vol
        assert np.allclose(initial, vol, rtol=1e-11, atol=1e-11)
        np.savez_compressed(
            root / f"step{j:02}.npz",
            X=X,
            T=T,
            M=M,
            P=P,
            depth=d,
            amp=amp,
            power=power,
            mn=h.mn,
            action=code,
            indicator=h.ind,
            **details,
        )
        r.update(
            step=j,
            tets=len(T),
            p_counts=np.bincount(P, minlength=4)[1:].tolist(),
            original=int(sum(d == 0)),
            depth=int(max(d)),
            elapsed=time.monotonic() - t0,
            peakMiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
        )
        logs.append(r)
        (root / "log.json").write_text(json.dumps(logs, indent=2))
        print(name, method, j, r["ndof"], len(T), round(r["peakMiB"], 1), round(r["elapsed"], 2))
        if limit:
            state = new
        del h
        gc.collect()
    (root / "seal.json").write_text(
        json.dumps(
            {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in root.iterdir()}, indent=2
        )
    )


if __name__ == "__main__":
    run(*sys.argv[1:])
