# Gate-CD specular reflectance at 13.5 nm

RCWA gives **R00 = 0.89726774** on the same 50 nm square unit cell, 39 staircased material layers, material indices, silicon substrate and S-polarized illumination (0.9 degree grazing, 84 degree azimuth) as the two FEM solves. On the saved direct field the DtN boundary readout is 0.89762196 and the volume-polarization readout is 0.89138238. Their signed discrepancies from RCWA are +0.03542 and -0.58854 percentage points. The absolute discrepancy is 16.6 times smaller for the DtN boundary readout.

| Positive/negative order limits (x,y) | RCWA R00 (both outgoing polarizations) |
|---|---:|
| (2,2) | 0.89724475 |
| (4,4) | 0.89725173 |
| (6,6) | 0.89726699 |
| (7,6) | 0.89726901 |
| (6,7) | 0.89726569 |
| (7,7) | 0.89726774 |

The project TORCWA scattering solver used complex128 on one CPU thread. The comparison run used the Fourier integral over each rectangular material pixel. At (7,7) the vendor's original raster Fourier coefficients gave 0.89726795, a difference of 2.14e-7. A uniform air/Si control reproduced analytical Fresnel power to 1.35e-13. The two last paired increments met the prespecified absolute tolerance of 2e-5, and increasing x or y independently confirmed stability. The last joint change from (6,6) to (7,7) was 7.52e-7. These are observed cutoff changes. They establish the ranking for this order and incidence, without an extrapolation to infinite cutoff or other orders.

The run bundle contains the material/geometry and solver hashes, signed amplitude components, wall time and resource measurements. The original neighboring RCWA project was read only. Both FEM fields were reused. The convergence run including the raster cross-check took 745.2 s, with 4.22 decimal GB sampled peak cgroup memory. [Raw results and alignment](outcomes/records/gate_cd_13p5_rcwa_convergence.json).
