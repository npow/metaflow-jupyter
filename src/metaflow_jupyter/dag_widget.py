"""DagWidget - interactive Metaflow DAG visualization for Jupyter notebooks."""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from .dag import compute_layout, extract_graph

try:
    import anywidget
    import traitlets as t

    class DagWidget(anywidget.AnyWidget):
        """
        Interactive DAG visualization widget for Metaflow flows.

        Usage::

            # Static view from a FlowSpec class
            DagWidget(MyFlow)

            # Live view from an executing run
            run = Runner("flow.py").run()
            DagWidget(run)
        """

        _esm = (Path(__file__).parent / "dag_widget.js").read_text(encoding="utf-8")

        nodes: t.List = t.List(default_value=[]).tag(sync=True)
        edges: t.List = t.List(default_value=[]).tag(sync=True)
        status: t.Dict = t.Dict(default_value={}).tag(sync=True)
        selected_node: t.Unicode = t.Unicode(default_value="").tag(sync=True)

        def __init__(
            self,
            flow_or_run: Any = None,
            poll_interval: float = 2.0,
            **kwargs: Any,
        ) -> None:
            super().__init__(**kwargs)
            self._stop_event = threading.Event()
            self._poll_thread: threading.Thread | None = None
            self._run_ref: Any = None

            if flow_or_run is not None:
                self._load(flow_or_run, poll_interval)

        def _load(self, flow_or_run: Any, poll_interval: float) -> None:
            try:
                from metaflow.flowspec import FlowSpec
                is_static = (
                    isinstance(flow_or_run, type)
                    and issubclass(flow_or_run, FlowSpec)
                )
            except ImportError:
                is_static = False

            raw_nodes, edges = extract_graph(flow_or_run)
            self.nodes = compute_layout(raw_nodes, edges)
            self.edges = edges

            if not is_static:
                self._run_ref = flow_or_run
                self._start_polling(poll_interval)

        def _start_polling(self, interval: float) -> None:
            self._stop_event.clear()
            self._poll_thread = threading.Thread(
                target=self._poll_loop,
                args=(interval,),
                daemon=True,
                name="DagWidget-poller",
            )
            self._poll_thread.start()

        def _poll_loop(self, interval: float) -> None:
            while not self._stop_event.wait(interval):
                try:
                    self._refresh_status()
                    run = self._resolve_run()
                    if run is not None and getattr(run, "finished", False):
                        self._refresh_status()
                        break
                except Exception:
                    pass

        def _resolve_run(self) -> Any:
            """Unwrap ExecutingRun to a plain Run if needed."""
            ref = self._run_ref
            if ref is None:
                return None
            return ref.run if hasattr(ref, "run") else ref

        def _refresh_status(self) -> None:
            run = self._resolve_run()
            if run is None:
                return
            new_status: dict[str, str] = {}
            try:
                for step in run.steps():
                    tasks = list(step.tasks())
                    if not tasks:
                        new_status[step.id] = "pending"
                        continue
                    statuses = [self._task_status(task) for task in tasks]
                    if "failed" in statuses:
                        new_status[step.id] = "failed"
                    elif "running" in statuses:
                        new_status[step.id] = "running"
                    elif all(s == "completed" for s in statuses):
                        new_status[step.id] = "completed"
                    else:
                        new_status[step.id] = "pending"
            except Exception:
                pass
            self.status = new_status

        @staticmethod
        def _task_status(task: Any) -> str:
            try:
                if task.failed:
                    return "failed"
                if task.successful:
                    return "completed"
                if task.finished:
                    return "completed"
            except Exception:
                pass
            return "running"

        def stop_polling(self) -> None:
            """Stop the background status polling thread."""
            self._stop_event.set()

        def __del__(self) -> None:
            self.stop_polling()

except ImportError:

    class DagWidget:  # type: ignore[no-redef]
        """Placeholder raised when anywidget is not installed."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise ImportError(
                "anywidget is required for DagWidget.\n"
                "Install it with:  pip install 'metaflow-jupyter[widgets]'"
            )
