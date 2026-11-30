"""Fixed wall-clock authority for the 0.7135 nm Gate-CD continuation."""
from datetime import datetime, timezone
from math import floor, isfinite

SELECTED_CASE = "gate_cd_z10_pose0_0p7135_p6_selected_x_residual_correction"
CONTINUATION_CASE = "gate_cd_z10_pose0_0p7135_p6_layered_continuation_from_saved_field"
START_UTC = "2026-11-29T12:38:53+00:00"
END_UTC = "2026-11-30T12:38:53+00:00"
WINDOW_SECONDS = 86400
STREAMED_BANK_CASE = "gate_cd_z10_pose0_0p7135_p6_layered_streamed_bank_continuation"
STREAMED_QREFINE_CASE = "gate_cd_z10_pose0_0p7135_p6_layered_streamed_q_refinement"
RESIDENT_ARCHIVE_CASE = "gate_cd_z10_pose0_0p7135_p6_layered_resident_archive_continuation"
STREAMED_EXISTING_CASE = "gate_cd_z10_pose0_0p7135_p6_layered_streamed_existing_archive_continuation"
REFLECTION_TOLERANCE_CASE = "gate_cd_z10_pose0_0p7135_p6_resident_reflection_tolerance_1e7"
RESIDENT_CASES = (RESIDENT_ARCHIVE_CASE, REFLECTION_TOLERANCE_CASE)
RESIDENT_HOST_RESERVE_BYTES = 100_000_000_000
CASE_LIMITS = {
    SELECTED_CASE: 1800,
    CONTINUATION_CASE: WINDOW_SECONDS,
    STREAMED_BANK_CASE: WINDOW_SECONDS,
    STREAMED_QREFINE_CASE: WINDOW_SECONDS,
    RESIDENT_ARCHIVE_CASE: WINDOW_SECONDS,
    REFLECTION_TOLERANCE_CASE: WINDOW_SECONDS,
    STREAMED_EXISTING_CASE: WINDOW_SECONDS,
}


def case_window(case_id, entry, ledger):
    """Count wall time from old attempts only where it overlaps this window."""
    start = datetime.fromisoformat(START_UTC)
    end = datetime.fromisoformat(END_UTC)
    if case_id not in CASE_LIMITS or not start <= entry < end:
        raise ValueError("Case or entry time outside the approved shortwave window")
    overlap = 0.
    for row in ledger:
        began = datetime.fromisoformat(row["started_utc"])
        ended = datetime.fromisoformat(row["ended_utc"])
        overlap += max(0., (min(ended, entry) - max(began, start)).total_seconds())
    seconds = min(CASE_LIMITS[case_id], floor((end-entry).total_seconds()),
                  floor(WINDOW_SECONDS-overlap))
    if seconds < 1:
        raise TimeoutError("Shortwave campaign exhausted")
    return seconds, {"start_utc": START_UTC, "end_utc": END_UTC,
                     "entry_utc": entry.isoformat(), "prior_overlap_seconds": overlap,
                     "max_case_seconds": CASE_LIMITS[case_id]}


def validate_handoff_window(handoff, case_id):
    window = handoff["shortwave_window"]
    entry = datetime.fromisoformat(window["entry_utc"])
    seconds, fixed = case_window(case_id, entry, [])
    overlap = float(window["prior_overlap_seconds"])
    now = datetime.now(timezone.utc)
    if (any(window[k] != fixed[k] for k in ("start_utc", "end_utc", "max_case_seconds"))
            or not isfinite(overlap) or not 0 <= overlap < WINDOW_SECONDS
            or not entry <= now < datetime.fromisoformat(END_UTC)
            or handoff.get("case_id") != case_id
            or handoff.get("case_seconds") != min(seconds, floor(WINDOW_SECONDS-overlap))):
        raise ValueError("Mismatched shortwave window or case budget")
    return handoff["case_seconds"]
