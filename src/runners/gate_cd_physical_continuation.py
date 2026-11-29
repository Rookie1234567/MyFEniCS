"""Adopt the best independently checked physical iterate for the continued solve."""

import json
from pathlib import Path
from time import monotonic

import numpy as np

from src.runners.gate_cd_selected_correction import DONOR_KEYS, open_checkpoint
from src.runners.pstddm_fft_background import file_sha


CONTINUATION_FIELDS = (
    "initial_donor_kind","initial_donor_case_id","initial_donor_step",
    "initial_donor_source_sha","initial_donor_input_sha256",
    "initial_donor_receipt_sha256","initial_field_sha256",
    "initial_expected_independent_residual","max_outer_steps",
)


def validate_continuation_identity(document, layered_case, selected_case):
    fields = {key:document[key] for key in CONTINUATION_FIELDS}
    kind = fields["initial_donor_kind"]
    upstream = fields["initial_donor_case_id"]
    step = fields["initial_donor_step"]
    if (kind,upstream) == ("layered_restart",layered_case):
        if type(step) is not int or not (step == 1 or step > 0 and step % 30 == 0):
            raise ValueError("The restart does not name a stored independent physical field")
    elif (kind,upstream) == ("selected_q_correction",selected_case):
        if type(step) is not int or step != 0:
            raise ValueError("The selected-q output uses its terminal result identity, not an iterate number")
    else:
        raise ValueError("The initial field is outside the authorized donor sources")
    for key in ("initial_donor_source_sha","initial_donor_input_sha256","initial_donor_receipt_sha256",
                "initial_field_sha256"):
        text = fields[key]
        length = 40 if key=="initial_donor_source_sha" else 64
        if not isinstance(text,str) or len(text)!=length or any(c not in "0123456789abcdef" for c in text):
            raise ValueError(f"Initial field {key} is not an explicit frozen SHA")
    residual = fields["initial_expected_independent_residual"]
    if type(residual) is not float or not np.isfinite(residual) or residual <= 0.:
        raise ValueError("The initial field needs a finite independent residual on the original RHS")
    if type(fields["max_outer_steps"]) is not int or fields["max_outer_steps"] != 300:
        raise ValueError("The approved long-run cap is 300 GMRES steps")
    return fields


def adopt_physical_field(runs_root,document,manifest):
    begin = monotonic()
    values = {key:document[key] for key in CONTINUATION_FIELDS}
    root = runs_root.resolve(strict=True)
    upstream = values["initial_donor_case_id"]
    folder = (root/upstream).resolve(strict=True)
    if folder.parent!=root or folder.name!=upstream:
        raise ValueError("Initial field directory differs from the bound case")
    if values["initial_donor_kind"]=="layered_restart":
        field, witness = open_checkpoint(root, {
            "donor_case_id":upstream,"donor_step":values["initial_donor_step"],
            "donor_source_sha":values["initial_donor_source_sha"],
            "donor_input_sha256":values["initial_donor_input_sha256"],
            "donor_receipt_sha256":values["initial_donor_receipt_sha256"],
            "donor_field_sha256":values["initial_field_sha256"],
        },manifest)
        relative = witness["true_relative_residual"]
        rhs_norm = witness["original_rhs_norm"]
        filename = witness["field_path"]
    else:
        receipt = folder/"run_summary.json"
        if file_sha(receipt)!=values["initial_donor_receipt_sha256"]:
            raise ValueError("Corrected initial field summary hash differs")
        witness = json.loads(receipt.read_text())
        original = json.loads((folder/"run_manifest.json").read_text())
        supervised = json.loads((folder/"supervision.json").read_text())
        if (supervised.get("status")!="COMPLETED_PROCESS_REVIEW_PENDING"
                or supervised.get("remaining_descendants") != []
                or supervised.get("final_cgroup_swap_current_bytes") != 0):
            raise ValueError("Corrected initial field lacks terminal zero-swap and cleanup evidence")
        for key, value in (("source_sha",values["initial_donor_source_sha"]),
                           ("input_sha256",values["initial_donor_input_sha256"])):
            if any(row.get(key)!=value for row in (original,supervised,witness)):
                raise ValueError("Corrected initial field source or input hash differs")
        expected = json.loads(json.dumps(manifest))
        if any(original.get(k)!=expected[k] for k in DONOR_KEYS):
            raise ValueError("Corrected initial field does not match the solve physics/order")
        if (witness.get("status")!="GATE_CD_SELECTED_Q_DIAGNOSTIC_IMPROVED"
                or witness.get("official_result") is not False
                or witness.get("completed_physical_pde") is not False):
            raise ValueError("Corrected initial field lacks an independent successful improvement")
        relative = witness["relative_original_residual_after"]
        rhs_norm = witness["rhs_norm"]
        identity = witness["original_update_identity"]
        if (not all(np.isfinite([relative,rhs_norm,identity,witness["relative_original_residual_before"]]))
                or relative>=witness["relative_original_residual_before"] or identity>1e-11):
            raise ArithmeticError("Corrected initial field independent target action did not meet its gate")
        path = (folder/witness["array_filename"]).resolve(strict=True)
        if path.parent!=folder or path.name!="selected_q_corrected_field_and_residual.npz":
            raise ValueError("Corrected initial field path differs")
        if (file_sha(path)!=values["initial_field_sha256"] or path.stat().st_size!=witness["bytes"]
                or witness["sha256"]!=values["initial_field_sha256"]):
            raise ValueError("Corrected initial field content hash differs")
        with np.load(path,allow_pickle=False) as data:
            field = data["field"]
        field.setflags(write=False)
        filename = path.name
    if (relative!=values["initial_expected_independent_residual"]
            or not np.isfinite(rhs_norm) or rhs_norm <= 0.
            or field.shape!=(manifest["independent_fe_rows"],) or field.dtype!=np.dtype("complex128")):
        raise ValueError("The frozen continuation evidence has a different residual, field, or RHS")
    return field, {"initial_field_filename":filename,"initial_source_true_rhs_norm":rhs_norm,
                   "initial_independent_residual_on_original_rhs":relative,
                   "reader_seconds":monotonic()-begin,"official_initial_solution":False,**values}


