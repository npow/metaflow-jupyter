"""Tests for NBRunner working-directory restoration (issue #7)."""

from __future__ import annotations

import os

import pytest

from metaflow_jupyter.nbrunner import NBRunner


def test_cwd_restored_on_error(tmp_path, monkeypatch):
    """cwd is restored even when NBRunner raises during nbrun().

    Regression test for #7: metaflow's NBRunner can change the working
    directory during init; if nbrun() then raises, the caller's cwd must
    still be restored.
    """
    original = os.getcwd()

    class BadNBRunner:
        def __init__(self, *a, **kw):
            os.chdir(str(tmp_path))  # simulate NBRunner changing cwd

        def nbrun(self, **kw):
            raise RuntimeError("simulated failure")

    monkeypatch.setattr("metaflow_jupyter.nbrunner._MetaflowNBRunner", BadNBRunner)

    with pytest.raises(RuntimeError):
        NBRunner("FakeFlow").nbrun()

    assert os.getcwd() == original


def test_cwd_restored_on_success(tmp_path, monkeypatch):
    """cwd is restored after a successful nbrun() call.

    Ensures the finally block runs on the happy path too, so callers
    never observe a changed working directory regardless of outcome.
    """
    original = os.getcwd()

    class GoodNBRunner:
        def __init__(self, *a, **kw):
            os.chdir(str(tmp_path))

        def nbrun(self, **kw):
            return object()

    monkeypatch.setattr("metaflow_jupyter.nbrunner._MetaflowNBRunner", GoodNBRunner)

    NBRunner("FakeFlow").nbrun()

    assert os.getcwd() == original
