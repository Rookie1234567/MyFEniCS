"""Independent scalar TE Fourier modal check of Fig. 5.4. Lengths in microns."""

import numpy as np
import scipy.linalg as la


def te(N, complex_amplitudes=False):
    eps = -44.9757 + 2.9524j
    m = np.arange(-N, N + 1)
    n = len(m)
    G = m[:, None] - m
    Q = np.eye(n) + 0.5 * (eps - 1) * np.sinc(G / 2) * (-1.0) ** G
    kx = m + np.sin(np.pi / 6)
    w, V = la.eig(Q - np.diag(kx**2))
    kz = np.sqrt(w)
    kz[kz.imag < 0] *= -1
    H = V * kz
    F = np.exp(2j * np.pi * kz)
    a = np.sqrt(1 - kx**2 + 0j)
    b = np.sqrt(eps - kx**2)
    # Eliminate reflected/transmitted waves by matching Ey and normal derivative
    top = a[:, None] * V
    bot = b[:, None] * V
    rhs = 2 * a * (m == 0)
    c = la.solve(
        np.block([[top + H, (top - H) * F], [(bot - H) * F, bot + H]]), np.r_[rhs, 0 * rhs]
    )
    r = V @ (c[:n] + F * c[n:]) - (m == 0)
    if complex_amplitudes:
        # Fourier amplitudes at the groove top (H_y in TM, E_y in TE).
        return np.array([r[N], r[N - 1]])
    return {str(j): float(abs(r[N + j]) ** 2 * a[N + j].real / a[N].real) for j in (-1, 0)}


if __name__ == "__main__":
    import json

    print(json.dumps({i: te(i) for i in (10, 20, 40, 80, 160, 240)}, indent=2))
