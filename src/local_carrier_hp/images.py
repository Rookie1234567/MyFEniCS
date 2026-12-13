"""Print resolution scientific plots of the true x-z cuts. Length unit um."""

import sys, json
from pathlib import Path
from sections import make
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.collections import PolyCollection
from matplotlib.patches import Patch


def render(source, target):
    target = Path(target)
    target.mkdir(exist_ok=True)
    make(source, target / "sections.json")
    data = json.loads((target / "sections.json").read_text())
    for name in ["TE", "TM"]:
        for method in ["hp", "joint"]:
            frames = data[name + method]
            choices = [
                (["P1", "P2", "P3"], ["#d8e9f9", "#67c5ac", "#f8ae4b"]),
                (
                    ["Unsplit", "1 split", "2 splits", "3+ splits"],
                    ["#eef2f5", "#96c7f2", "#317bc4", "#82419e"],
                ),
            ]
            if method == "joint":
                choices.append(
                    (
                        ["Inactive", "Up", "Down", "Horizontal"],
                        ["#eef2f5", "#3d8be1", "#f49d49", "#20987f"],
                    )
                )
            for mode, (labels, colors) in enumerate(choices):
                fig, axs = plt.subplots(2, 4, figsize=(14, 11))
                fig.subplots_adjust(
                    top=0.864, bottom=0.06, left=0.05, right=0.98, hspace=0.30, wspace=0.18
                )
                for j, (ax, f) in enumerate(zip(axs.flat, frames + [frames[0]])):
                    V = np.asarray(f["v"]) / 10000
                    V[:, 1] = 1.32 - V[:, 1]
                    faces = []
                    fills = []
                    for p, d, k, *ids in f["t"]:
                        faces.append(V[ids])
                        z = data["rays"][k][2]
                        index = [
                            2 if j == 7 else p - 1,
                            min(d, 3),
                            0 if k < 0 else 1 if z > 0 else 2 if z < 0 else 3,
                        ][mode]
                        fills.append(colors[index])
                    ax.add_collection(
                        PolyCollection(
                            faces, facecolors=fills, edgecolors="#536876", linewidths=0.32
                        )
                    )
                    ax.plot(
                        [0, 0.25, 0.25, 0.75, 0.75, 1], [0, 0, 1, 1, 0, 0], color="#101e2b", lw=1.4
                    )
                    ax.set(
                        xlim=(0, 1),
                        ylim=(-0.12, 1.32),
                        aspect="equal",
                        xticks=[0, 0.5, 1],
                        yticks=[0, 0.5, 1],
                    )
                    ax.tick_params(labelsize=8)
                    if j % 4 == 0:
                        ax.set_ylabel("z (µm)")
                    if j >= 4:
                        ax.set_xlabel("x (µm)")
                    tag = f"Step {j}" if j < 7 else "Uniform P3"
                    ax.set_title(
                        tag
                        + "    "
                        + str(f["n"])
                        + " tets    "
                        + str(f["dof"] if j < 7 else 16962)
                        + " DOFs",
                        fontsize=10,
                    )
                desc = ["Polynomial order", "Bisection depth", "Direction of local phase"][mode]
                fig.suptitle(
                    f"Granet  |  {name}  |  "
                    + ("Local hp" if method == "hp" else "Local carrier + hp")
                    + "  |  "
                    + desc,
                    fontsize=18,
                    y=0.98,
                )
                fig.legend(
                    handles=[Patch(color=c, label=l) for l, c in zip(labels, colors)],
                    loc="upper center",
                    bbox_to_anchor=(0.5, 0.94),
                    ncol=4,
                    frameon=False,
                )
                fig.text(
                    0.5,
                    0.007,
                    "y = 0.079 µm     |     Dark line = metal interface     |     Counts refer to the full 3D mesh",
                    ha="center",
                )
                fig.savefig(target / f"{name}-{method}-{'phk'[mode]}.png", dpi=180)
                plt.close(fig)


if __name__ == "__main__":
    render(*sys.argv[1:])
