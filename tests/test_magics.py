"""Unit tests for IPython magic commands."""
import pytest
from metaflow_jupyter.magics import MetaflowMagics
from metaflow_jupyter.registry import StepRegistry


# ── fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
def reg():
    """A fresh isolated registry (does NOT touch the module-level _registry)."""
    return StepRegistry()


@pytest.fixture
def magic(reg):
    """
    MetaflowMagics instance wired to an isolated registry.
    IPython's Magics class uses traitlets: shell must be Configurable or None.
    """
    m = MetaflowMagics(shell=None)
    # Patch the module-level _registry used inside magics with our isolated one
    import metaflow_jupyter.magics as mag_mod
    mag_mod._registry = reg
    yield m
    # Restore to a clean state after each test
    reg.clear()


# ── %%step ────────────────────────────────────────────────────────────────────

def test_step_registers(magic, reg):
    magic.step("start", "self.data = 1\nself.next(self.end)")
    assert "start" in reg.names


def test_step_no_name_raises(magic):
    with pytest.raises(ValueError, match="%%step requires"):
        magic.step("", "self.next(self.end)")


def test_step_duplicate_raises(magic, reg):
    magic.step("start", "self.next(self.end)")
    with pytest.raises(ValueError, match="already registered"):
        magic.step("start", "self.next(self.end)")


def test_step_missing_next_raises(magic):
    with pytest.raises(ValueError, match="self.next"):
        magic.step("start", "self.data = 1")


def test_step_end_with_next_raises(magic):
    with pytest.raises(ValueError, match="must not call self.next"):
        magic.step("end", "print('done')\nself.next()")


def test_step_end_without_next_ok(magic, reg):
    magic.step("end", "print('done')")
    assert "end" in reg.names


# ── %%join_step ───────────────────────────────────────────────────────────────

def test_join_step_registers_with_is_join(magic, reg):
    magic.join_step("merge", "self.results = [i.x for i in inputs]\nself.next(self.end)")
    assert "merge" in reg.names
    entry = reg.steps[0]
    assert entry.is_join is True


def test_join_step_no_name_raises(magic):
    with pytest.raises(ValueError, match="%%join_step requires"):
        magic.join_step("", "self.next(self.end)")


def test_join_step_duplicate_raises(magic, reg):
    magic.join_step("merge", "self.next(self.end)")
    with pytest.raises(ValueError, match="already registered"):
        magic.join_step("merge", "self.next(self.end)")


# ── %flow_decorator ───────────────────────────────────────────────────────────

def test_flow_decorator_registers(magic, reg):
    magic.flow_decorator("@project(name='p')")
    assert "@project(name='p')" in reg.flow_decorators


def test_flow_decorator_normalises_missing_at(magic, reg):
    magic.flow_decorator("schedule(daily=True)")
    assert "@schedule(daily=True)" in reg.flow_decorators


def test_flow_decorator_empty_raises(magic):
    with pytest.raises(ValueError, match="%flow_decorator requires"):
        magic.flow_decorator("")


def test_flow_decorator_stacks(magic, reg):
    magic.flow_decorator("@project(name='p')")
    magic.flow_decorator("@schedule(daily=True)")
    assert len(reg.flow_decorators) == 2


# ── %%imports ─────────────────────────────────────────────────────────────────

def test_imports_sets_registry(magic, reg):
    magic.imports("", "import pandas as pd\nfrom datetime import datetime")
    assert "import pandas" in reg.imports


def test_imports_overwrites(magic, reg):
    magic.imports("", "import os")
    magic.imports("", "import sys")
    assert reg.imports == "import sys"


# ── %%params ──────────────────────────────────────────────────────────────────

def test_params_sets_registry(magic, reg):
    magic.params("", 'alpha = Parameter("alpha", default=0.01)')
    assert "alpha" in reg.params


def test_params_overwrites(magic, reg):
    magic.params("", 'alpha = Parameter("alpha", default=0.01)')
    magic.params("", 'lr = Parameter("lr", default=0.001)')
    assert "lr" in reg.params
    assert "alpha" not in reg.params


# ── %step_decorator ───────────────────────────────────────────────────────────

def test_step_decorator_attaches(magic, reg):
    magic.step("train", "self.next(self.end)")
    magic.step_decorator("train @retry(times=3)")
    assert "@retry(times=3)" in reg.steps[0].decorators


def test_step_decorator_wrong_args_raises(magic):
    with pytest.raises(ValueError, match="%step_decorator requires"):
        magic.step_decorator("train")  # missing decorator arg


def test_step_decorator_unknown_step_raises(magic):
    with pytest.raises(ValueError, match="not found"):
        magic.step_decorator("nonexistent @retry(times=3)")


# ── %show_flow ────────────────────────────────────────────────────────────────

def test_show_flow_prints_source(magic, reg, capsys):
    magic.step("start", "self.next(self.end)")
    magic.step("end", "pass")
    magic.show_flow("MyFlow")
    out = capsys.readouterr().out
    assert "class MyFlow(FlowSpec):" in out
    assert "def start(self):" in out


def test_show_flow_default_name(magic, reg, capsys):
    magic.step("start", "self.next(self.end)")
    magic.step("end", "pass")
    magic.show_flow("")  # no name → NotebookFlow
    out = capsys.readouterr().out
    assert "class NotebookFlow(FlowSpec):" in out


# ── %clear_flow ───────────────────────────────────────────────────────────────

def test_clear_flow_resets_registry(magic, reg):
    magic.step("start", "self.next(self.end)")
    magic.imports("", "import os")
    magic.params("", 'lr = Parameter("lr", default=0.001)')
    magic.flow_decorator("@project(name='p')")
    magic.clear_flow("")
    assert reg.names == []
    assert reg.imports is None
    assert reg.params is None
    assert reg.flow_decorators == []


def test_clear_flow_empty_registry_message(magic, reg, capsys):
    magic.clear_flow("")
    out = capsys.readouterr().out
    assert "already empty" in out


def test_clear_flow_reports_what_was_cleared(magic, reg, capsys):
    magic.step("start", "self.next(self.end)")
    magic.clear_flow("")
    out = capsys.readouterr().out
    assert "start" in out


# ── %list_steps ───────────────────────────────────────────────────────────────

def test_list_steps_empty(magic, reg, capsys):
    magic.list_steps("")
    out = capsys.readouterr().out
    assert "No steps registered" in out


def test_list_steps_shows_names(magic, reg, capsys):
    magic.step("start", "self.next(self.end)")
    magic.step("end", "pass")
    magic.list_steps("")
    out = capsys.readouterr().out
    assert "start" in out
    assert "end" in out


def test_list_steps_shows_join_kind(magic, reg, capsys):
    magic.step("start", "self.next(self.merge)")
    magic.join_step("merge", "self.next(self.end)")
    magic.step("end", "pass")
    magic.list_steps("")
    out = capsys.readouterr().out
    assert "join" in out


def test_list_steps_shows_flow_decorators(magic, reg, capsys):
    magic.flow_decorator("@project(name='p')")
    magic.step("start", "self.next(self.end)")
    magic.step("end", "pass")
    magic.list_steps("")
    out = capsys.readouterr().out
    assert "@project" in out
