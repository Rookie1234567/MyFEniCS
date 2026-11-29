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


STREAMED_FACTOR_DIRECTORY = "gate_cd_z10_layered_exact_cartesian_fft_v1"
RESIDENT_ARCHIVE_FIELDS = (
    "resident_archive_manifest_sha256","resident_archive_math_sha256",
    "resident_archive_bytes","resident_archive_q_count",
)


def validate_resident_archive_identity(document):
    fields = {key:document[key] for key in RESIDENT_ARCHIVE_FIELDS}
    for key in RESIDENT_ARCHIVE_FIELDS[:2]:
        value = fields[key]
        if not isinstance(value,str) or len(value)!=64 or any(c not in "0123456789abcdef" for c in value):
            raise ValueError(f"Malformed complete resident archive digest: {key}")
    size, q_count = (fields["resident_archive_bytes"],fields["resident_archive_q_count"])
    if type(q_count) is not int or q_count!=1280 or type(size) is not int or size<=0:
        raise ValueError("Resident continuation requires all 1280 original FFT archive blocks")
    return fields


def resident_archive_fields(runs_root):
    scope = runs_root.resolve(strict=True).parent
    bank = scope/"factor_banks"/STREAMED_FACTOR_DIRECTORY
    manifest = bank/"bank_complete.json"
    if bank.resolve(strict=True)!=bank or manifest.resolve(strict=True)!=manifest:
        raise ValueError("Resident bank manifest is outside the canonical scope")
    info = json.loads(manifest.read_text())
    q_count = info["q_count"]
    if info.get("schema")!="cartesian_fft_exact_q_lu_v1" or q_count!=1280:
        raise ValueError("Resident bank does not have the original 1280 exact blocks")
    order = [list(divmod(i,128)) for i in range(q_count)]
    if info["q_order"]!=order or [record["q"] for record in info["packs"]]!=order:
        raise ValueError("Resident bank does not contain the complete original ordered q map")
    if sum(record["bytes"] for record in info["packs"])!=info["pack_bytes"]:
        raise ValueError("Resident archive file byte ledger does not close")
    return validate_resident_archive_identity({
        "resident_archive_manifest_sha256":file_sha(manifest),
        "resident_archive_math_sha256":info["identity_sha256"],
        "resident_archive_bytes":info["pack_bytes"],
        "resident_archive_q_count":q_count,
    })
STREAMED_PREDECESSOR_FIELDS = (
    "streamed_predecessor_case_id", "streamed_predecessor_source_sha",
    "streamed_predecessor_input_sha256", "streamed_predecessor_supervision_sha256",
    "streamed_predecessor_receipt_sha256", "streamed_predecessor_bank_descriptor_sha256",
    "streamed_predecessor_bank_math_sha256", "streamed_predecessor_committed_q",
    "streamed_predecessor_final_q_receipt_sha256",
)


def validate_streamed_predecessor_identity(document,previous_case):
    fields = {key:document[key] for key in STREAMED_PREDECESSOR_FIELDS}
    if fields["streamed_predecessor_case_id"]!=previous_case:
        raise ValueError("Q-wise input does not name the frozen predecessor streamed case")
    for key in STREAMED_PREDECESSOR_FIELDS:
        if key.endswith(("_sha","_sha256")):
            value = fields[key]
            wanted = 40 if key.endswith("_sha") else 64
            if not isinstance(value,str) or len(value)!=wanted or any(c not in "0123456789abcdef" for c in value):
                raise ValueError(f"Malformed frozen archive predecessor digest {key}")
    committed = fields["streamed_predecessor_committed_q"]
    if type(committed) is not int or not 0<committed<1280:
        raise ValueError("Q-wise continuation must bind a genuine partial predecessor bank")
    return fields


