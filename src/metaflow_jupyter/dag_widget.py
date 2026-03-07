from __future__ import annotations

import pathlib
import threading
import time
from typing import TYPE_CHECKING, Any

import anywidget
import traitlets

if TYPE_CHECKING:
    from metaflow import FlowSpec, Run
    from metaflow.runner.metaflow_runner import ExecutingRun

_STATIC = pathlib.Path(__file__).parent / "static"


def _parse_flowgraph(graph) -> dict:
    nodes = []
    edges = []
    for name, node in graph.nodes.items():
        nodes.append({"id": name, "type": node.type})
        for nxt in node.out_funcs:
            edges.append({"from": name, "to": nxt})
    return {"nodes": nodes, "edges": edges}


def _parse_graph_info(graph_info: dict) -> dict:
    steps_info = graph_info.get("steps_info", {})
    nodes = []
    edges = []
    for name, info in steps_info.items():
        nodes.append({"id": name, "type": info.get("type", "linear")})
        for nxt in info.get("next", []):
            edges.append({"from": name, "to": nxt})
    return {"nodes": nodes, "edges": edges}


def _task_status(task) -> str:
    if not task.finished:
        try:
            if task.created_at is not None:
                return "running"
        except Exception:
            pass
        return "pending"
    if task.successful:
        return "completed"
    return "failed"


def _step_status(step) -> str:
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
    result = {}
    try:
        for step in run:
            result[step.id] = _step_status(step)
    except Exception:
        pass
    return result


def _resolve_inputs(source) -> tuple[dict, Any]:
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
        f"DagWidget expects a FlowSpec class, a Run, or an ExecutingRun; got {type(source)}"
    )


def _graph_from_run(run) -> dict:
    try:
        graph_info = run["end"].task["_graph_info"].data
        return _parse_graph_info(graph_info)
    except Exception:
        pass
    return {"nodes": [], "edges": []}


def _run_finished(run) -> bool:
    try:
        return bool(run.finished)
    except Exception:
        return False


class DagWidget(anywidget.AnyWidget):
    """interactive dag widget for metaflow flows.

    accepts a FlowSpec class, a Run, or an ExecutingRun.
    live updates automatically when passed a run that isn't finished yet.
    """

    _esm = (_STATIC / "dag_widget.js").read_text()
    _css = (_STATIC / "dag_widget.css").read_text()

    graph = traitlets.Dict({}).tag(sync=True)
    status = traitlets.Dict({}).tag(sync=True)
    step_tasks = traitlets.Dict({}).tag(sync=True)
    selected_step = traitlets.Unicode("").tag(sync=True)

    _run = None
    _poll_interval: float = 2.0
    _stop_polling: bool = False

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
        self._stop_polling = False

        def poll():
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

        threading.Thread(target=poll, daemon=True).start()

    def stop_polling(self):
        self._stop_polling = True

    @traitlets.observe("selected_step")
    def _on_step_selected(self, change):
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
