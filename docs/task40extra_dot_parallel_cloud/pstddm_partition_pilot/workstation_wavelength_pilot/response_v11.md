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

## Three selected sectors and continuation

The supervised three-direction correction consumed the saved step-1 physical field and independently reproduced its original residual. Each selected background solve passed 1e−10. After the least-squares update the original residual fell from 0.6100206795 to 0.3718003373. The predicted and independently recomputed residual vectors differed by 7.3541e−11 relative, exceeding the 1e−11 vector identity tolerance. The diagnostic therefore failed qualification. Its supervision cost was 344.692 s with 10,122,334,208 B peak cgroup memory and zero task swap. The six original direction/image arrays and both the updated physical field and residual were saved.

The longer solve starts from the independently replayed layer-background step-1 field. It solves the correction equation with the same physical boundary conditions, original incident RHS norm and final independent residual and energy tests. The node-1 service uses source `f45813adc978c4b5bdfbd92aab30d4753ad290db` and input SHA-256 `7eee14c4da74324d67d1d7fd50a333e36c76951f73bec0686c910f2e0fab5aaa`. Its fixed campaign deadline is 2026-11-30 12:38:53 UTC.

[Three-sector numerical and resource record](outcomes/records/gate_cd_selected_three_result.json)

## Resident-bank continuation on the shared host

The new service independently reproduced the adopted physical field's relative residual of 0.6100206795. The last complete progress record lists 880 of 1,280 background blocks. At 2026-11-29 14:57:39 UTC the watchdog stopped the service after host available memory reached 406,824,886,272 B. This was 1,197,006,848 B below the 380 GiB reserve. The complete attempt cost 3,980.913 s. The sampled cgroup peak was 171,618,574,336 B and the peak sampled process-tree RSS was 171,709,730,816 B. The later systemd query returned 168,876,789,760 B. Task swap was zero and the process group was empty after cleanup.

All factors from this attempt existed only in process memory. GMRES completed zero new steps and there are no new reflection efficiencies. The earlier verified step-1 electric field remains available for continuation. The 300 GB task limit and shared-host reserve remain in force.

[Verified termination, resources, field identity and raw evidence hashes](outcomes/records/gate_cd_shortwave_long_terminal.json)

## Exact factors stored by frequency block

The continued run on node 1 uses science source `e207bf2dfa67fc255925f1602d9d13e47e987dc0` and input SHA-256 `96e4720ce8d3622c8322cb59631b1deed03845cf930d7ebdce4400cb2efd22e5`. The regenerated input matches the archived input byte for byte. The independent starting residual on the transferred electric field was 0.6100206795. Each frequency block now writes its original two-level factors and couplings to an immutable archive. The reader reconstructs one block at a time. The incident RHS, full physical target action, physical-space background correction and all acceptance criteria are unchanged.

On a real p6 sector with 20,808 rows, initial and corrected fields for two different complex right-hand sides agreed element for element between the resident and stored implementations. The corrected independently projected background residuals were 3.30e−12 and 3.34e−12. These measurements used the local test runtime. [Single-sector qualification](outcomes/records/gate_cd_streamed_bank_actual_q_receipt.json)

The first complete band on the workstation contains 128 of the 1,280 blocks and occupies 23,039,118,848 B. For these blocks, numeric construction and array validation took 759.99 s, writing and synchronizing took 109.75 s, and computing the content hashes took 113.80 s. These are disjoint child stages. Reading and decoding the first four files took 1.986 s for 719,972,464 B. The resulting 21.2-minute estimate covers the read and decode portions of two complete sweeps at the initial sample rate. A full sweep and the complete GMRES step must be measured separately. [First band and run identity](outcomes/records/gate_cd_streamed_bank_first_128.json)

## Recoverable prefix at the second host-reserve stop

The streamed service stopped at 16:24:46 UTC on November 29. Host available memory sampled at 407,906,037,760 B crossed the 408,021,893,120 B reserve by 115,855,360 B. The service peak was 4,080,898,048 B and peak sampled process-tree RSS was 4,503,949,312 B. Task swap was zero and all descendants exited. The parent cost through required artifact hashing was 4,178.495 s. The initial physical field was independently revalidated. GMRES did not start.

