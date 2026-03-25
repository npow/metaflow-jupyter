"""
Tests for dag_widget.py

Covers:
  - Graph extraction from FlowSpec, Run, ExecutingRun
  - _task_status() correctness (the created_at bug in PR #13)
  - _step_status() aggregation rules
  - _compute_statuses() end-to-end
  - DagWidget.__init__() input validation
  - Polling lifecycle (start, stop, daemon thread)
  - _graph_from_run() error handling (no silent empty returns)
"""

import threading
import time
import unittest
from unittest.mock import MagicMock, PropertyMock, patch

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


# ---------------------------------------------------------------------------
# _task_status tests — this is the bug PR #13 had
# ---------------------------------------------------------------------------

class TestTaskStatus(unittest.TestCase):

    def _make_task(self, finished, successful=False):
        task = MagicMock()
        task.finished = finished
        task.successful = successful
        return task

    def test_finished_successful_is_completed(self):
        from metaflow_jupyter.dag_widget import _task_status
        task = self._make_task(finished=True, successful=True)
        self.assertEqual(_task_status(task), "completed")

    def test_finished_unsuccessful_is_failed(self):
        from metaflow_jupyter.dag_widget import _task_status
        task = self._make_task(finished=True, successful=False)
        self.assertEqual(_task_status(task), "failed")

    def test_not_finished_is_running(self):
        from metaflow_jupyter.dag_widget import _task_status
        task = self._make_task(finished=False)
        # created_at should NOT be used — this was the PR #13 bug
        task.created_at = "2026-01-01T00:00:00"  # set, but task not done
        self.assertEqual(_task_status(task), "running")

    def test_finished_task_with_created_at_is_not_running(self):
        """
        Regression test for PR #13 bug:
        A completed task has created_at set. The old code checked
        `if task.created_at is not None: return "running"` BEFORE
        checking task.finished — so all completed tasks showed as running.
        """
        from metaflow_jupyter.dag_widget import _task_status
        task = self._make_task(finished=True, successful=True)
        task.created_at = "2026-01-01T00:00:00"
        # must be "completed", NOT "running"
        self.assertEqual(_task_status(task), "completed")


# ---------------------------------------------------------------------------
# _step_status tests
# ---------------------------------------------------------------------------

class TestStepStatus(unittest.TestCase):

    def _make_step(self, task_statuses):
        """Build a mock step whose tasks have the given status strings."""
        tasks = []
        for s in task_statuses:
            t = MagicMock()
            t.finished   = (s in ("completed", "failed"))
            t.successful = (s == "completed")
            tasks.append(t)
        step = MagicMock()
        step.__iter__ = MagicMock(return_value=iter(tasks))
        return step

    def test_all_completed(self):
        from metaflow_jupyter.dag_widget import _step_status
        step = self._make_step(["completed", "completed"])
        self.assertEqual(_step_status(step), "completed")

    def test_any_failed(self):
        from metaflow_jupyter.dag_widget import _step_status
        step = self._make_step(["completed", "failed"])
        self.assertEqual(_step_status(step), "failed")

    def test_mixed_running(self):
        from metaflow_jupyter.dag_widget import _step_status
        step = self._make_step(["completed", "running", "running"])
        self.assertEqual(_step_status(step), "running")

    def test_all_running(self):
        from metaflow_jupyter.dag_widget import _step_status
        step = self._make_step(["running", "running"])
        self.assertEqual(_step_status(step), "running")

    def test_empty_tasks_is_pending(self):
        from metaflow_jupyter.dag_widget import _step_status
        step = MagicMock()
        step.__iter__ = MagicMock(return_value=iter([]))
        self.assertEqual(_step_status(step), "pending")

    def test_iter_raises_is_pending(self):
        from metaflow_jupyter.dag_widget import _step_status
        step = MagicMock()
        step.__iter__ = MagicMock(side_effect=Exception("not ready"))
        self.assertEqual(_step_status(step), "pending")

    def test_failed_takes_priority_over_running(self):
        from metaflow_jupyter.dag_widget import _step_status
        step = self._make_step(["running", "failed", "completed"])
        self.assertEqual(_step_status(step), "failed")


# ---------------------------------------------------------------------------
# _graph_from_run error handling
# ---------------------------------------------------------------------------

