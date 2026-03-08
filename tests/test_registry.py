import sys
import types
import pytest
from metaflow_jupyter.registry import StepRegistry


@pytest.fixture
def registry():
	return StepRegistry()


def test_add_normal_step_extracts_next_and_stores_entry(registry):
	source = "self.next(self.other)\n"

	registry.add("step", source, step_type="normal")

	assert registry.names == ["step"]
	assert len(registry.steps) == 1
	entry = registry.steps[0]
	assert entry.name == "step"
	assert entry.next_steps == ["other"]
	assert not entry.is_join


def test_add_end_step_must_not_call_next(registry):
	bad_end_source = "self.next(self.other)\n"

	with pytest.raises(ValueError) as exc:
		registry.add("end", bad_end_source, step_type="normal")

	assert "'end' step must not call self.next" in str(exc.value)


def test_add_normal_step_without_next_raises(registry):
	source = "pass\n"

	with pytest.raises(ValueError) as exc:
		registry.add("step", source, step_type="normal")

	assert "has no self.next() call" in str(exc.value)


def test_add_step_with_keyword_name_raises(registry):
	source = "self.next(self.end)\n"

	with pytest.raises(ValueError) as exc:
		registry.add("for", source, step_type="normal")

	assert "Python keyword" in str(exc.value)


def test_nested_self_next_does_not_satisfy_transition_check(registry):
	source = """
def helper():
	self.next(self.end)

print("not a transition")
"""

	with pytest.raises(ValueError) as exc:
		registry.add("start", source, step_type="normal")

	assert "has no self.next() call" in str(exc.value)


def test_join_step_requires_inputs_argument(registry):
	bad_join_source = """
def step(self, self_arg):
	pass
"""

	with pytest.raises(ValueError) as exc:
		registry.add("step", bad_join_source, step_type="join")

	assert "must include an 'inputs' argument" in str(exc.value)

	good_join_source = """
def step(self, inputs):
	pass
"""

	registry.add("step", good_join_source, step_type="join")
	[entry] = registry.steps
	assert entry.is_join


def _install_fake_metaflow_plugins(monkeypatch, flow_names, step_names):
	"""Install a minimal metaflow.plugins module with fake decorators.

	This keeps tests independent of the real Metaflow plugin set.
	"""

	fake_module = types.SimpleNamespace()

	def _make_decorator(name):
		return type(f"_Dec_{name}", (), {"name": name})

	fake_module.FLOW_DECORATORS = [_make_decorator(n) for n in flow_names]
	fake_module.STEP_DECORATORS = [_make_decorator(n) for n in step_names]

	monkeypatch.setitem(sys.modules, "metaflow.plugins", fake_module)


def test_add_flow_decorator_valid_and_deduplicated(monkeypatch, registry):
	_install_fake_metaflow_plugins(monkeypatch, flow_names=["project"], step_names=[])

	registry.add_flow_decorator("@project(name='x')")
	assert registry.flow_decorators == ["@project(name='x')"]

	with pytest.raises(ValueError) as exc:
		registry.add_flow_decorator("@project(name='x')")

	assert "already registered" in str(exc.value)


def test_add_step_decorator_valid_and_deduplicated(monkeypatch, registry):
	_install_fake_metaflow_plugins(monkeypatch, flow_names=[], step_names=["retry"])

	step_source = "self.next(self.end)\n"

	registry.add("step", step_source)

	registry.add_decorator("step", "@retry(times=3)")
	[entry] = registry.steps
	assert entry.decorators == ["@retry(times=3)"]

	with pytest.raises(ValueError) as exc:
		registry.add_decorator("step", "@retry(times=3)")

	assert "already attached" in str(exc.value)


def test_add_decorator_unknown_name_raises(monkeypatch, registry):
	_install_fake_metaflow_plugins(monkeypatch, flow_names=[], step_names=["retry"])

	step_source = "self.next(self.end)\n"

	registry.add("step", step_source)

	with pytest.raises(ValueError) as exc:
		registry.add_decorator("step", "@unknown_deco")

	assert "Unknown Metaflow step decorator" in str(exc.value)


def test_set_params_valid_and_invalid(registry):
	registry.set_params("learning_rate = Parameter('lr', default=0.1)")
	assert registry.params == "learning_rate = Parameter('lr', default=0.1)"

	with pytest.raises(ValueError) as exc:
		registry.set_params("not_an_assignment()")

	assert "must contain only parameter assignments" in str(exc.value)


def test_set_imports_and_clear(registry):
	registry.set_imports("import os\nfrom math import sqrt")
	assert registry.imports == "import os\nfrom math import sqrt"

	source = "self.next(self.end)\n"
	registry.add("step", source)
	assert registry

	registry.clear()

	assert not registry
	assert registry.imports is None
	assert registry.params is None
	assert registry.flow_decorators == []
