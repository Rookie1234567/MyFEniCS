"""Print one content-bound continuation DAT for the best available terminal field."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0,str(ROOT))

from src.runners.gate_cd_cartesian_shortwave import (
    LAYERED_CASE, QWISE_STRATEGY, RESIDENT_ARCHIVE_MODE, STREAMED_EXISTING_MODE,
)
from src.runners.gate_cd_physical_continuation import (
    resident_archive_fields, streamed_predecessor_fields, verified_checkpoint_choices,
)
from src.runners.gate_cd_shortwave_window import (
    CONTINUATION_CASE, RESIDENT_ARCHIVE_CASE, SELECTED_CASE, STREAMED_BANK_CASE,
    STREAMED_EXISTING_CASE, STREAMED_QREFINE_CASE,
)


def render_input(runs_root, *, streamed_bank=False, streamed_q_refine=False, resident_archive=False,
                 streamed_existing_archive=False):
    if sum((streamed_bank,streamed_q_refine,resident_archive,streamed_existing_archive))>1:
        raise ValueError("Continuation storage variants are mutually exclusive")
    directory = runs_root.resolve(strict=True)/LAYERED_CASE
    final = directory/"run_summary.json"
    if final.is_file() and json.loads(final.read_text()).get("official_result") is True:
        raise ValueError("An official original-grid field already exists in the layered run")
    complete_archive = resident_archive or streamed_existing_archive
    if complete_archive:
        predecessor = runs_root.resolve(strict=True)/STREAMED_QREFINE_CASE
        final = predecessor/"run_summary.json"
        if final.is_file() and json.loads(final.read_text()).get("official_result") is True:
            raise ValueError("The current stream already produced an official field")
        adoption = verified_checkpoint_choices(runs_root,STREAMED_QREFINE_CASE,SELECTED_CASE)
        previous = json.loads((predecessor/"run_manifest.json").read_text())["initial_expected_independent_residual"]
        if (adoption["initial_donor_case_id"]!=STREAMED_QREFINE_CASE
                or not adoption["initial_expected_independent_residual"]<previous):
            raise ValueError("Complete archive continuation needs a terminal independently improved streamed field")
        archive = resident_archive_fields(runs_root)
    else:
        adoption = verified_checkpoint_choices(runs_root,LAYERED_CASE,SELECTED_CASE)
    path = ROOT/f"input/pstddm_p6_convergence_workstation/{LAYERED_CASE}.dat"
    source = path.read_text(encoding="utf-8")
    old = f'case_id = "{LAYERED_CASE}"'
    if source.count(old)!=1:
        raise ValueError("Layered input identity was not explicit")
    if complete_archive:
        next_case = RESIDENT_ARCHIVE_CASE if resident_archive else STREAMED_EXISTING_CASE
    elif streamed_q_refine:
        next_case = STREAMED_QREFINE_CASE
    else:
        next_case = STREAMED_BANK_CASE if streamed_bank else CONTINUATION_CASE
    result = source.replace(old,f'case_id = "{next_case}"').rstrip()+"\n"
    result += "".join(f"{name} = {json.dumps(value,allow_nan=False)}\n"
                      for name,value in adoption.items())
    if streamed_bank or streamed_q_refine:
        result += 'factor_bank_mode = "streamed_exact_per_q_archive_v1"\n'
    if streamed_q_refine:
        result += f'background_refinement_strategy = "{QWISE_STRATEGY}"\n'
        predecessor = streamed_predecessor_fields(runs_root,STREAMED_BANK_CASE)
        result += "".join(f"{name} = {json.dumps(value,allow_nan=False)}\n"
                          for name,value in predecessor.items())
    if complete_archive:
        mode = RESIDENT_ARCHIVE_MODE if resident_archive else STREAMED_EXISTING_MODE
        result += f'factor_bank_mode = "{mode}"\n'
        result += "".join(f"{name} = {json.dumps(value,allow_nan=False)}\n"
                          for name,value in archive.items())
    return result


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs-root",type=Path,required=True)
    option = parser.add_mutually_exclusive_group()
    option.add_argument("--streamed-bank",action="store_true")
    option.add_argument("--streamed-q-refine",action="store_true")
    option.add_argument("--resident-archive",action="store_true")
    option.add_argument("--streamed-existing-archive",action="store_true")
    args = parser.parse_args()
    print(render_input(args.runs_root,streamed_bank=args.streamed_bank,
                       streamed_q_refine=args.streamed_q_refine,resident_archive=args.resident_archive,
                       streamed_existing_archive=args.streamed_existing_archive),end="")