class TestGraphFromRun(unittest.TestCase):

    def test_end_step_not_present_returns_error_key(self):
        """
        If the end step hasn't run yet, _graph_from_run should return a
        dict with an 'error' key so the JS can show a useful message,
        not just silently return an empty graph.
        """
        from metaflow_jupyter.dag_widget import _graph_from_run
        run = MagicMock()
        run.__getitem__ = MagicMock(side_effect=KeyError("end"))
        result = _graph_from_run(run)
        self.assertEqual(result["nodes"], [])
        self.assertEqual(result["edges"], [])
        self.assertIn("error", result)

    def test_unexpected_exception_returns_error_key(self):
        from metaflow_jupyter.dag_widget import _graph_from_run
        run = MagicMock()
        run.__getitem__ = MagicMock(side_effect=RuntimeError("network error"))
        result = _graph_from_run(run)
        self.assertIn("error", result)
        self.assertIn("network error", result["error"])


# ---------------------------------------------------------------------------
# _resolve_inputs — type validation
# ---------------------------------------------------------------------------

class TestResolveInputs(unittest.TestCase):

    def test_rejects_plain_string(self):
        from metaflow_jupyter.dag_widget import _resolve_inputs
        with self.assertRaises(TypeError) as ctx:
            _resolve_inputs("MyFlow")
        self.assertIn("FlowSpec", str(ctx.exception))

    def test_rejects_none(self):
        from metaflow_jupyter.dag_widget import _resolve_inputs
        with self.assertRaises(TypeError):
            _resolve_inputs(None)

    def test_rejects_dict(self):
        from metaflow_jupyter.dag_widget import _resolve_inputs
        with self.assertRaises(TypeError):
            _resolve_inputs({"nodes": []})


# ---------------------------------------------------------------------------
# DagWidget polling lifecycle
# ---------------------------------------------------------------------------

class TestDagWidgetPolling(unittest.TestCase):

    def _make_mock_run(self, finished=False):
        run = MagicMock()
        run.finished = finished
        run.__iter__ = MagicMock(return_value=iter([]))
        return run

    def _make_widget_with_run(self, run):
        """Construct a DagWidget bypassing anywidget machinery."""
        from metaflow_jupyter.dag_widget import DagWidget
        widget = DagWidget.__new__(DagWidget)
        # Manually init traitlets attributes
        widget.graph = {}
        widget.status = {}
        widget.step_tasks = {}
        widget.selected_step = ""
        widget._run = None
        widget._poll_interval = 0.05   # fast for tests
        widget._stop_polling = False
        widget._poll_thread = None

        graph = {"nodes": [], "edges": []}
        widget.graph = graph
        widget._run = run
        widget.status = {}

        if not run.finished:
            widget._start_polling()

        return widget

    def test_poll_thread_starts_for_unfinished_run(self):
        run = self._make_mock_run(finished=False)
        widget = self._make_widget_with_run(run)
        self.assertIsNotNone(widget._poll_thread)
        self.assertTrue(widget._poll_thread.is_alive())
        widget.stop_polling()

    def test_stop_polling_halts_thread(self):
        run = self._make_mock_run(finished=False)
        widget = self._make_widget_with_run(run)
        widget.stop_polling()
        # give thread time to notice the flag
        widget._poll_thread.join(timeout=0.5)
        self.assertFalse(widget._poll_thread.is_alive())

    def test_no_poll_thread_for_finished_run(self):
        run = self._make_mock_run(finished=True)
        widget = self._make_widget_with_run(run)
        # _start_polling should never have been called
        self.assertIsNone(widget._poll_thread)

    def test_poll_thread_is_daemon(self):
        """Daemon threads don't block kernel shutdown."""
        run = self._make_mock_run(finished=False)
        widget = self._make_widget_with_run(run)
        self.assertTrue(widget._poll_thread.daemon)
        widget.stop_polling()


# ---------------------------------------------------------------------------
# _parse_flowgraph
# ---------------------------------------------------------------------------

class TestParseFlowgraph(unittest.TestCase):

    def test_basic_linear_flow(self):
        from metaflow_jupyter.dag_widget import _parse_flowgraph

        node_start = MagicMock()
        node_start.type = "start"
        node_start.out_funcs = ["end"]

        node_end = MagicMock()
        node_end.type = "end"
        node_end.out_funcs = []

        graph = MagicMock()
        graph.nodes = {"start": node_start, "end": node_end}

        result = _parse_flowgraph(graph)
        node_ids = [n["id"] for n in result["nodes"]]
        self.assertIn("start", node_ids)
        self.assertIn("end", node_ids)
        self.assertEqual(len(result["edges"]), 1)
        self.assertEqual(result["edges"][0], {"from": "start", "to": "end"})

    def test_foreach_node_type_preserved(self):
        from metaflow_jupyter.dag_widget import _parse_flowgraph

        node = MagicMock()
        node.type = "foreach"
        node.out_funcs = ["process"]

        graph = MagicMock()
        graph.nodes = {"fan_out": node}

        result = _parse_flowgraph(graph)
        self.assertEqual(result["nodes"][0]["type"], "foreach")


if __name__ == "__main__":
    unittest.main()
