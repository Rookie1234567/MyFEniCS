"""Two published geometries. All units consistent within each case. No reference data."""

import gmsh as gm
import numpy as np
from types import SimpleNamespace


def incident(name, extra=0):
    if name == "derrick":
        L = (1.5, 1.0)
        lam = 1.533
        theta, phi = 30, 45
        pol = "p"
        eps = 2.25
        m, n = 2 + extra, 2 + extra
    elif name in ("granetTE", "granetTM"):
        L = (1.0, 0.16)
        lam = 1.0
        theta, phi = 30, 0
        pol = "s" if name.endswith("TE") else "p"
        eps = -44.9757 + 2.9524j
        m, n = 5 + extra, 1 + extra
    else:
        raise ValueError(name)
    k = 2 * np.pi / lam
    t, a = np.deg2rad([theta, phi])
    d = np.array([np.cos(a), np.sin(a)])
    return SimpleNamespace(
        k=k,
        L=np.array(L),
        kt=k * np.sin(t) * d,
        inc=np.cos(t) * d if pol == "p" else np.array([-d[1], d[0]]),
        material=np.array([1, eps], complex),
        outer=(1, eps),
        bounds=(-m, m, -n, n),
        source=lambda x, M: np.zeros_like(x),
    )


def mesh(name, *, size=None):
    gm.initialize()
    gm.option.setNumber("General.Terminal", 0)
    gm.model.add(name)
    g = gm.model.occ
    L = incident(name).L
    if name == "derrick":
        # Four planar facets meeting at z=h above a full rectangular base.
        a, b = L
        p = [
            g.addPoint(*v)
            for v in [(0, 0, 0), (a, 0, 0), (a, b, 0), (0, b, 0), (a / 2, b / 2, 0.25)]
        ]
        base = [g.addLine(p[i], p[(i + 1) % 4]) for i in range(4)]
        up = [g.addLine(p[i], p[4]) for i in range(4)]
        f = lambda es: g.addPlaneSurface([g.addCurveLoop(es)])
        surf = [f(base)] + [f([base[i], up[(i + 1) % 4], -up[i]]) for i in range(4)]
        pyramid = g.addVolume([g.addSurfaceLoop(surf)])
        _, mp = g.fragment(
            [(3, g.addBox(0, 0, -0.26, a, b, 0.79))],
            [(3, g.addBox(0, 0, -0.26, a, b, 0.26)), (3, pyramid)],
        )
        h = 0.305
    else:
        b = L[1]
        _, mp = g.fragment(
            [(3, g.addBox(0, 0, -0.12, 1, b, 1.44))],
            [(3, g.addBox(0, 0, -0.12, 1, b, 0.12)), (3, g.addBox(0.25, 0, 0, 0.5, b, 1))],
        )
        h = 0.145
    if size is not None:
        h = float(size)
    g.synchronize()
    mat = set(mp[1] + mp[2])
    bbox = lambda j: np.array(gm.model.getBoundingBox(2, j)).reshape(2, 3)
    for axis, length in enumerate(L):
        src = [i for d, i in gm.model.getEntities(2) if np.max(abs(bbox(i)[:, axis])) < 1e-6]
        shift = np.eye(3)[axis] * length
        affine = np.eye(4)
        affine[:3, 3] = shift
        for i in src:
            (j,) = [
                j
                for d, j in gm.model.getEntities(2)
                if np.max(abs(bbox(j) - bbox(i) - shift)) < 1e-6
            ]
            gm.model.mesh.setPeriodic(2, [j], [i], affine.ravel().tolist())
    gm.option.setNumber("Mesh.MeshSizeMax", h)
    gm.option.setNumber("Mesh.MeshSizeMin", h)
    gm.model.mesh.generate(3)
    ids, xyz, _ = gm.model.mesh.getNodes()
    lookup = np.zeros(ids.max().item() + 1, int)
    lookup[ids] = np.arange(len(ids))
    T = []
    M = []
    for d, j in gm.model.getEntities(3):
        e = lookup[gm.model.mesh.getElementsByType(4, j)[1]].reshape(-1, 4)
        T.extend(e)
        M.extend([int((d, j) in mat)] * len(e))
    gm.finalize()
    return xyz.reshape(-1, 3), np.array(T), np.array(M)


if __name__ == "__main__":
    for name in ("derrick", "granetTE"):
        X, T, M = mesh(name)
        print(
            name,
            X.shape,
            T.shape,
            np.bincount(M, weights=abs(np.linalg.det(X[T[:, 1:]] - X[T[:, :1]])) / 6),
        )
        np.savez(name + ".npz", X=X, T=T, M=M)
