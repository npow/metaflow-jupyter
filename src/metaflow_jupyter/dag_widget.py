"""
DagWidget — inline DAG visualization for Metaflow flows.

Accepts three input types:
  - FlowSpec subclass  → static view of flow structure
  - metaflow.Run       → completed run with final step statuses
  - ExecutingRun       → live run; polls for status updates in background

Design notes:
  - Built on anywidget so it works in Jupyter Lab, VS Code, and Colab
    without platform-specific extensions.
  - foreach steps render as a single node (one node per step, not per
    task) — rendering one SVG node per task would kill browser
    performance on large foreach fans.
  - Live polling runs in a daemon thread so it never blocks the kernel
    and is automatically cleaned up on kernel shutdown.
  - _task_status() uses task.finished + task.successful, NOT
    created_at (which is set even for completed tasks and gives wrong
    "running" reads on finished tasks).
"""

from __future__ import annotations

import pathlib
import threading
import time
from typing import Any

import anywidget
import traitlets

_STATIC = pathlib.Path(__file__).parent / "static"

# ---------------------------------------------------------------------------
# Graph extraction helpers
# ---------------------------------------------------------------------------

def _parse_flowgraph(graph) -> dict:
    """Extract nodes + edges from a FlowGraph object (FlowSpec path)."""
    nodes = []
    edges = []
    for name, node in graph.nodes.items():
        nodes.append({"id": name, "type": node.type})
        for nxt in node.out_funcs:
            edges.append({"from": name, "to": nxt})
    return {"nodes": nodes, "edges": edges}


def _parse_graph_info(graph_info: dict) -> dict:
    """Extract nodes + edges from _graph_info artifact (Run path)."""
    steps_info = graph_info.get("steps_info", {})
    nodes = []
    edges = []
    for name, info in steps_info.items():
        nodes.append({"id": name, "type": info.get("type", "linear")})
        for nxt in info.get("next", []):
            edges.append({"from": name, "to": nxt})
    return {"nodes": nodes, "edges": edges}


def _graph_from_run(run) -> dict:
    """
    Get graph from a completed or in-progress Run via the _graph_info
    artifact stored on the end task.

    Falls back to an empty graph with a clear error key so the JS side
    can render a "graph unavailable" state instead of a blank widget.
    """
    try:
        graph_info = run["end"].task["_graph_info"].data
        return _parse_graph_info(graph_info)
    except KeyError:
        # end step hasn't run yet — flow is still in progress
        return {"nodes": [], "edges": [], "error": "end_step_pending"}
    except Exception as exc:
        return {"nodes": [], "edges": [], "error": str(exc)}


# ---------------------------------------------------------------------------
# Status helpers — correct implementation
# ---------------------------------------------------------------------------

def _task_status(task) -> str:
    """
    Derive task status from task.finished and task.successful.

    DO NOT use task.created_at to infer "running" — created_at is set
    for all tasks including completed ones, which causes completed tasks
    to incorrectly show as "running".
    """
    if task.finished:
        return "completed" if task.successful else "failed"
    # task exists but hasn't finished — it's either queued or running.
    # Metaflow doesn't expose a "queued" state via the Client API, so
    # we use "running" for all unfinished tasks that have been created.
    return "running"


def _step_status(step) -> str:
    """
    Aggregate individual task statuses into a single step status.

    Rules (in priority order):
      1. Any task failed → step is failed
      2. All tasks completed → step is completed
      3. Any task running or completed → step is running (partial progress)
      4. Otherwise → pending
    """
    try:
        tasks = list(step)
    except Exception:
        return "pending"

    if not tasks:
        return "pending"

    statuses = [_task_status(t) for t in tasks]

    if "failed" in statuses:
        return "failed"
    if all(s == "completed" for s in statuses):
        return "completed"
    if any(s in ("running", "completed") for s in statuses):
        return "running"
    return "pending"


def _compute_statuses(run) -> dict[str, str]:
    """Return {step_name: status} for all steps in a run."""
    result = {}
    try:
        for step in run:
            result[step.id] = _step_status(step)
    except Exception:
        pass
    return result


def _run_finished(run) -> bool:
    try:
        return bool(run.finished)
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Input resolution
# ---------------------------------------------------------------------------

