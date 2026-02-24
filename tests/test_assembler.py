"""Unit tests for flow assembler."""
import pytest
from metaflow_jupyter.registry import StepRegistry
from metaflow_jupyter.assembler import assemble_flow, _extract_decorator_name


# ── helpers ───────────────────────────────────────────────────────────────────

def make_reg(*steps, imports=None, params=None, flow_decs=None, join_steps=None):
    """Build a StepRegistry from (name, source) tuples for test use."""
    reg = StepRegistry()
    for name, source in steps:
        reg.add(name, source)
    for name, source in (join_steps or []):
        reg.add_join(name, source)
    if imports:
        reg.set_imports(imports)
    if params:
        reg.set_params(params)
    for d in (flow_decs or []):
        reg.add_flow_decorator(d)
    return reg


# ── _extract_decorator_name() ────────────────────────────────────────────────

def test_extract_name_simple():
    assert _extract_decorator_name("@retry") == "retry"


def test_extract_name_with_args():
    assert _extract_decorator_name("@retry(times=3)") == "retry"


def test_extract_name_no_at():
    assert _extract_decorator_name("batch(memory=4096)") == "batch"


# ── assemble_flow() guards ────────────────────────────────────────────────────

def test_empty_registry_raises():
    reg = StepRegistry()
    with pytest.raises(ValueError, match="No steps registered"):
        assemble_flow(reg, "MyFlow")


def test_invalid_flow_name_raises():
    reg = make_reg(("start", "self.next(self.end)"), ("end", "pass"))
    with pytest.raises(ValueError, match="not a valid Python class name"):
        assemble_flow(reg, "my-flow")


# ── basic structure ───────────────────────────────────────────────────────────

def test_basic_structure():
    reg = make_reg(
        ("start", "self.data = 1\nself.next(self.end)"),
        ("end", "print(self.data)"),
    )
    src = assemble_flow(reg, "MyFlow")
    assert "from metaflow import FlowSpec, step" in src
    assert "class MyFlow(FlowSpec):" in src
    assert "def start(self):" in src
    assert "def end(self):" in src
    assert "@step" in src
    assert "if __name__ == '__main__':" in src
    assert "MyFlow()" in src


def test_step_body_preserved():
    reg = make_reg(
        ("start", "self.data = [1, 2, 3]\nself.next(self.end)"),
        ("end", "print(self.data)"),
    )
    src = assemble_flow(reg, "MyFlow")
    assert "self.data = [1, 2, 3]" in src
    assert "self.next(self.end)" in src


def test_step_order_in_output():
    reg = make_reg(
        ("start", "self.next(self.b)"),
        ("b", "self.next(self.end)"),
        ("end", "pass"),
    )
    src = assemble_flow(reg, "MyFlow")
    assert src.index("def start") < src.index("def b") < src.index("def end")


# ── imports ───────────────────────────────────────────────────────────────────

def test_imports_injected_after_metaflow_import():
    reg = make_reg(
        ("start", "self.next(self.end)"),
        ("end", "pass"),
        imports="import pandas as pd\nfrom datetime import datetime",
    )
    src = assemble_flow(reg, "MyFlow")
    assert "import pandas as pd" in src
    assert "from datetime import datetime" in src
    assert src.index("from metaflow import") < src.index("import pandas as pd")


def test_no_imports_no_extra_blank_lines():
    reg = make_reg(
        ("start", "self.next(self.end)"),
        ("end", "pass"),
    )
    src = assemble_flow(reg, "MyFlow")
    assert "\n\n\n\n" not in src


# ── params ────────────────────────────────────────────────────────────────────

def test_params_adds_parameter_to_import():
    reg = make_reg(
        ("start", "self.next(self.end)"),
        ("end", "pass"),
        params='alpha = Parameter("alpha", default=0.01)',
    )
    src = assemble_flow(reg, "MyFlow")
    assert "Parameter" in src.split("\n")[0]  # first line contains the import


