"""Check the sealed loops and transfer of independently selected local labels."""

from pathlib import Path
import numpy as np, json, sys
from cases import model
from score import report


def validate(root):
    root = Path(root)
    report(root)
    for path in root.glob("*/*/log.json"):
        records = json.loads(path.read_text())
        f = model(path.parent.parent.name, "direct")
        prev = None
        for j, r in enumerate(records):
            z = np.load(path.with_name(f"step{j:02}.npz"))
            assert r["step"] == j and r["res"] < 1.0e-7 and (r["dual"] or 0) < 1.0e-7
            if j:
                assert records[j - 1]["expected"] == r["ndof"]
            if "label" in z:
                lab = z["label"]
                active = lab >= 0
                k = np.sqrt(f.material[z["M"]]).real[:, None] * f.k * z["rays"][lab]
                k[~active] = 0
                assert np.allclose(z["kcell"], k)
                assert r["ndof"] == r["base"] + r["skin"] + 3 * active.sum()
                assert r["active"] == active.sum()
                if prev is not None:
                    pid = prev["next_parent"]
                    assert np.array_equal(lab, prev["next_label"])
                    assert np.array_equal(lab, np.where(prev["chosen"][pid], prev["best"][pid], -1))
                    assert np.array_equal(prev["M"][pid], z["M"])
                    assert np.array_equal(prev["P"][pid] + (prev["action"][pid] == 1), z["P"])
                    assert np.array_equal(
                        prev["depth"][pid] + (prev["action"][pid] == 2), z["depth"]
                    )
                    assert not np.any(prev["chosen"] & (prev["action"] == 2))
                prev = z
    print("PASS", root)


if __name__ == "__main__":
    validate(sys.argv[1])
