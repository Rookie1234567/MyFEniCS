"""Bounded Galerkin correction using a few complete transverse FFT sectors."""

from time import monotonic

import numpy as np

from .cartesian_fft_background import (
    VerticalBlock, block_phases, horizontal_embedding, layer_rows,
)
from .cartesian_fft_pilot import refine_background_once
from .cartesian_nedelec import dense_cell_matrix, relative_defect, volume_action


def least_squares_coefficients(images, residual, *, block_rows=16384):
    """Incremental QR of [AZ,r] with at most one small row panel live."""
    if not images or any(column.shape != residual.shape for column in images):
        raise ValueError("Selected images and original residual must have the same row identity")
    ncols = len(images)
    triangular = np.zeros((0,ncols+1), dtype=np.complex128)
    for start in range(0,len(residual),block_rows):
        stop = start+block_rows
        panel = np.column_stack([*(image[start:stop] for image in images), residual[start:stop]])
        triangular = np.linalg.qr(np.concatenate((triangular,panel), axis=0), mode="r")
    lhs, rhs = triangular[:, :ncols], triangular[:, ncols]
    coefficients, _, rank, singular_values = np.linalg.lstsq(lhs,rhs,rcond=None)
    if rank < 1 or not np.isfinite(coefficients).all():
        raise ArithmeticError("The selected original-A images have no usable span")
    return coefficients, {"rank":int(rank), "singular_values":[float(v) for v in singular_values],
                          "model_residual_norm":float(np.linalg.norm(rhs-lhs@coefficients))}


def selected_projected_background_action(space, dtn, q, keys):
    """Uncondensed volume/alias background action restricted to one Bloch sector."""
    embedding = horizontal_embedding(space, block_phases(space,q))
    dual = embedding.conj().T
    interior_rows, face_rows, positions, interior = layer_rows(space)
    rows = np.empty((len(keys),len(positions)+len(interior)),dtype=np.intp)
    rows[:,interior] = interior_rows
    rows[:,positions] = np.concatenate((face_rows[:-1],face_rows[1:]),axis=1)
    grouped = {}
    for z,key in enumerate(keys):
        grouped.setdefault(key,[]).append(z)
    row_groups = tuple((key,rows[ids]) for key,ids in grouped.items())
    hx,hy = (a[1]-a[0] for a in space.axes[:2])
    aliases = tuple((side,C,D) for key,side,C,D in dtn.aliases if key==q)

    def apply(vector):
        result = np.zeros_like(vector)
        for (hz,epsilon),local_rows in row_groups:
            local = (embedding@vector[local_rows].T).T
            tested = volume_action(space.degree,(hx,hy,hz),space.k0,epsilon,local,
                                   space.local_shapes,space.component_slices)
            np.add.at(result,local_rows,(dual@tested.T).T)
        for side,C,D in aliases:
            face = space.face_indices[side]
            result[face] += C*(-D@vector[face])
        return result

    return apply


