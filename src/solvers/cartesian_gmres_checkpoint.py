"""Right GMRES with inspectable physical iterates at the natural restarts."""

import numpy as np
from scipy.sparse.linalg import gmres


def first_step_field(direction, image, rhs):
    """Least-squares solution on the first physical search direction, from zero."""
    denominator = np.vdot(image, image).real
    if denominator == 0.:
        return np.zeros_like(direction)
    return direction * (np.vdot(image, rhs) / denominator)


def solve_restart_cycles(operator, rhs, *, tolerance, restart, max_steps, report, evaluate):
    """Use the same global RHS, initial zero, restart and inner-step budget in SciPy."""
    coordinate = None
    completed = 0

    def count_inner(estimate):
        nonlocal completed
        completed += 1
        report(estimate)

    while completed < max_steps:
        before = completed
        count = min(restart, max_steps - completed)
        coordinate, info = gmres(operator, rhs, x0=coordinate, rtol=tolerance, atol=0.,
                                 restart=restart, maxiter=count, callback=count_inner,
                                 callback_type="legacy")
        # The final reconstruction is audited and saved by the outer solver.
        if info == 0 or completed == max_steps or completed == before:
            break
        evaluate(completed, coordinate)
        if completed - before < count:
            break
    return coordinate, 0 if info == 0 else max(1, completed)
