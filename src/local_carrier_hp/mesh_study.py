"""Mesh sensitivity. No reference reading. Same geometry and material law in both runs."""

from pathlib import Path
import numpy as np
from cases import start
from periodic import orient
import bench, literature, sys


def remesh(name, order=1):
    nominal = 0.28 if name == "derrick" else 0.128
    X, T, M = literature.mesh(name, size=nominal)
    X, T = orient(X, T)
    return X, T, M, np.full(len(T), order), np.zeros(len(T), int)


if __name__ == "__main__":
    name, method, root, mesh = sys.argv[1:]
    initial = {"A": start, "B": remesh}[mesh]
    bench.run(name, method, Path(root) / mesh, 7, initial=initial, caps=bench.budgets + [16700])