def test_params_injected_before_first_step():
    reg = make_reg(
        ("start", "self.next(self.end)"),
        ("end", "pass"),
        params='alpha = Parameter("alpha", default=0.01)',
    )
    src = assemble_flow(reg, "MyFlow")
    assert src.index("alpha = Parameter") < src.index("def start")


def test_params_indented_at_class_level():
    reg = make_reg(
        ("start", "self.next(self.end)"),
        ("end", "pass"),
        params='alpha = Parameter("alpha", default=0.01)',
    )
    src = assemble_flow(reg, "MyFlow")
    # Parameter line should be indented with 4 spaces (class body)
    for line in src.splitlines():
        if "alpha = Parameter" in line:
            assert line.startswith("    ")
            break


# ── step decorators ───────────────────────────────────────────────────────────

def test_step_decorator_appears_above_step():
    reg = make_reg(
        ("start", "self.next(self.end)"),
        ("end", "pass"),
    )
    reg.add_decorator("start", "@retry(times=3)")
    src = assemble_flow(reg, "MyFlow")
    assert "@retry(times=3)" in src
    # retry must appear before @step which is before def start
    assert src.index("@retry(times=3)") < src.index("@step")


def test_known_metaflow_decorator_auto_imported():
    reg = make_reg(
        ("start", "self.next(self.end)"),
        ("end", "pass"),
    )
    reg.add_decorator("start", "@retry(times=3)")
    src = assemble_flow(reg, "MyFlow")
    assert "retry" in src.splitlines()[0]  # auto-added to metaflow import


def test_multiple_step_decorators_stacked():
    reg = make_reg(
        ("train", "self.next(self.end)"),
        ("end", "pass"),
    )
    reg.add_decorator("train", "@retry(times=3)")
    reg.add_decorator("train", "@batch(memory=4096)")
    src = assemble_flow(reg, "MyFlow")
    assert "@retry(times=3)" in src
    assert "@batch(memory=4096)" in src


# ── flow decorators ───────────────────────────────────────────────────────────

def test_flow_decorator_above_class():
    reg = make_reg(
        ("start", "self.next(self.end)"),
        ("end", "pass"),
        flow_decs=["@project(name='myproject')"],
    )
    src = assemble_flow(reg, "MyFlow")
    assert "@project(name='myproject')" in src
    assert src.index("@project") < src.index("class MyFlow")


def test_flow_decorator_auto_imported():
    reg = make_reg(
        ("start", "self.next(self.end)"),
        ("end", "pass"),
        flow_decs=["@project(name='p')"],
    )
    src = assemble_flow(reg, "MyFlow")
    assert "project" in src.splitlines()[0]


def test_multiple_flow_decorators_stacked():
    reg = make_reg(
        ("start", "self.next(self.end)"),
        ("end", "pass"),
        flow_decs=["@project(name='p')", "@schedule(daily=True)"],
    )
    src = assemble_flow(reg, "MyFlow")
    assert "@project(name='p')" in src
    assert "@schedule(daily=True)" in src
    assert src.index("@project") < src.index("class MyFlow")
    assert src.index("@schedule") < src.index("class MyFlow")


# ── join steps ────────────────────────────────────────────────────────────────

def test_join_step_uses_inputs_signature():
    reg = StepRegistry()
    reg.add("start", "self.items = [1,2]\nself.next(self.process, foreach='items')")
    reg.add("process", "self.result = self.input\nself.next(self.join_results)")
    reg.add_join("join_results", "self.all = [i.result for i in inputs]\nself.next(self.end)")
    reg.add("end", "print(self.all)")
    src = assemble_flow(reg, "MyFlow")
    assert "def join_results(self, inputs):" in src


def test_normal_step_uses_self_only_signature():
    reg = make_reg(
        ("start", "self.next(self.end)"),
        ("end", "pass"),
    )
    src = assemble_flow(reg, "MyFlow")
    assert "def start(self):" in src
    assert "def start(self, inputs):" not in src