def compute_selected_correction(
    space, dtn, keys, donor, rhs, apply_target, audit_target, *, admit, report, store_evidence, checkpoint_expected=None, store_direction=None,
):
    """Improve a saved physical iterate while keeping the entire original residual in the fit."""
    counts = space.shape[:2]
    qs = ((0,0),(1,0),(counts[0]-1,0))
    if len(qs)!=len(set(qs)) or tuple(dz for dz,_ in keys)!=tuple(np.diff(space.axes[2])):
        raise ValueError("Selected q identities or z layers differ from the original mesh")
    if donor.shape != (space.size,) or rhs.shape != donor.shape:
        raise ValueError("Donor field and actual full incident RHS must use the original coefficient ordering")
    admit("selected_q_correction_workspace", 28*16*space.size + (512<<20), estimate_basis={
        "includes": "three physical directions, their actual A images and full independent checks",
        "local_factor_slots": 1, "selected_q": qs,
    })
    started = monotonic()
    norm_rhs = float(np.linalg.norm(rhs))
    if not np.isfinite(norm_rhs) or norm_rhs <= 0.:
        raise ValueError("Invalid full incident RHS norm")
    r0 = rhs-audit_target(donor)
    before = float(np.linalg.norm(r0))/norm_rhs
    if not np.isfinite(before):
        raise ArithmeticError("Donor original residual must be finite")
    sector_rhs = space.to_sectors(r0)
    blocks_rhs = {q:sector_rhs[q].copy() for q in qs}
    del sector_rhs
    fractions = {str(q):float(np.linalg.norm(vec)**2/np.linalg.norm(r0)**2)
                 if before else 0. for q,vec in blocks_rhs.items()}
    evidence = {"status":"DONOR_AUDITED","rhs_norm":norm_rhs,
                "relative_original_residual_before":before, "selected_residual_energy_fractions":fractions,
                "donor_actual_residual_seconds":monotonic()-started,"q_results":[]}
    if checkpoint_expected is not None:
        expected_norm, expected_error = map(float,checkpoint_expected)
        rhs_diff = abs(norm_rhs-expected_norm)/norm_rhs
        residual_diff = abs(before-expected_error)
        evidence.update({"archived_checkpoint_independent_residual":expected_error,
                         "checkpoint_rhs_norm_relative_defect":rhs_diff,
                         "checkpoint_independent_residual_defect":residual_diff})
        if (not np.isfinite([expected_norm,expected_error,rhs_diff,residual_diff]).all()
                or rhs_diff>1e-11 or residual_diff>1e-11):
            evidence["status"]="DONOR_INDEPENDENT_REPLAY_MISMATCH"
            store_evidence(evidence)
            raise ArithmeticError("Selected correction cannot rebind the archived independent donor residual")
    store_evidence(evidence)
    report(f"Selected correction source independent residual {before:.9e}")
    began = monotonic()
    hx,hy = (axis[1]-axis[0] for axis in space.axes[:2])
    backgrounds = {key:dense_cell_matrix(space,(hx,hy,key[0]),key[1]) for key in set(keys)}
    evidence["one_copy_shared_vertical_templates_seconds"] = monotonic()-began
    lifts = np.zeros((*counts,sum(space.sector_sizes)),dtype=np.complex128)
    directions = []
    images = []
    for q in qs:
        began = monotonic()
        source = blocks_rhs[q]
        source_norm = float(np.linalg.norm(source))
        if source_norm==0.:
            evidence["q_results"].append({"q":q,"status":"EXACT_ZERO_RHS","factor_started":False})
            store_evidence(evidence)
            continue
        if not np.isfinite(source_norm):
            raise ArithmeticError(f"Nonfinite projected RHS for selected q {q}")
        block = VerticalBlock(space,dtn,q,6,backgrounds,batch_layer_rhs=True,layer_keys=keys)
        built = monotonic()
        true_sector_action = selected_projected_background_action(space,dtn,q,keys)
        z = block.solve(source)
        applied = true_sector_action(z)
        initial = relative_defect(applied,source)
        refine_background_once(z,source,true_sector_action,block.solve,residual=source-applied)
        corrected = relative_defect(true_sector_action(z),source)
        checked = monotonic()
        entry = {"q":q,"status":"TRUE_PROJECTED_BACKGROUND_EVALUATED",
                 "rhs_norm":source_norm,"before_correction":initial if np.isfinite(initial) else None,
                 "after_correction":corrected if np.isfinite(corrected) else None,
                 "factor_setup_seconds":built-began,"solves_and_true_action_seconds":checked-built,
                 "layer_factor_count":block.layer_factor_count,"group_factor_count":block.group_factor_count}
        evidence["q_results"].append(entry)
        store_evidence(evidence)
        if not np.isfinite(corrected) or corrected>1e-10:
            raise ArithmeticError(f"Selected sector {q} residual exceeded the 1e-10 projected-background gate")
        del block,true_sector_action
        lifts[q] = z
        direction = space.from_sectors(lifts)
        lifts[q] = 0.
        image = apply_target(direction)
        if not np.isfinite(image).all():
            raise ArithmeticError(f"Nonfinite full original-A image for selected q {q}")
        entry.update({"image_norm":float(np.linalg.norm(image)),
                      "direction_norm":float(np.linalg.norm(direction)),
                      "lift_and_original_a_seconds":monotonic()-checked})
        if store_direction is not None:
            entry["saved_basis_pair"] = store_direction(q,direction,image)
        store_evidence(evidence)
        report(f"Selected q={q} passed projected background ({corrected:.9e}); original A direction saved in basis")
        directions.append(direction)
        images.append(image)
    del backgrounds, lifts
    fit_started = monotonic()
    coeff,fit = least_squares_coefficients(images,r0)
    fit["seconds"] = monotonic()-fit_started
    field = np.array(donor,copy=True)
    update_residual = r0.copy()
    for weight, direction, image in zip(coeff,directions,images,strict=True):
        field += weight*direction
        update_residual -= weight*image
    prediction = float(np.linalg.norm(update_residual))/norm_rhs
    del directions, images
    validation_started = monotonic()
    residual = rhs-audit_target(field)
    after = float(np.linalg.norm(residual))/norm_rhs
    identity = relative_defect(residual,update_residual)
    passed = bool(np.isfinite([after,identity]).all() and identity<=1e-11 and after<before)
    evidence.update(
        status="FINITE_INDEPENDENT_IMPROVEMENT" if passed else "SELECTED_CORRECTION_NUMERICAL_FAIL",
        coefficients=[[float(c.real),float(c.imag)] for c in coeff],fit=fit,
        predicted_residual_relative=prediction,relative_original_residual_after=after if np.isfinite(after) else None,
        original_update_identity=identity if np.isfinite(identity) else None,
        independent_final_action_seconds=monotonic()-validation_started,
        correction_wall_seconds=monotonic()-started,
    )
    store_evidence(evidence)
    return evidence,field,residual
