# Independent 0.7 nm vector benchmark for FFT–Schur GMRES and reciprocal readout

This benchmark is a new small physical control, not the prior tapered
19-million-DOF geometry and not a real standard sample. The periods are
2.1 and 2.35 nm, the total height is 0.56 nm, the internal interface is
z=0.245 nm, and the incident condition is 20° grazing at azimuth 65°,
p input. The two slabs have different real periodic lateral profiles
(including x, y, and two distinct diagonal harmonics) multiplied by
0.025+0.0004i. The exterior is air / Si, and all phase references are
shared. Neither slab profile is a constant multiple of the other.

## Independent closure
The reference is vector Fourier matching in E_x,E_y,H_x,H_y using an
independent first-order Maxwell system, layer-centered matrix exponentials,
and simultaneous interface and radiation boundary conditions. The reference
passes a zero-contrast Fresnel and zero-other-orders test to <2.7e-16
absolute and changing the reference Fourier truncation from M=6 to 7
changes the five signed s/p order vectors by <=9.17e-13 relative. M is the
index halfwidth on both axes. The separate FEM DtN truncation M=6 to 8 on
the 94,608-DOF mesh moved the tested trace and reciprocal amplitudes by
<=4.99e-6 and <=4.50e-6 relative, respectively. This truncation check is
specific to that mesh, not every FEM variant.

At p=3, 141,570 unknowns, directly against the independent reference,
the relative reflected complex s/p vector error for (-2,-2), reference
power 6.9154e-12, is 4.208e-5 by original trace and 1.298e-6 by reciprocal
volume readout. For (0,-4), reference power 1.9642e-19, those errors are
1.182e-3 and 8.061e-5. The largest over the ten checked vectors (five R,
five T) is 1.182e-3 vs 9.919e-5. At p=4, 231,264 unknowns, it is
6.405e-5 vs 3.496e-6, but this larger-p test is not a matched elapsed-time
or memory comparison. At very coarse p=2, the same method still fails to
resolve the weakest order (relative R errors 20.1 and 10.6, respectively).
The readout is not claimed to repair an under-resolved full field.

## Matched cold-start iteration / factorization comparison
Exactly the same 94,608-DOF uniform z mesh, true operator, RHS, material,
ports, restart=12, GMRES tolerance and zero initial guess. Measured as
three separate processes using one BLAS thread, no fallback in any run.

| Right PC inverse | Iterations | true relative residual | factor payload MiB | peak RSS MiB | setup s | elapsed s |
| --- | ---:| ---:| ---:| ---:| ---:| ---:|
| direct banded background sectors | 7 | 2.45e-14 | 426.22 | 512.66 | 3.17 | 4.17 |
| one-level axial static condensation | 7 | 1.85e-14 | 45.08 | 134.45 | 0.80 | 1.59 |
| two-level axial/chunk static condensation | 7 | 1.77e-14 | 41.30 | 133.66 | 1.01 | 1.69 |

Maximum absolute difference of any saved original complex s/p component
across the variants is 6.13e-15 vs banded. Two levels use 8.4% less factor
payload than one here, but second level was slightly slower in this one
small observation. On the earlier 11.535-million-DOF identical-grid test,
second level reduced peak RSS about 5.26 to 3.29 GiB. Do not claim that
second level always improves time or amount of memory saved. The two scalar
stress scales 5× and 12× (with the background recomputed according to the
same rule) require 11 and 17 outer steps, compared with 7 at base contrast;
all have true residual <=2.33e-14 and no fallback. This only tests the linear
solver on the same small mesh, not scattering accuracy at stronger contrast.

## Reproduction
Use one BLAS thread. Run smooth3d_reference07.py, then smooth3d_fem07.py
with args `2 6 7 3`, `3 8 9 4`, `3 11 13 6`, or `4 9 11 6`.
Matched uniform benchmark args are `3 8 9 8 6 {band|axial_local|axial_chunk} uniform`.
After generating the corresponding receipts run smooth3d_control07.py
and smooth3d_pc_stress07.py. Broad claim limited to this smooth independent
benchmark and prior pilot. The preconditioner relies on lateral lattice
invariance of the approximate structured background; the arbitrary
tetrahedral version is not obtained by simply adding an FFT.