def streamed_predecessor_fields(runs_root,previous_case):
    """Bind old stopped service and its retained numerical q prefix, not a live owner."""
    from src.runners.gate_cd_shortwave_window import END_UTC, START_UTC

    runs = runs_root.resolve(strict=True)
    old = (runs/previous_case).resolve(strict=True)
    if old.parent!=runs or old.name!=previous_case:
        raise ValueError("Streamed predecessor output escaped its frozen run root")
    bank_parent = runs.parent/"factor_banks"
    bank = bank_parent/STREAMED_FACTOR_DIRECTORY
    if bank_parent.resolve(strict=True)!=bank_parent or bank.resolve(strict=True)!=bank:
        raise ValueError("Existing FFT bank does not use its canonical scope")
    filenames = ("supervision.json","streamed_bank_receipt.json","run_manifest.json","runtime_receipt.json")
    inventory = json.loads((old/"artifact_hashes.json").read_text())
    names = {}
    for name in filenames:
        artifact = old/name
        if artifact.resolve(strict=True)!=artifact:
            raise ValueError(f"Streamed predecessor artifact is not canonical: {name}")
        tracked = inventory[name]
        digest = file_sha(artifact)
        if tracked!={"bytes":artifact.stat().st_size,"sha256":digest}:
            raise ValueError(f"Streamed predecessor artifact does not match its terminal inventory: {name}")
        names[name] = digest
    supervision = json.loads((old/"supervision.json").read_text())
    old_run = json.loads((old/"run_manifest.json").read_text())
    old_bank = json.loads((old/"streamed_bank_receipt.json").read_text())
    actual_window = supervision["shortwave_window"]
    if (supervision["case_id"]!=previous_case or supervision["status"]!="CONTROLLED_STOP"
        or supervision["stop_reason"]!="controlled_stop:RuntimeError:host MemAvailable crossed 380 GiB reserve"
        or supervision["returncode"]!=15 or supervision["remaining_descendants"]!=[]
        or supervision["final_cgroup_swap_current_bytes"]!=0
        or (actual_window["start_utc"],actual_window["end_utc"])!=(START_UTC,END_UTC)
        or old_bank["stage"]!="setup" or old_bank["sweeps"]!=0
        or old_bank["cache_directory"]!=str(bank)
        or old_run["fft_factor_bank_directory"]!=str(bank)
        or any(old_run[k]!=supervision[k] for k in ("case_id","source_sha","input_sha256","shortwave_window"))):
        raise ValueError("Predecessor is not the terminal cleaned host-resource stop of this archived factor bank")
    producer = {"case_id":previous_case,"source_sha":supervision["source_sha"],
                "input_sha256":supervision["input_sha256"],"window":actual_window,
                "runtime_receipt_sha256":names["runtime_receipt.json"]}
    descriptor_path = bank/"identity.json"
    if descriptor_path.resolve(strict=True)!=descriptor_path:
        raise ValueError("FFT bank descriptor is outside the canonical directory")
    descriptor = json.loads(descriptor_path.read_text())
    if descriptor["producer"]!=producer or descriptor["identity_sha256"]!=old_bank["identity_sha256"]:
        raise ValueError("Bank scientific or producer identity coalesces incompatible runs")
    old_receipts = []
    for path in sorted(bank.glob("q_*.json")):
        receipt = json.loads(path.read_text())
        if receipt["producer"]!=producer:
            continue
        q = divmod(len(old_receipts),128)
        numerical = bank/f"q_{q[0]:04d}_{q[1]:04d}.npz"
        if (path.resolve(strict=True)!=path or receipt["identity_sha256"]!=descriptor["identity_sha256"]
                or receipt["q"]!=list(q) or receipt["filename"]!=numerical.name
                or path!=numerical.with_suffix(".json") or numerical.resolve(strict=True)!=numerical
                or numerical.stat().st_size!=receipt["bytes"]):
            raise ValueError(f"Stopped predecessor q archive prefix differs at q={q}")
        old_receipts.append(path)
    if old_bank["ready_q"]>len(old_receipts) or not old_receipts:
        raise ValueError("Retained q prefix is shorter than its last completed stage receipt")
    return validate_streamed_predecessor_identity({
        "streamed_predecessor_case_id":previous_case,
        "streamed_predecessor_source_sha":producer["source_sha"],
        "streamed_predecessor_input_sha256":producer["input_sha256"],
        "streamed_predecessor_supervision_sha256":names["supervision.json"],
        "streamed_predecessor_receipt_sha256":names["streamed_bank_receipt.json"],
        "streamed_predecessor_bank_descriptor_sha256":file_sha(descriptor_path),
        "streamed_predecessor_bank_math_sha256":descriptor["identity_sha256"],
        "streamed_predecessor_committed_q":len(old_receipts),
        "streamed_predecessor_final_q_receipt_sha256":file_sha(old_receipts[-1]),
    },previous_case)


def validate_continuation_identity(document, layered_case, selected_case, *, extra_restart_cases=()):
    fields = {key:document[key] for key in CONTINUATION_FIELDS}
    kind = fields["initial_donor_kind"]
    upstream = fields["initial_donor_case_id"]
    step = fields["initial_donor_step"]
    if kind=="layered_restart" and upstream in (layered_case,*extra_restart_cases):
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


def verified_checkpoint_choices(runs_root,layered_case,selected_case,*,extra_restart_cases=()):
    """Find terminal choices only; the worker will independently recompute b-A x0."""
    root = runs_root.resolve(strict=True)
    choices = []
    sources = [(layered_case,"layered_restart"),(selected_case,"selected_q_correction")]
    sources.extend((case,"layered_restart") for case in extra_restart_cases)
    for case, kind in sources:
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
            validate_continuation_identity(row,layered_case,selected_case,extra_restart_cases=extra_restart_cases)
            field = (run/filename).resolve(strict=True)
            if field.parent!=run.resolve() or file_sha(field)!=digest:
                raise ValueError("Saved chosen field fell outside its expected content identity")
            choices.append(row)
    if not choices:
        raise FileNotFoundError("No terminal archive with an independently audited physical field")
    return min(choices,key=lambda row:row["initial_expected_independent_residual"])
