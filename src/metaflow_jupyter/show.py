"""Inline artifact rendering for Metaflow via %mf_show magic."""

import json

from IPython.core.magic import magics_class, line_magic, Magics
from IPython.core.magic_arguments import magic_arguments, argument
from IPython.display import display, HTML


USAGE = """\
Usage:
  %mf_show FlowName/RunID/StepName artifact_name   (full pathspec)
  %mf_show latest step_name.artifact_name           (latest run shorthand)
  %mf_show step_name.artifact_name                  (minimal shorthand)"""


class ArtifactResolutionError(Exception):
    """Raised when an artifact cannot be resolved from user input."""


# ---------------------------------------------------------------------------
# Pathspec resolution
# ---------------------------------------------------------------------------

def _get_flow(flow_name):
    """Wrap ``Flow(flow_name)`` with a user-friendly error."""
    try:
        from metaflow import Flow
        return Flow(flow_name)
    except Exception as exc:
        raise ArtifactResolutionError(
            f"Flow '{flow_name}' not found. Check the name and your "
            f"Metaflow namespace. (Details: {exc})"
        ) from exc


def _fetch_artifact_from_step(step, artifact_name):
    """Return the artifact value from *step*'s latest task."""
    task = step.task
    available = [a.id if hasattr(a, "id") else str(a) for a in task.artifacts]
    if artifact_name not in available:
        raise ArtifactResolutionError(
            f"Artifact '{artifact_name}' not found in task {task.pathspec}. "
            f"Available artifacts: {', '.join(sorted(available))}"
        )
    return getattr(task.data, artifact_name)


def _resolve_pathspec(pathspec, artifact_name):
    """Resolve *Form 1*: ``FlowName/RunID/StepName artifact_name``."""
    parts = pathspec.split("/")
    if len(parts) != 3:
        raise ArtifactResolutionError(
            f"Pathspec must have exactly 3 parts (Flow/Run/Step), "
            f"got: '{pathspec}'"
        )
    flow_name, run_id, step_name = parts

    flow = _get_flow(flow_name)

    if run_id == "latest":
        run = flow.latest_run
        if run is None:
            raise ArtifactResolutionError(
                f"Flow '{flow_name}' has no runs."
            )
    else:
        try:
            run = flow[run_id]
        except Exception as exc:
            raise ArtifactResolutionError(
                f"Run '{run_id}' not found in flow '{flow_name}'. "
                f"(Details: {exc})"
            ) from exc

    available_steps = [s.id for s in run.steps()]
    if step_name not in available_steps:
        raise ArtifactResolutionError(
            f"Step '{step_name}' not found in run {run.pathspec}. "
            f"Available steps: {', '.join(sorted(available_steps))}"
        )
    step = run[step_name]
    return artifact_name, _fetch_artifact_from_step(step, artifact_name)


def _resolve_latest(dot_ref, user_ns):
    """Resolve *Forms 2 & 3*: ``[latest] step.artifact``."""
    if "." not in dot_ref:
        raise ArtifactResolutionError(
            f"Cannot parse '{dot_ref}'. Expected 'step_name.artifact_name'.\n"
            + USAGE
        )
    step_name, artifact_name = dot_ref.split(".", 1)

    # Determine the run to use
    run = None
    if "_mf_last_run" in user_ns:
        run = user_ns["_mf_last_run"]
    elif "_mf_flow_name" in user_ns:
        flow = _get_flow(user_ns["_mf_flow_name"])
        run = flow.latest_run
        if run is None:
            raise ArtifactResolutionError(
                f"Flow '{user_ns['_mf_flow_name']}' has no runs."
            )
    else:
        try:
            import metaflow as _mf
            flows = list(_mf.Metaflow())
            if not flows:
                raise ArtifactResolutionError(
                    "No flows found in the current Metaflow namespace."
                )
            flow = flows[0]
            run = flow.latest_run
            if run is None:
                raise ArtifactResolutionError(
                    f"Flow '{flow.pathspec}' has no runs."
                )
        except ImportError:
            raise ArtifactResolutionError(
                "Metaflow is not installed. Install it with: pip install metaflow"
            )

    available_steps = [s.id for s in run.steps()]
    if step_name not in available_steps:
        raise ArtifactResolutionError(
            f"Step '{step_name}' not found in run {run.pathspec}. "
            f"Available steps: {', '.join(sorted(available_steps))}"
        )
    step = run[step_name]
    return artifact_name, _fetch_artifact_from_step(step, artifact_name)


