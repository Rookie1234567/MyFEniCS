from literature import incident
from periodic import orient
import numpy as np
from pathlib import Path


def model(name, mode):
    f = incident(name)
    f.carrier = {
        "direct": np.zeros(3),
        "xy": np.r_[f.kt, 0.0],
        "xyz": np.r_[f.kt, -np.sqrt(f.k**2 - np.dot(f.kt, f.kt))],
    }[mode]
    return f


def start(name, order=1):
    m = np.load(Path(__file__).with_name("derrick.npz" if name == "derrick" else "granetTE.npz"))
    X, T = orient(m["X"], m["T"])
    return X, T, m["M"], np.full(len(T), order), np.zeros(len(T), int)