def _resolve_inputs(source) -> tuple[dict, Any]:
    """
    Accept FlowSpec class, Run, or ExecutingRun.
    Returns (graph_dict, run_or_None).
    Raises TypeError with a helpful message for anything else.
    """
    # ExecutingRun must be checked before Run because ExecutingRun
    # wraps a Run and isinstance(executing_run, Run) may be True
    # depending on the Metaflow version.
    try:
        from metaflow.runner.metaflow_runner import ExecutingRun
        if isinstance(source, ExecutingRun):
            run = source.run
            return _graph_from_run(run), run
    except ImportError:
        pass

    try:
        from metaflow import Run
        if isinstance(source, Run):
            return _graph_from_run(source), source
    except ImportError:
        pass

    try:
        from metaflow import FlowSpec
        from metaflow.graph import FlowGraph
        if isinstance(source, type) and issubclass(source, FlowSpec):
            return _parse_flowgraph(FlowGraph(source)), None
    except ImportError:
        pass

    raise TypeError(
        f"DagWidget expects a FlowSpec class, a metaflow.Run, or an "
        f"ExecutingRun — got {type(source).__name__!r}.\n"
        f"Example usage:\n"
        f"  DagWidget(MyFlow)          # static view\n"
        f"  DagWidget(run)             # completed run\n"
        f"  DagWidget(executing_run)   # live run with polling"
    )


# ---------------------------------------------------------------------------
# Widget
# ---------------------------------------------------------------------------

class DagWidget(anywidget.AnyWidget):
    """
    Interactive DAG visualization widget for Metaflow flows.

    Parameters
    ----------
    source : FlowSpec subclass | metaflow.Run | ExecutingRun
        The flow to visualize.
    poll_interval : float
        Seconds between status polls for live runs. Default 2.0.

    Examples
    --------
    Static view from a FlowSpec::

        from metaflow_jupyter import DagWidget
        DagWidget(MyFlow)

    Live view from a running flow::

        run = await runner.async_run()
        DagWidget(run)          # updates as steps complete
    """

    _esm = (_STATIC / "dag_widget.js").read_text()
    _css = (_STATIC / "dag_widget.css").read_text()

    # Synced to JS frontend
    graph = traitlets.Dict({}).tag(sync=True)
    status = traitlets.Dict({}).tag(sync=True)
    step_tasks = traitlets.Dict({}).tag(sync=True)
    selected_step = traitlets.Unicode("").tag(sync=True)

    _run = None
    _poll_interval: float = 2.0
    _stop_polling: bool = False
    _poll_thread: threading.Thread | None = None

    def __init__(self, source, poll_interval: float = 2.0, **kwargs):
        super().__init__(**kwargs)
        self._poll_interval = poll_interval

        graph, run = _resolve_inputs(source)
        self.graph = graph
        self._run = run

        if run is not None:
            self.status = _compute_statuses(run)
            if not _run_finished(run):
                self._start_polling()

    def _start_polling(self):
        """
        Start a background daemon thread that polls run status every
        poll_interval seconds. Stops automatically when the run finishes
        or stop_polling() is called.

        Using a daemon thread means the thread is automatically killed
        when the kernel shuts down — no cleanup needed.
        """
        self._stop_polling = False

        def _poll():
            while not self._stop_polling:
                time.sleep(self._poll_interval)
                if self._run is None:
                    break
                try:
                    self.status = _compute_statuses(self._run)
                    if _run_finished(self._run):
                        break
                except Exception:
                    break

        self._poll_thread = threading.Thread(target=_poll, daemon=True)
        self._poll_thread.start()

    def stop_polling(self):
        """Stop the background polling thread. Call this if you want to
        freeze the widget's status view before the run has finished."""
        self._stop_polling = True

    @traitlets.observe("selected_step")
    def _on_step_selected(self, change):
        """
        When the user clicks a step node in the JS frontend, populate
        step_tasks with task details for that step so the detail panel
        can render them.
        """
        step_name = change["new"]
        if not step_name or self._run is None:
            self.step_tasks = {}
            return

        try:
            step = self._run[step_name]
            tasks = []
            for task in step:
                tasks.append({
                    "task_id": task.id,
                    "index": task.index,
                    "status": _task_status(task),
                    "finished_at": str(task.finished_at) if task.finished_at else None,
                })
            self.step_tasks = {"step": step_name, "tasks": tasks}
        except Exception:
            self.step_tasks = {}