def resolve_artifact(line, user_ns):
    """Parse *line* and return ``(artifact_name, value)``.

    Supports three forms – see module-level ``USAGE`` string.
    """
    import importlib.util
    if importlib.util.find_spec("metaflow") is None:
        raise ArtifactResolutionError(
            "Metaflow is not installed. Install it with: pip install metaflow"
        )

    tokens = line.strip().split()
    if not tokens:
        raise ArtifactResolutionError(USAGE)

    # Form 1: FlowName/RunID/StepName artifact_name
    if "/" in tokens[0]:
        if len(tokens) < 2:
            raise ArtifactResolutionError(
                f"Missing artifact name after pathspec '{tokens[0]}'.\n"
                + USAGE
            )
        return _resolve_pathspec(tokens[0], tokens[1])

    # Form 2: latest step.artifact
    if tokens[0] == "latest":
        if len(tokens) < 2:
            raise ArtifactResolutionError(
                "Missing step.artifact after 'latest'.\n" + USAGE
            )
        return _resolve_latest(tokens[1], user_ns)

    # Form 3: step.artifact
    if "." in tokens[0]:
        return _resolve_latest(tokens[0], user_ns)

    raise ArtifactResolutionError(
        f"Cannot parse input: '{line.strip()}'.\n" + USAGE
    )


# ---------------------------------------------------------------------------
# Type-aware rendering
# ---------------------------------------------------------------------------

def render_artifact(name, value):
    """Display *value* inline using IPython rich display."""
    # 1. pandas DataFrame
    try:
        import pandas as pd
        if isinstance(value, pd.DataFrame):
            display(HTML(f"<h4>{name}</h4>" + value.to_html()))
            return
    except ImportError:
        pass

    # 2. matplotlib Figure
    try:
        import matplotlib.figure
        if isinstance(value, matplotlib.figure.Figure):
            import io
            from IPython.display import Image
            buf = io.BytesIO()
            value.savefig(buf, format="png", bbox_inches="tight")
            buf.seek(0)
            display(Image(data=buf.getvalue()))
            return
    except ImportError:
        pass

    # 3. numpy ndarray
    try:
        import numpy as np
        if isinstance(value, np.ndarray):
            header = f"ndarray  shape={value.shape}  dtype={value.dtype}"
            if value.size <= 20:
                body = repr(value)
            else:
                body = repr(value.flat[:5]) + " ..."
            display(HTML(f"<pre>{header}\n{body}</pre>"))
            return
    except ImportError:
        pass

    # 4. dict / list → JSON
    if isinstance(value, (dict, list)):
        rendered = json.dumps(value, indent=2, default=str)
        display(HTML(f"<h4>{name}</h4><pre>{rendered}</pre>"))
        return

    # 5. Fallback
    display(HTML(f"<h4>{name}</h4><pre>{repr(value)}</pre>"))


# ---------------------------------------------------------------------------
# IPython magic class
# ---------------------------------------------------------------------------

@magics_class
class MfShowMagics(Magics):
    """Magics for inspecting Metaflow artifacts inline."""

    @magic_arguments()
    @argument("args", nargs="*", help="Pathspec and/or artifact reference")
    @line_magic
    def mf_show(self, line):
        """Fetch and render a Metaflow artifact inline.

        Examples::

            %mf_show MyFlow/latest/train model
            %mf_show latest train.model
            %mf_show train.model
        """
        try:
            name, value = resolve_artifact(line, self.shell.user_ns)
        except ArtifactResolutionError as exc:
            print(f"Error: {exc}")
            return
        render_artifact(name, value)
