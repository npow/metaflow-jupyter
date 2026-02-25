"""Tests for metaflow_jupyter.show — %mf_show magic."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from metaflow_jupyter.show import (
    ArtifactResolutionError,
    MfShowMagics,
    USAGE,
    render_artifact,
    resolve_artifact,
    _resolve_latest,
    _resolve_pathspec,
)


# ---------------------------------------------------------------------------
# Mock helpers
# ---------------------------------------------------------------------------

def _make_task(artifacts: dict, pathspec="Flow/123/step/456"):
    """Return a mock Task whose ``.data.<name>`` returns the values."""
    data = SimpleNamespace(**artifacts)
    task = MagicMock()
    task.pathspec = pathspec
    task.data = data
    task.artifacts = list(artifacts.keys())
    return task


def _make_step(artifacts: dict, step_name="train"):
    """Return a mock Step with a single task."""
    task = _make_task(artifacts, pathspec=f"Flow/123/{step_name}/456")
    step = MagicMock()
    step.id = step_name
    step.task = task
    return step


def _make_run(steps: dict, pathspec="Flow/123"):
    """Return a mock Run.

    *steps* maps step-name → dict of artifacts.
    """
    step_objects = {}
    step_mocks = []
    for name, artifacts in steps.items():
        s = _make_step(artifacts, step_name=name)
        step_objects[name] = s
        step_mocks.append(s)

    run = MagicMock()
    run.pathspec = pathspec
    run.__getitem__ = lambda self, k: step_objects[k]
    run.steps = lambda: step_mocks
    return run


def _make_flow(name, run):
    """Return a mock Flow with a single run."""
    flow = MagicMock()
    flow.pathspec = name
    flow.latest_run = run
    flow.__getitem__ = lambda self, k: run  # any run-id → same run
    return flow


# ---------------------------------------------------------------------------
# TestResolveArtifact — dispatch logic
# ---------------------------------------------------------------------------

class TestResolveArtifact:
    """Tests for the top-level ``resolve_artifact`` dispatcher."""

    @patch("importlib.util.find_spec", return_value=True)
    def test_empty_input_raises_usage(self, _mock_spec):
        with pytest.raises(ArtifactResolutionError, match="Usage"):
            resolve_artifact("", {})

    @patch("importlib.util.find_spec", return_value=True)
    def test_single_word_no_dot_raises(self, _mock_spec):
        with pytest.raises(ArtifactResolutionError, match="Cannot parse"):
            resolve_artifact("foobar", {})

    @patch("importlib.util.find_spec", return_value=True)
    @patch("metaflow_jupyter.show._resolve_pathspec", return_value=("model", 42))
    def test_form1_dispatches_to_pathspec(self, mock_rp, _mock_spec):
        name, val = resolve_artifact("MyFlow/123/train model", {})
        mock_rp.assert_called_once_with("MyFlow/123/train", "model")
        assert (name, val) == ("model", 42)

    @patch("importlib.util.find_spec", return_value=True)
    @patch("metaflow_jupyter.show._resolve_latest", return_value=("model", 42))
    def test_form2_latest_dispatches(self, mock_rl, _mock_spec):
        ns = {}
        name, val = resolve_artifact("latest train.model", ns)
        mock_rl.assert_called_once_with("train.model", ns)
        assert (name, val) == ("model", 42)

    @patch("importlib.util.find_spec", return_value=True)
    @patch("metaflow_jupyter.show._resolve_latest", return_value=("model", 42))
    def test_form3_shorthand_dispatches(self, mock_rl, _mock_spec):
        ns = {}
        name, val = resolve_artifact("train.model", ns)
        mock_rl.assert_called_once_with("train.model", ns)
        assert (name, val) == ("model", 42)


# ---------------------------------------------------------------------------
# TestResolvePathspec — Form 1
# ---------------------------------------------------------------------------

class TestResolvePathspec:
    """Tests for ``_resolve_pathspec``."""

    def test_wrong_segment_count_raises(self):
        with pytest.raises(ArtifactResolutionError, match="exactly 3 parts"):
            _resolve_pathspec("Flow/Run", "x")

    @patch("metaflow_jupyter.show._get_flow")
    def test_latest_keyword_uses_latest_run(self, mock_gf):
        run = _make_run({"train": {"model": "lr"}})
        flow = _make_flow("F", run)
        mock_gf.return_value = flow

        name, val = _resolve_pathspec("F/latest/train", "model")
        assert name == "model"
        assert val == "lr"

    @patch("metaflow_jupyter.show._get_flow")
    def test_missing_step_lists_available(self, mock_gf):
        run = _make_run({"start": {}, "end": {}})
        flow = _make_flow("F", run)
        mock_gf.return_value = flow

        with pytest.raises(ArtifactResolutionError, match="Available steps"):
            _resolve_pathspec("F/latest/nonexistent", "x")

    @patch("metaflow_jupyter.show._get_flow")
    def test_missing_artifact_lists_available(self, mock_gf):
        run = _make_run({"train": {"alpha": 1, "beta": 2}})
        flow = _make_flow("F", run)
        mock_gf.return_value = flow

        with pytest.raises(ArtifactResolutionError, match="Available artifacts"):
            _resolve_pathspec("F/latest/train", "gamma")


# ---------------------------------------------------------------------------
# TestResolveLatest — Forms 2 & 3
# ---------------------------------------------------------------------------

class TestResolveLatest:
    """Tests for ``_resolve_latest``."""

    def test_uses_mf_last_run_from_ns(self):
        run = _make_run({"train": {"model": [1, 2, 3]}})
        ns = {"_mf_last_run": run}

        name, val = _resolve_latest("train.model", ns)
        assert name == "model"
        assert val == [1, 2, 3]

    @patch("metaflow.Metaflow")
    def test_fallback_to_metaflow_iteration(self, mock_mf_cls):
        """When no namespace context, falls back to Metaflow()[0]."""
        run = _make_run({"start": {"x": 99}})
        flow = _make_flow("F", run)

        # Metaflow() returns iterable of flows
        mock_mf_cls.return_value = [flow]

        name, val = _resolve_latest("start.x", {})
        assert name == "x"
        assert val == 99


# ---------------------------------------------------------------------------
# TestRenderArtifact — rendering
# ---------------------------------------------------------------------------

class TestRenderArtifact:
    """Tests for ``render_artifact``."""

    @patch("metaflow_jupyter.show.display")
    def test_dict_renders_json_html(self, mock_display):
        render_artifact("cfg", {"a": 1})
        mock_display.assert_called_once()
        html_obj = mock_display.call_args[0][0]
        assert "a" in html_obj.data
        assert "1" in html_obj.data

    @patch("metaflow_jupyter.show.display")
    def test_list_renders_json_html(self, mock_display):
        render_artifact("items", [1, 2, 3])
        mock_display.assert_called_once()
        html_obj = mock_display.call_args[0][0]
        assert "1" in html_obj.data

    @patch("metaflow_jupyter.show.display")
    def test_string_renders_repr(self, mock_display):
        render_artifact("msg", "hello")
        mock_display.assert_called_once()
        html_obj = mock_display.call_args[0][0]
        assert "hello" in html_obj.data

    @patch("metaflow_jupyter.show.display")
    def test_dataframe_renders_html_table(self, mock_display):
        pd = pytest.importorskip("pandas")
        df = pd.DataFrame({"col": [1, 2]})
        render_artifact("df", df)
        mock_display.assert_called_once()
        html_obj = mock_display.call_args[0][0]
        assert "<table" in html_obj.data

    @patch("metaflow_jupyter.show.display")
    def test_ndarray_renders_shape(self, mock_display):
        np = pytest.importorskip("numpy")
        arr = np.zeros((3, 4))
        render_artifact("arr", arr)
        mock_display.assert_called_once()
        html_obj = mock_display.call_args[0][0]
        assert "shape=" in html_obj.data
        assert "dtype=" in html_obj.data


# ---------------------------------------------------------------------------
# TestMfShowMagic — integration
# ---------------------------------------------------------------------------

class TestMfShowMagic:
    """Integration tests for the ``%mf_show`` magic itself."""

    @staticmethod
    def _make_shell():
        from IPython.terminal.interactiveshell import TerminalInteractiveShell
        return TerminalInteractiveShell.instance()

    @patch("metaflow_jupyter.show.render_artifact")
    @patch("metaflow_jupyter.show.resolve_artifact", return_value=("x", 42))
    def test_success_wires_resolve_to_render(self, mock_resolve, mock_render):
        shell = self._make_shell()
        magic = MfShowMagics(shell=shell)
        magic.mf_show("train.x")
        mock_resolve.assert_called_once_with("train.x", shell.user_ns)
        mock_render.assert_called_once_with("x", 42)

    @patch("metaflow_jupyter.show.resolve_artifact",
           side_effect=ArtifactResolutionError("boom"))
    def test_resolution_error_printed_not_raised(self, _mock_resolve, capsys):
        shell = self._make_shell()
        magic = MfShowMagics(shell=shell)
        magic.mf_show("bad.ref")  # should NOT raise
        captured = capsys.readouterr()
        assert "boom" in captured.out
