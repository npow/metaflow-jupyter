import pytest
from metaflow_jupyter.assembler import assemble_flow


class FakeEntry:
	"""Minimal stand-in for StepEntry used by the assembler.

	We only implement the attributes that assemble_flow reads.
	"""

	def __init__(self, name, source, step_type="normal", decorators=None):
		self.name = name
		self.source = source
		self.step_type = step_type
		self.decorators = list(decorators or [])

	@property
	def is_join(self):
		return self.step_type == "join"


class FakeRegistry:
	"""Lightweight registry with the protocol assemble_flow expects."""

	def __init__(self, steps=None, imports=None, params=None, flow_decorators=None):
		self._steps = list(steps or [])
		self._imports = imports
		self._params = params
		self._flow_decorators = list(flow_decorators or [])

	def __len__(self):
		return len(self._steps)

	@property
	def steps(self):
		return list(self._steps)

	@property
	def imports(self):
		return self._imports

	@property
	def params(self):
		return self._params

	@property
	def flow_decorators(self):
		return list(self._flow_decorators)


def test_assemble_flow_requires_valid_class_name():
	registry = FakeRegistry(steps=[FakeEntry("start", "self.next(self.end)\n")])

	with pytest.raises(ValueError) as exc:
		assemble_flow(registry, "123-bad-name")

	assert "is not a valid Python class name" in str(exc.value)


def test_assemble_flow_requires_at_least_one_step():
	empty_registry = FakeRegistry()

	with pytest.raises(ValueError) as exc:
		assemble_flow(empty_registry, "MyFlow")

	assert "No steps registered" in str(exc.value)


def test_assemble_flow_basic_normal_step(monkeypatch):
	# Avoid pulling in real Metaflow plugins; no decorators are used here.
	import metaflow_jupyter.assembler as assembler
	monkeypatch.setattr(assembler, "_metaflow_decorator_names", lambda: set())

	steps = [
		FakeEntry("start", "self.x = 1\nself.next(self.end)\n", step_type="normal")
	]
	registry = FakeRegistry(steps=steps)

	source = assemble_flow(registry, "MyFlow")
	lines = source.splitlines()

	# First line imports FlowSpec and step
	assert lines[0] == "from metaflow import FlowSpec, step"
	# Class definition and method wrapper are present
	assert "class MyFlow(FlowSpec):" in source
	assert "def start(self):" in source
	# Body of the step is preserved inside the method
	assert "self.x = 1" in source
	assert "self.next(self.end)" in source
	# Each step is always decorated with @step
	assert "@step" in source


def test_assemble_flow_with_params_and_imports(monkeypatch):
	import metaflow_jupyter.assembler as assembler
	monkeypatch.setattr(assembler, "_metaflow_decorator_names", lambda: set())

	params_src = "alpha = Parameter('alpha', default=0.1)\n"
	imports_src = "import os\nfrom math import sqrt\n"
	steps = [FakeEntry("start", "self.next(self.end)\n")]
	registry = FakeRegistry(steps=steps, imports=imports_src, params=params_src)

	source = assemble_flow(registry, "NotebookFlow")
	lines = source.splitlines()

	# Parameter is auto-added to the metaflow import when params are present
	assert lines[0] == "from metaflow import FlowSpec, step, Parameter"
	# User imports follow the metaflow import
	assert "import os" in lines[1]
	assert "from math import sqrt" in lines[2]
	# Parameters are injected inside the class body
	assert "class NotebookFlow(FlowSpec):" in source
	assert "    alpha = Parameter('alpha', default=0.1)" in source


def test_assemble_flow_includes_used_metaflow_decorators(monkeypatch):
	# Pretend Metaflow exposes decorators named 'project' and 'retry'
	import metaflow_jupyter.assembler as assembler
	monkeypatch.setattr(assembler, "_metaflow_decorator_names", lambda: {"project", "retry"})

	flow_decorators = ["@project(name='x')"]
	steps = [
		FakeEntry(
			"start",
			"self.next(self.end)\n",
			decorators=["@retry(times=3)"],
		)
	]
	registry = FakeRegistry(steps=steps, flow_decorators=flow_decorators)

	source = assemble_flow(registry, "DecoratedFlow")
	lines = source.splitlines()

	# Both decorator names are included in the metaflow import
	assert lines[0] == "from metaflow import FlowSpec, step, project, retry"
	# Flow-level decorator sits right above the class definition
	assert "@project(name='x')\nclass DecoratedFlow(FlowSpec):" in source
	# Step-level decorator is emitted above @step, in the same order
	expected_snippet = "    @retry(times=3)\n    @step\n    def start(self):"
	assert expected_snippet in source


def test_assemble_flow_join_step_signature(monkeypatch):
	import metaflow_jupyter.assembler as assembler
	monkeypatch.setattr(assembler, "_metaflow_decorator_names", lambda: set())

	steps = [
		FakeEntry("start", "self.next(self.join)\n", step_type="normal"),
		FakeEntry("join", "self.result = [i for i in inputs]\n", step_type="join"),
	]
	registry = FakeRegistry(steps=steps)

	source = assemble_flow(registry, "JoinFlow")

	# Normal step uses (self); join step uses (self, inputs)
	assert "def start(self):" in source
	assert "def join(self, inputs):" in source
	assert "self.result = [i for i in inputs]" in source


def test_assemble_flow_empty_step_body_inserts_pass(monkeypatch):
	import metaflow_jupyter.assembler as assembler
	monkeypatch.setattr(assembler, "_metaflow_decorator_names", lambda: set())

	steps = [
		FakeEntry("start", "self.next(self.end)\n"),
		FakeEntry("end", "\n"),
	]
	registry = FakeRegistry(steps=steps)

	source = assemble_flow(registry, "MyFlow")

	assert "def end(self):\n        pass\n" in source


def test_assemble_flow_surfaces_generated_source_syntax_errors(monkeypatch):
	import metaflow_jupyter.assembler as assembler
	monkeypatch.setattr(assembler, "_metaflow_decorator_names", lambda: set())

	steps = [FakeEntry("for", "self.next(self.end)\n")]
	registry = FakeRegistry(steps=steps)

	with pytest.raises(ValueError) as exc:
		assemble_flow(registry, "MyFlow")

	assert "Generated flow source is invalid Python" in str(exc.value)