After exit, inspection found 566 consecutive per-block completion receipts and their matching archive sizes. There were no partial or orphaned files. Their archives occupy 101,876,103,656 B. The periodic run summary last logged 560. For the 566 committed blocks, numeric construction and array checks took 3,081.060 s, writing and synchronizing 450.067 s, and hashing 491.870 s. The last block is (4,53) and the next is (4,54). The 714 remaining blocks and subsequent full application and solve are pending. The continuation loader will verify complete file contents before adopting the stored factors. The same supervised numerical entry can use a fresh evidence directory and the original fixed window.

[Verified stop and resource peaks](outcomes/records/gate_cd_shortwave_streamed_terminal.json) · [566-block inventory and timing](outcomes/records/gate_cd_streamed_bank_stopped_prefix.json)

## Complete background bank and full-space correction selection

The node-1 continuation at source `b12ec05463066288a2013b53014a5a8b513de4a7` verified all 566 existing archives and constructed the other 714 blocks. All 1,280 archives together occupy 230,391,188,480 bytes. The complete manifest SHA-256 is `a017593ec9d64dcb2358a7f69e4c2a3cf1cb6232c8e60a212daf0f2ec0f3967f`. The setup parent cost 1,540.345 s in this continuation. Numeric construction cost 660.164 s, writing and synchronizing the new files cost 205.954 s, and hashing old and new content cost 659.387 s. Earlier attempts remain in the cost history. [Reopened prefix](outcomes/records/gate_cd_qwise_full_prefix_adoption.json) · [Complete inventory](outcomes/records/gate_cd_qwise_bank_complete.json)

| Full-space input | Single-sweep background residual | Two-sweep background residual | Tolerance |
|---|---:|---:|---:|
| Random | 1.670e-11 | 3.894e-13 | 1e-10 |
| Actual incident wave | 4.797e-10 | 7.322e-12 | 1e-10 |

On the random input the candidate's target action agreed with independent quadrature to 2.151e-12. Across both inputs the single-sweep correction added 162.290 s and the existing two-sweep correction added 1,032.395 s, excluding their shared initial read and solve. The candidate failed the actual incident-wave gate. GMRES consequently started with the existing two-sweep physical correction and the same complete background bank. The true target residual and diffraction powers require the outer solve. [Full-space selection evidence and timings](outcomes/records/gate_cd_qwise_full_qualification.json)

## Streamed two-sweep solve through GMRES step 10

The imported step-1 electric field from the earlier solve had a true relative residual of 0.6100206795. The first new step gave 0.2997945723 on an independent application of the original Maxwell operator. The step-5 and step-10 estimates were 0.09237202816 and 0.01958719972. GMRES took 4,173.625 s through step 5 and 8,629.213 s through step 10. Step 10 took 904.970 s, including 887.267 s in the preconditioner and 13.292 s in the original operator. Peak cgroup memory through this point was 12,788,060,160 B and task swap was zero. The run continued beyond step 10. [Per-step observations and wall-time comparisons](outcomes/records/gate_cd_qwise_first_ten_steps.json)

At the current step-5 GMRES time the former uniform solve lay between 0.06706 and 0.06748 and the resident layered solve between 0.01559 and 0.01803. Both historical experiments ended before the current step-10 GMRES time. At the final comparable GMRES observation of the uniform experiment (6,542.663 s), the latest current completed estimate was 0.05074 versus the uniform result of 0.06270. On the whole-run clock (7,168.092 s) those latest estimates were 0.19456 and 0.06270. At the former resident layered experiment's last GMRES observation (5,304.614 s), the current latest completed estimate was 0.07384 versus the resident result of 0.003228. Its whole-run comparison (6,825.628 s) gave 0.21898 and 0.003228. The current run has a saved initial field and reopens stored factors, whereas the two previous solves started at zero. [Matched historical endpoints](outcomes/records/gate_cd_streamed_common_wall_endpoints.json)

### Observed runtime change after step 10

The step-11 estimate fell from 0.0195872 to 0.0172074 in 2,524.788 s. The preconditioner took 2,402.667 s and the original three-dimensional operator took 97.346 s. The next estimate was 0.0107275 at step 12, which took 2,491.601 s. The preconditioner accounted for 2,398.634 s of that step and the original action for 66.758 s. Peak task memory through step 12 reached 13,649,850,368 B with zero task swap.