def verified_checkpoint_choices(runs_root,layered_case,selected_case):
    """Find terminal choices only; the worker will independently recompute b-A x0."""
    root = runs_root.resolve(strict=True)
    choices = []
    for case, kind in ((layered_case,"layered_restart"),(selected_case,"selected_q_correction")):
        run = root/case
        supervised_path = run/"supervision.json"
        if not supervised_path.is_file():
            continue
        supervisor = json.loads(supervised_path.read_text())
        if (supervisor.get("remaining_descendants")!=[]
                or supervisor.get("final_cgroup_swap_current_bytes")!=0):
            continue
        if kind=="layered_restart" and supervisor.get("status") in ("CONTROLLED_STOP","COMPLETED_PROCESS_REVIEW_PENDING"):
            paths = sorted(run.glob("restart_???.json"))
        elif kind=="selected_q_correction" and supervisor.get("status")=="COMPLETED_PROCESS_REVIEW_PENDING":
            paths = [run/"run_summary.json"]
        else:
            continue
        for path in paths:
            witness = json.loads(path.read_text())
            if (witness.get("source_sha")!=supervisor["source_sha"]
                    or witness.get("input_sha256")!=supervisor["input_sha256"]):
                continue
            if (kind=="layered_restart" and witness.get("kind")=="intermediate_physical_E_independent_original_equation"
                    and witness.get("official_field") is False):
                relative = witness["true_relative_residual"]
                step = witness["step"]
                filename = witness["field_path"]
                digest = witness["field_sha256"]
            elif (kind=="selected_q_correction" and witness.get("status")=="GATE_CD_SELECTED_Q_DIAGNOSTIC_IMPROVED"
                  and witness.get("official_result") is False and witness.get("completed_physical_pde") is False
                  and 0. <= witness["original_update_identity"] <= 1e-11
                  and witness["relative_original_residual_after"] < witness["relative_original_residual_before"]):
                relative = witness["relative_original_residual_after"]
                step = 0
                filename = witness["array_filename"]
                digest = witness["sha256"]
            else:
                continue
            row = {
                "initial_donor_kind":kind,"initial_donor_case_id":case,"initial_donor_step":step,
                "initial_donor_source_sha":witness["source_sha"],"initial_donor_input_sha256":witness["input_sha256"],
                "initial_donor_receipt_sha256":file_sha(path),"initial_field_sha256":digest,
                "initial_expected_independent_residual":relative,"max_outer_steps":300,
            }
            validate_continuation_identity(row,layered_case,selected_case)
            field = (run/filename).resolve(strict=True)
            if field.parent!=run.resolve() or file_sha(field)!=digest:
                raise ValueError("Saved chosen field fell outside its expected content identity")
            choices.append(row)
    if not choices:
        raise FileNotFoundError("No terminal archive with an independently audited physical field")
    return min(choices,key=lambda row:row["initial_expected_independent_residual"])
