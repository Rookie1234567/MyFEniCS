"""Independent scalar Fourier modal comparison, top port read from initial geometry."""

import numpy as np, json, sys
from pathlib import Path
from fourier import te
from tm import tm


def ref(polarization, n):
    # kx/k0=+/-0.5 for m=0,-1. Both are reflected at the Littrow angle.
    # TM incident and reflected tangential E_x have opposite signs at fixed H_y.
    r = te(n, True) if polarization == "TE" else -tm(n, True)
    mesh = np.load(Path(__file__).with_name("granetTE.npz"))
    X = mesh["X"]
    ztop = X[:, 2].max()
    zrelief = X[mesh["T"][mesh["M"] == 1], 2].max()
    assert np.allclose([ztop, zrelief], [1.32, 1.0])
    e = r * np.exp(2j * 2 * np.pi * np.cos(np.pi / 6) * (ztop - zrelief))
    return [dict(Re=v.real, Im=v.imag, power=abs(v) ** 2) for v in e]


if __name__ == "__main__":
    print(
        json.dumps(
            {"granet" + p: {n: ref(p, n) for n in (80, 160, 240, 320)} for p in ("TE", "TM")},
            indent=2,
        )
    )