Each of steps 10 and 11 read the same 460.782 GB of factor archives. Across the sampled sweep boundaries, reading and decoding those files grew from 747.878 s to 1,585.813 s, and the block solves grew from 113.728 s to 716.872 s. Worker CPU time and runnable wait both rose. The timings isolate substantial growth outside archive reads as well. The per-block timing intervals can include a single adjacent block. The frequency sample was taken later and cannot establish the historical cause. [Measured stage and CPU intervals](outcomes/records/gate_cd_qwise_steps10_11_slowdown.json) · [Timestamped CPU and pressure reading](outcomes/records/gate_cd_qwise_current_cpu_sample.json)

### End of the disk-streamed run and resident continuation

The operator requested the resident two-level FFT route after step 14. At the controlled stop, the latest GMRES estimate was 0.003319278496. Its physical field had not been checkpointed. The restart-1 field, SHA-256 `4c2667d50bcc0721f11523244a904ca9cdc591b536e07bec4e8b532ec5ed00fb`, had a verified original-equation residual of 0.299794572296515. The streamed service ran for 23,273.066 s, reached a cgroup peak of 14,942,769,152 B and exited with zero task swap and no remaining descendants. [Terminal audit](outcomes/records/gate_cd_shortwave_qwise_terminal.json) · [All 14 completed steps](outcomes/records/gate_cd_qwise_all_completed_steps.json)

The resident continuation started on node 1 with the verified restart-1 field and the complete archive. The worker source is `44b9a7a1ef7c70de9b9cde98d849f80aaf6032c9` and the input SHA-256 is `9a34f22f3b48514d8dfc11c234d38d289ff627056e96fa83a1202c511f1e5ed6`. The invocation ID is `f365d661180d4ea1b03208745e0ad6e4`. The case-specific host reserve is 100,000,000,000 B, with a 300 GB task limit and zero task swap. Startup measured 636,294,524,928 B of host available memory against a projected 256,132,786,016 B for the task. Source, physics and costs of earlier runs remain separately identifiable.

### Resident archive qualification and first five GMRES steps

All 1,280 original factors were verified and reopened once in 2,193.703 s, including 1,231.246 s for hash verification and 935.883 s for reading and decoding. The live numeric arrays used 230,350,233,600 B. With the fixed physical correction, the independent background residuals were 3.894e-13 on the random probe and 7.322e-12 on the incident RHS. The original 3D action comparison was 2.151e-12. The first saved physical iterate had an independent original residual of 0.2612419728210726. [Reopened bank and costs](outcomes/records/gate_cd_resident_archive_setup.json) · [CPU interval during qualification](outcomes/records/gate_cd_resident_qualification_cpu_interval.json)

At step 5 the estimate was 0.07632396182 after 2,693.036 s of GMRES and 6,022.679 s from service entry. The preceding streamed run took 4,173.625 s for five steps and reached 0.09237202816. At the resident run's elapsed solver time the streamed run had reached step 3 at 0.2189813741. At equal time from service entry its latest complete step was 2 at 0.2538242794. The older in-memory layered experiment had reached step 7 at 0.06877317397 on the solver clock and step 12 at 0.01559187183 on the service clock. Different starting fields, preparation histories and workstation load limit causal attribution. Peak task memory through the resident fifth step was 241,346,404,352 B, with zero task swap. [Per-step costs and historical time brackets](outcomes/records/gate_cd_resident_first_five_steps.json)

At step 10, the resident run reached an estimated relative residual of 0.01782589019 after 3,393.003 s in GMRES, or 6,722.647 s from service entry. The disk-streamed run reached 0.01958719972 in 8,629.213 s of GMRES. Over ten steps the resident run used 60.7% less solver time. At equal solver time the disk-streamed run had completed step 4 at 0.1945613747, and at equal time from service entry it had completed step 3 at 0.2189813741. For the older in-memory layered run, the respective last completed estimates were 0.02883252336 at step 9 and 0.00569375994 at step 14. The current run's cgroup peak through step 10 was 243,502,497,792 B and task swap was zero. [First ten steps and time matches](outcomes/records/gate_cd_resident_first_ten_steps.json)

## Completed 0.7135227949132827 nm Gate-CD Z10 solve and stopping tolerance

On the p6 10 × 128 × 32 mesh (26,634,240 independent complex unknowns), resident layered FFT right-GMRES completed 65 iterations. The original Maxwell residual, evaluated by independent quadrature and then checked against the saved residual and RHS norms, was 2.37165735e-9. The terminal checker accepted the signed DtN output, all 22 lossy regions, the energy balance and cleanup. The incident pose was 0°, model azimuth 90°, grazing angle 0.9°, S polarization. [Independent terminal audit](outcomes/records/gate_cd_shortwave_resident_terminal.json)

