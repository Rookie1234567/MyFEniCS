# Gate-CD at 0.7135227949132827 nm with a layered FFT background

The 10 × 128 × 32 p6 mesh has 26,634,240 complex electric-field coefficients. The layered preconditioner uses one horizontal mean permittivity per physical z slab. The target volume, 272 polarized port channels and incident RHS match the previous uniform-background run.

## Equal-time residuals

| Milestone | Layered | Uniform at same step | Uniform at equal GMRES time | Uniform at equal total time |
|---|---:|---:|---:|---:|
| Step 5 | 0.18097555 | 0.29466038 | 0.09300–0.09358 | 0.07579–0.08244 |
| Step 10 | 0.01923740 | 0.13295779 | 0.06804–0.06856 | 0.06566–0.06671 |

These are Arnoldi estimates on the incident RHS scale. The layered case had spent 3,618.59 s in GMRES and 5,139.60 s including preparation at step 10. Each old-time range uses the observations bracketing the matching elapsed time. The first physical-field checkpoint independently reproduced the first estimate of 0.61002068. The full incident background residual was 7.32e−12 and the independent target action defect was 2.15e−12.

[Layered step timings and same-time comparisons](outcomes/records/gate_cd_layered_observed_steps.json) · [Uniform timestamped observations](outcomes/records/gate_cd_z10_uniform_observed_steps.json)

## Physical mechanism to test

For incidence along +y at 0.9° grazing, the two signed x sidebands (+1,0) and (−1,0) propagate in air at grazing angles of approximately 0.376°. In the earlier 13.5 nm Gate-CD comparison with model azimuth 84°, both orders decayed in air. At the short wavelength the silicon real-permittivity planar critical-angle estimate is 0.9013°. The actual target retains the complex indices and absorption.

The continuous material spectrum provides a separate diagnostic. The x first-order pair accounts for about 65.94% of the squared coefficient difference remaining after slab averaging. The second pair contributes 16.30%. The first physical iterate places 41.42% of its residual energy in the first x sideband pair. These measurements motivate a three-sector correction test on that saved field. Their scope is limited to the coefficient distribution and the measured iterate.

[Material spectrum and planar dispersion](outcomes/records/gate_cd_shortwave_lateral_harmonics.json) · [Previous uniform solve](response_v10.md)

## Supervised terminal result

The 7,200 s limit ended the run at step 15, with a final Arnoldi estimate of 0.003227687234. Supervision through cleanup and hashing cost 7,247.353 s. Peak cgroup usage was 256,717,225,984 B, peak sampled process-tree RSS was 254,882,357,248 B, task swap was zero, and cleanup found no surviving descendants. Only step 1 has a saved independent physical iterate. There is no qualified R/T result for this run.

[Terminal resource and numerical receipt](outcomes/records/gate_cd_layered_end.json)
