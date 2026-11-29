"""Print one content-bound continuation DAT for the best available terminal field."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0,str(ROOT))

from src.runners.gate_cd_cartesian_shortwave import LAYERED_CASE
from src.runners.gate_cd_physical_continuation import verified_checkpoint_choices
from src.runners.gate_cd_shortwave_window import CONTINUATION_CASE, SELECTED_CASE, STREAMED_BANK_CASE


def render_input(runs_root, *, streamed_bank=False):
    directory = runs_root.resolve(strict=True)/LAYERED_CASE
    final = directory/"run_summary.json"
    if final.is_file() and json.loads(final.read_text()).get("official_result") is True:
        raise ValueError("An official original-grid field already exists in the layered run")
    adoption = verified_checkpoint_choices(runs_root,LAYERED_CASE,SELECTED_CASE)
    path = ROOT/f"input/pstddm_p6_convergence_workstation/{LAYERED_CASE}.dat"
    source = path.read_text(encoding="utf-8")
    old = f'case_id = "{LAYERED_CASE}"'
    if source.count(old)!=1:
        raise ValueError("Layered input identity was not explicit")
    next_case = STREAMED_BANK_CASE if streamed_bank else CONTINUATION_CASE
    result = source.replace(old,f'case_id = "{next_case}"').rstrip()+"\n"
    result += "".join(f"{name} = {json.dumps(value,allow_nan=False)}\n"
                      for name,value in adoption.items())
    if streamed_bank:
        result += 'factor_bank_mode = "streamed_exact_per_q_archive_v1"\n'
    return result


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs-root",type=Path,required=True)
    parser.add_argument("--streamed-bank",action="store_true")
    args = parser.parse_args()
    print(render_input(args.runs_root,streamed_bank=args.streamed_bank),end="")
