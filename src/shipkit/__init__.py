"""shipkit: a pipeline that drives Claude through a TDD workflow."""

__version__ = "0.1.0"


def ship_command() -> str:
    """How the user started shipkit, for "run this next" hints.

    run.sh sets SHIPKIT_LAUNCHER to its own path; otherwise it is the `ship` script.
    """
    import os
    import shlex

    launcher = os.environ.get("SHIPKIT_LAUNCHER")
    return shlex.quote(launcher) if launcher else "ship"
