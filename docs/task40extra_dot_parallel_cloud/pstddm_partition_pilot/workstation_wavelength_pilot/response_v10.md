# Regular p6 Gate-CD pilot at 0.7135227949132827 nm

## Discretization

The pilot uses 10 × 128 × 32 hexahedra, 26,634,240 independent complex H(curl) coefficients and 1,280 transverse FFT blocks. Both horizontal axes have constant spacing (5 and 0.390625 nm). The 33 physical z coordinates come from the Maxwell3D-Lab Z10 model. The volume action integrates the sloping Fin0 sides and gate cap within these Cartesian cells. All 23 physical-region volumes matched the donor to within 3.4e−9 nm³. The donor's moving x/y mesh and the pilot's transverse mesh give different finite element discretizations.

The incident wave has S polarization, 0.9° grazing, sample pose 0° and model azimuth 90° (+y). The two solvers use the same prescribed material indices and signed order range m = −8…8, n = −2…1. Boundary Fourier decomposition on the two DtN faces supplies the reflection/transmission observables for the pilot. There are 68 diffraction orders per side and 272 polarized side/order combinations. In a uniform-air scalar plane-wave diagnostic, the relative error in the inferred vertical wavenumber was −0.07745% for the chosen y spacing. A mesh refinement comparison would be needed to establish the diffraction-efficiency error.

The Maxwell3D-Lab saved direct result for the different, boundary-fitted mesh has total R = 0.5035749544526023 and true residual 2.173961739090129e−11. The same-grid Cartesian direct assembly estimated 550,913,441,792 B at the existing assembly gate (7,644,119,040 local trace contributions × 72 B plus 512 MiB). This exceeds the page-rounded 299,999,997,952 B cap by 250,913,443,840 B before other live objects. No direct factorization was attempted on this mesh.

## First run

The first run built every background block. It stopped after 581.559 s at a background inverse true residual of 2.515676208e−10 against the 1e−10 limit. The target action agreed with independent quadrature to 2.055513738e−12. The cgroup peaked at 109,654,388,736 B, with zero task swap and no surviving children. The outer solve had not started. The 252,468,264,960 B setup admission estimate was a conservative future-allocation bound.

On 20 selected frequency blocks, one correction with the existing factors reduced the worst measured relative background residual from 1.152e−10 to 3.545e−12. This supplied the basis for a separate run with the same physical input, solver thresholds and resource limits. The fixed correction applies to every use of the right preconditioner, including final field reconstruction. Both runs are charged to the same pilot budget.

[Mesh coordinates and resource envelope](outcomes/records/gate_cd_pose0_0p7135228_regular_p6_mesh.json) · [Transverse dispersion](outcomes/records/gate_cd_pose0_phase_probe.json) · [First-run costs and raw artifact hashes](outcomes/records/gate_cd_pose0_0p7135228_regular_attempt1.json) · [Selected block diagnostics](outcomes/records/gate_cd_pose0_0p7135228_background_selected_q.json)

## Run with a fixed same-factor correction

The supervised run reconstructed the preconditioner on node 1 and reproduced the first full uncorrected residual (2.5156762081215274e−10). Block (0,98) accounted for 99.22% of its squared norm. One correction reduced the full background residual to 3.4153253075997264e−13. The independent target action defect was 2.0555386293712844e−12. The original background solve took 30.674 s, the correction solve 30.398 s and the two background actions together 26.764 s. These are components of the qualification interval.

Right-preconditioned GMRES began with zero initial field. Its first five residual estimates were 0.63212, 0.44033, 0.36870, 0.32430 and 0.29466. These are inner recurrence estimates for the right-preconditioned system. The full physical residual and boundary reflectance require the reconstructed field.

Frozen source `a07033699668c50470c2e684d7c52d462ab415e9`. Run ID `gate_cd_z10_pose0_0p7135_p6_fft_nx10_ny128_nz32_same_factor_refinement`. The dedicated unit runs on fenics-ws CPUs 24–47 with NUMA policy bind:1, one mathematical thread and MemorySwapMax=0. Both attempts have separate run directories under `/home/fenics/Projects/laptop_share/benchmarks/artifacts/pstddm_workstation/runs/`.

## Two-hour outcome

The corrected background reached outer step 67. The final recorded Arnoldi estimate was 0.06270320522. At steps 10, 30 and 60 the values were 0.1329577898, 0.07247640497 and 0.06302031132. The original 7,200 s case limit ended this run, with 7,205.335 s including supervision closeout. Peak task memory was 123,737,587,712 B, peak sampled tree RSS was 123,478,835,200 B, task swap remained zero and no descendants remained after cleanup. The solver did not return a final physical field or independent full residual before cutoff, so there is no qualified diffraction result. Reaching 67 steps in this window establishes a convergence limitation for the tested uniform background, without establishing a mesh refinement error.

[Terminal receipt and iteration history](outcomes/records/shortwave_refined_end.json)