| Same run and RHS | Independent relative residual | Top R | Top zero-order R | Bottom T | Volume A | R + T + A − 1 | Relative volume L2 difference of E from final |
|---|---:|---:|---:|---:|---:|---:|---:|
| Step 30 | 8.27958e-7 | 0.5051589843 | 0.4731684085 | 0.0046451824 | 0.4901945392 | −1.29409e-6 | 4.25544e-6 |
| Step 60 | 5.33709e-9 | 0.5051594810 | 0.4731689069 | 0.0046451928 | 0.4901953157 | −1.04813e-8 | 1.02069e-8 |
| Terminal, step 65 | 2.37166e-9 | 0.5051594798 | 0.4731689061 | 0.0046451928 | 0.4901953176 | −9.84233e-9 | 0 |

For engineering runs on this same discretization, use a verified original relative residual of 1e-6 and retain the existing absolute energy-closure tolerance of 1e-5 when reporting total powers and per-order polarization sums for this S incident wave. Here each order sum means the reflected s and p powers added together. The first estimated crossing was step 29 (9.13028e-7). Step 30 is the earliest saved field below that tolerance. Step 53 crossed 1e-7 on the estimated residual and has no saved physical field. Steps 30, 60 and 65 above have distinct independently checked fields. The comparison used the existing fields and did not start another PDE or reopen the factor bank.

Across 68 signed diffraction orders, step 30's largest absolute reflected-power change from the final field was 4.97644e-7 at (0,0). The largest relative change in a nonzero reflected-order sum was 3.01249e-6 at (−5,−2), an absolute difference of 1.38774e-18. The other 31 zero-power orders stayed zero. The largest absolute p-only change was 8.55e-12 at (1,0), about 2.56% of that weak channel. This tolerance requires a separate accuracy check for polarization conversion and near-zero channels. Summing both polarizations, the maximum absolute change in one transmitted order was 1.035e-8 at (0,0). The relative changes in the full top and bottom complex amplitude vectors were 3.263e-6 and 1.305e-6, respectively. Among 22 lossy regions the largest absolute absorption change was 4.577e-7 in STI_SiO2, and the largest relative change was 6.404e-6 in Fin6. Air has zero material loss. [All 272 outgoing polarized amplitudes and powers](outcomes/records/gate_cd_shortwave_threshold_field_audit.csv) · [Power, absorption and field norm audit](outcomes/records/gate_cd_shortwave_threshold_field_audit.json) · [All three top-reflection comparisons](outcomes/records/gate_cd_resident_step30_step60_final_reflections.json)

The power replay used the production DtN projection and the continuous material absorption quadrature on each field. The FE mass norm integrated the squared physical electric-field difference over the whole volume. Replaying final powers and the 272 modes reproduced the official outputs. This readback took 51.20 s and performed zero GMRES iterations and zero factorizations. The independent Maxwell3D-Lab direct calculation on its own mesh gave R = 0.5035749545 and zero-order R = 0.4684640009. The final cross-mesh differences, +0.0015845254 and +0.0047049052, are larger than the changes from tightening the iterative tolerance. Mesh, interface and mode-truncation convergence require further evidence. [Signed direct-reference comparison](outcomes/records/gate_cd_shortwave_resident_reflection.csv)

The successful service used 15,433.987 s wall time (4 h 17 min), including 2,194.226 s for reopening the bank, 11,929.265 s in the GMRES parent, 142.338 s for final field reconstruction and original residual, 5.346 s for saving the solution and 7.670 s for power observables. At steps 30 and 60 the cumulative GMRES callback times were 6,185.741 s and 10,695.625 s. The 30→60 difference was 4,509.884 s, or 75.2 min. Natural restart and snapshot overhead is included in those elapsed times. Peak sampled process-tree RSS was 251,061,411,840 B. The live cgroup peak counter read 253,365,829,632 B before unit collection, a lower bound on its final peak. The task respected its 300 GB hard cap on node 1. Task swap was zero and host MemAvailable stayed at or above 122,564,640,768 B. The strict solve finished 14 h 51 min 54 s into the 24 h objective including earlier attempts and gaps. The preceding disk-streamed, selected-sector and resource-stop results remain in the history. [Per-step times and campaign ledger](outcomes/records/gate_cd_shortwave_goal_progress_final.json) · [Live unit memory record](outcomes/records/gate_cd_resident_live_invocation.json)
