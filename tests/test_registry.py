"""Unit tests for StepRegistry."""
import pytest
from metaflow_jupyter.registry import StepRegistry


@pytest.fixture
def reg():
    return StepRegistry()


# ── add() ─────────────────────────────────────────────────────────────────────

def test_add_single_step(reg):
    reg.add("start", "self.data = 1\nself.next(self.end)")
    assert reg.names == ["start"]


def test_add_multiple_steps(reg):
    reg.add("start", "self.next(self.process)")
    reg.add("process", "self.next(self.end)")
    reg.add("end", "print('done')")
    assert reg.names == ["start", "process", "end"]


def test_add_preserves_order(reg):
    reg.add("start", "self.next(self.b)")
    reg.add("b", "self.next(self.c)")
    reg.add("c", "self.next(self.end)")
    reg.add("end", "pass")
    assert reg.names == ["start", "b", "c", "end"]


def test_add_duplicate_raises(reg):
    reg.add("start", "self.next(self.end)")
    with pytest.raises(ValueError, match="already registered"):
        reg.add("start", "self.next(self.end)")


def test_add_invalid_identifier_raises(reg):
    with pytest.raises(ValueError, match="not a valid Python identifier"):
        reg.add("my-step", "self.next(self.end)")


def test_add_missing_next_raises(reg):
    with pytest.raises(ValueError, match="self.next"):
        reg.add("start", "self.data = 1")


def test_add_end_with_next_raises(reg):
    with pytest.raises(ValueError, match="must not call self.next"):
        reg.add("end", "print('done')\nself.next()")


def test_add_end_without_next_ok(reg):
    reg.add("end", "print('done')")
    assert "end" in reg.names


# ── add_join() ────────────────────────────────────────────────────────────────

def test_add_join_sets_is_join_flag(reg):
    reg.add_join("merge", "self.data = [i.x for i in inputs]\nself.next(self.end)")
    assert reg.steps[0].is_join is True


def test_add_join_without_next_allowed(reg):
    # join steps may or may not call self.next() — no hard requirement
    reg.add_join("merge", "self.data = [i.x for i in inputs]")
    assert "merge" in reg.names


def test_add_join_duplicate_raises(reg):
    reg.add_join("merge", "self.next(self.end)")
    with pytest.raises(ValueError, match="already registered"):
        reg.add_join("merge", "self.next(self.end)")


def test_add_join_invalid_identifier_raises(reg):
    with pytest.raises(ValueError, match="not a valid Python identifier"):
        reg.add_join("my-join", "self.next(self.end)")


# ── add_decorator() ───────────────────────────────────────────────────────────

def test_add_decorator_attaches_to_step(reg):
    reg.add("train", "self.next(self.end)")
    reg.add_decorator("train", "@retry(times=3)")
    assert "@retry(times=3)" in reg.steps[0].decorators


def test_add_decorator_normalises_missing_at(reg):
    reg.add("train", "self.next(self.end)")
    reg.add_decorator("train", "retry(times=3)")
    assert "@retry(times=3)" in reg.steps[0].decorators


def test_add_decorator_stacks(reg):
    reg.add("train", "self.next(self.end)")
    reg.add_decorator("train", "@retry(times=3)")
    reg.add_decorator("train", "@batch(memory=4096)")
    assert len(reg.steps[0].decorators) == 2


def test_add_decorator_unknown_step_raises(reg):
    with pytest.raises(ValueError, match="not found"):
        reg.add_decorator("nonexistent", "@retry(times=3)")


# ── add_flow_decorator() ──────────────────────────────────────────────────────

def test_add_flow_decorator(reg):
    reg.add_flow_decorator("@project(name='myproject')")
    assert "@project(name='myproject')" in reg.flow_decorators


def test_add_flow_decorator_normalises_missing_at(reg):
    reg.add_flow_decorator("schedule(daily=True)")
    assert "@schedule(daily=True)" in reg.flow_decorators


def test_add_flow_decorator_stacks(reg):
    reg.add_flow_decorator("@project(name='p')")
    reg.add_flow_decorator("@schedule(daily=True)")
    assert len(reg.flow_decorators) == 2


# ── set_imports() / set_params() ─────────────────────────────────────────────

def test_set_imports(reg):
    reg.set_imports("import pandas as pd\nfrom datetime import datetime")
    assert "import pandas" in reg.imports


def test_set_imports_overwrites(reg):
    reg.set_imports("import os")
    reg.set_imports("import sys")
    assert reg.imports == "import sys"


def test_set_params(reg):
    reg.set_params('alpha = Parameter("alpha", default=0.01)')
    assert "alpha" in reg.params


def test_set_params_overwrites(reg):
    reg.set_params('alpha = Parameter("alpha", default=0.01)')
    reg.set_params('lr = Parameter("lr", default=0.001)')
    assert "lr" in reg.params
    assert "alpha" not in reg.params


# ── clear() ───────────────────────────────────────────────────────────────────

def test_clear_resets_everything(reg):
    reg.add("start", "self.next(self.end)")
    reg.add("end", "pass")
    reg.add_flow_decorator("@project(name='p')")
    reg.set_imports("import os")
    reg.set_params('lr = Parameter("lr", default=0.001)')
    reg.clear()
    assert reg.names == []
    assert reg.imports is None
    assert reg.params is None
    assert reg.flow_decorators == []


# ── bool / len ────────────────────────────────────────────────────────────────

def test_bool_empty(reg):
    assert not reg


def test_bool_nonempty(reg):
    reg.add("start", "self.next(self.end)")
    assert reg


def test_len(reg):
    reg.add("start", "self.next(self.end)")
    reg.add("end", "pass")
    assert len(reg) == 2
