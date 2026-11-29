# Gate-CD at 13.5 nm

The independent static-condensed direct solve and the right-preconditioned FFT background GMRES solve both passed their original residual and energy checks. The two accepted sources use the same discrete geometry, operators, ports and byte-identical incident RHS. A saved-field reciprocity diagnostic identifies a separate uncertainty in the specular reflectance.

| Successful case | Direct | FFT background GMRES |
|---|---:|---:|
| Original relative residual, independently recalculated | 7.7546e-12 | 2.3172e-9 |
| Reflectance, top face | 0.8976266672790582 | 0.897626667226643 |
| Transmittance, bottom face | 2.5878419156e-6 | 2.5878418728e-6 |
| Volume absorption | 0.102370744879 | 0.102370744751 |
| R+T+A-1 | -9.64e-14 | -1.80e-10 |
| Wall seconds through cleanup and artifact hashing | 940.862 | 651.503 |
| Peak sampled cgroup usage, decimal GB | 34.085 | 3.494 |
| Peak sampled process-tree RSS, decimal GB | 34.024 | 3.488 |
| Observed task swap, bytes | 0 | 0 |

The successful FFT run saved 289.36 s and 30.59 GB of sampled peak cgroup memory. GMRES took 38 iterations and 557.26 s. The direct run assembled 210,448 augmented rows and 176,710,003 stored entries in 91.36 s. The factor preparation and probe cost 824.01 s, including 754.31 s of numeric factorization. The incident RHS solve took 9.20 s. An earlier direct attempt stopped at the relocated compiler configuration before symbolic factorization and cost another 118.16 s. The retry supplied the qualified PETSc compiler and sysroot before assembly. Both runs and the failed attempt remain in the [run evidence](outcomes/records/gate_cd_13p5_runs_compact.json).

## Geometry and optical inputs

The authority is the RCWA Gate-CD volume at `gate_cd_rcwa_saxs_validation_20261106/gate_cd_full_comparison/geometry_r0.1_z1.npz` on fenics-ws. Its 39 by 500 by 500 original material labels were reproduced pixel by pixel with rectangular regions. The finite element discretization uses 5 by 5 by 42 p6 hexahedra, 682,200 independent H(curl) coefficients, a 50 nm square period, all original material planes from 0 to 230 nm, a 10 nm silicon buffer and a 10 nm top air buffer. Both runs use the same 748 channels, equivalent to 187 retained diffraction orders per side with two polarizations. The calculation uses top S illumination, 0.9 degree grazing, FEM azimuth 84 degrees, and optical indices at 13.5 nm.

Si and SiGe were linearly interpolated between the two bracketing rows of the neighboring RCWA n,k tables. The geometry identifies poly-Si with Si. The model uses that shared optical index. The SiO2 and SiN tables in the RCWA project begin at wavelengths longer than 13.5 nm. The replacement values come from the published EUV oxide table and the measured EUV nitride film. They model the material classes without an individual Gate-CD film calibration. [Material values, source links and hashes](../../../../input/pstddm_p6_convergence_workstation/gate_cd_13p5_materials.json)

## Same-grid comparison and reciprocity cross-check

The relative electric and curl L2 differences are 7.08e-9 and 7.04e-9 with the direct field as denominator. The original surface measurements remain the R/T outputs for both solves. All 187 top orders, including zero-power evanescent orders, are in the [reflection table](outcomes/records/gate_cd_13p5_reflection_orders.csv). The [independent audit](outcomes/records/gate_cd_13p5_same_grid_audit.json) records separate source identities, true residuals, complex coefficients and resource measurements.

The second readout integrates the stored total E field times material contrast relative to an air-over-silicon reference at z=0. It uses reciprocal s/p channels including the Fresnel return and refers both amplitudes to the original z=240 nm plane. Summed s+p reflectances on the direct field are shown below. Repeating the diagnostic on the FFT field gives the same pattern.

| Top order | Surface R | Volume R | Absolute difference |
|---|---:|---:|---:|
| (0,0) | 0.897621960503 | 0.891382379715 | 0.006239580789 |
| (0,-2) | 7.20296850e-7 | 7.20295066e-7 | 1.78e-12 |
| (1,-2) | 6.98225437e-7 | 6.98218823e-7 | 6.61e-12 |
| (1,-1) | 5.21523002e-7 | 5.21522139e-7 | 8.63e-13 |

The independent flat-interface and nonzero analytical current sheet controls verify the complex-amplitude normalization for both polarizations. Raising the integration order from 15 to 20 changed the tested amplitudes by at most 2.22e-16. The specular discrepancy is reproducible and amounts to 0.624 percentage points. Its sign and magnitude alone do not establish which value is closer to the continuum solution. The (-1,-46) order in the external example carries no propagating reflected power at this wavelength, period and incidence. The five intermediate-mode correction has not been applied. A same-input independent RCWA or finer p6 discretization at 13.5 nm is the next discriminating check before adopting a replacement specular readout. Mesh and mode convergence and smaller wavelengths remain unevaluated. [Per-polarization amplitudes and analytical controls](outcomes/records/gate_cd_13p5_volume_reciprocity_diagnostic.json)
