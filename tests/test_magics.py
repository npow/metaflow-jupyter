import pytest
from metaflow_jupyter.magics import MetaflowMagics, register_magics


class DummyShell:
	"""Minimal IPython shell for register_magics tests."""

	def __init__(self):
		self.registered = None

	def register_magics(self, cls):
		self.registered = cls


@pytest.fixture
def fake_registry(monkeypatch):
	class FakeRegistry:
		def __init__(self):
			self.add_calls = []
			self.add_join_calls = []
			self.flow_decorators = []
			self.step_decorators = []
			self.imports_source = None
			self.params_source = None
			self.cleared = False
			self._names = []
			self._steps = []

		@property
		def names(self):
			return list(self._names)

		@property
		def steps(self):
			return list(self._steps)

		@property
		def imports(self):
			return self.imports_source

		@property
		def params(self):
			return self.params_source

		def __bool__(self):
			return bool(self._steps)

		def add(self, name, source, step_type="normal"):
			if step_type == "join":
				self.add_join_calls.append((name, source, step_type))
			else:
				self.add_calls.append((name, source, step_type))
			self._names.append(name)
			self._steps.append(type("S", (), {"name": name, "step_type": step_type, "decorators": []}))

		def add_flow_decorator(self, decorator):
			self.flow_decorators.append(decorator)

		def add_decorator(self, step_name, decorator):
			self.step_decorators.append((step_name, decorator))

		def set_imports(self, source):
			self.imports_source = source

		def set_params(self, source):
			self.params_source = source

		def clear(self):
			self.cleared = True
			self._names.clear()
			self._steps.clear()
			self.flow_decorators.clear()

	reg = FakeRegistry()
	monkeypatch.setattr("metaflow_jupyter.magics._registry", reg)
	return reg


@pytest.fixture
def magics():
	"""Create a MetaflowMagics instance with a dummy shell."""
	return MetaflowMagics(shell=None)


def test_step_magic_registers_normal_step(fake_registry, magics, capsys):
	cell = "self.next(self.other)\n"
	magics.step("start", cell)

	assert fake_registry.add_calls == [("start", cell, "normal")]
	out = capsys.readouterr().out
	assert "Step 'start' registered" in out
	assert "Steps so far" in out


def test_step_magic_requires_name(fake_registry, magics):
	with pytest.raises(ValueError) as exc:
		magics.step("   ", "body")

	assert "%%step requires a step name" in str(exc.value)


def test_join_step_magic_registers_join_step(fake_registry, magics, capsys):
	cell = "self.results = [i for i in inputs]\n"
	magics.join_step("join_results", cell)

	assert fake_registry.add_join_calls == [("join_results", cell, "join")]
	out = capsys.readouterr().out
	assert "Join step 'join_results' registered" in out


def test_flow_decorator_magic_registers_decorator(fake_registry, magics, capsys):
	magics.flow_decorator("@project(name='x')")

	assert fake_registry.flow_decorators == ["@project(name='x')"]
	out = capsys.readouterr().out
	assert "Flow decorator '@project(name='x')' registered" in out


def test_flow_decorator_magic_requires_argument(fake_registry, magics):
	with pytest.raises(ValueError) as exc:
		magics.flow_decorator("   ")
	assert "%flow_decorator requires a decorator argument" in str(exc.value)


def test_imports_magic_sets_source(fake_registry, magics, capsys):
	cell = "import os\nfrom math import sqrt\n"
	magics.imports("", cell)

	assert fake_registry.imports_source == cell
	out = capsys.readouterr().out
	assert "Imports registered" in out
	assert "2 lines" in out


def test_params_magic_sets_source(fake_registry, magics, capsys):
	cell = "alpha = 0.1\nbeta = 0.2\n"
	magics.params("", cell)

	assert fake_registry.params_source == cell
	out = capsys.readouterr().out
	assert "Parameters registered" in out
	assert "2 lines" in out


def test_step_decorator_magic_attaches_decorator(fake_registry, magics, capsys):
	magics.step_decorator("train @retry(times=3)")

	assert fake_registry.step_decorators == [("train", "@retry(times=3)")]
	out = capsys.readouterr().out
	assert "Decorator '@retry(times=3)'" in out
	assert "attached to step 'train'" in out


def test_step_decorator_magic_requires_two_arguments(fake_registry, magics):
	with pytest.raises(ValueError) as exc:
		magics.step_decorator("only_one_token")
	assert "%step_decorator requires two arguments" in str(exc.value)


def test_clear_flow_magic_prints_summary(fake_registry, magics, capsys):
	# Pre-populate registry so clear_flow prints a summary
	fake_registry._names.extend(["start", "end"])
	fake_registry.flow_decorators.append("@project(name='x')")
	fake_registry.imports_source = "import os\n"
	fake_registry.params_source = "alpha = 0.1\n"

	magics.clear_flow("")

	assert fake_registry.cleared is True
	out = capsys.readouterr().out
	assert "Cleared" in out
	assert "steps: ['start', 'end']" in out
	assert "imports: yes" in out
	assert "params: yes" in out
	assert "flow decorators" in out


def test_clear_flow_magic_when_empty(fake_registry, magics, capsys):
	magics.clear_flow("")
	out = capsys.readouterr().out
	assert "Registry was already empty" in out


def test_list_steps_magic_prints_steps(fake_registry, magics, capsys):
	fake_registry.flow_decorators.extend(["@project(name='x')"])
	fake_registry._steps[:] = [
		type("S", (), {"name": "start", "step_type": "normal", "decorators": []}),
		type("S", (), {"name": "join", "step_type": "join", "decorators": ["@retry"]}),
	]

	magics.list_steps("")
	out = capsys.readouterr().out
	assert "flow: @project(name='x')" in out
	assert "1. start (normal)  [decorators: none]" in out
	assert "2. join (join)  [decorators: @retry]" in out


def test_list_steps_magic_when_empty(fake_registry, magics, capsys):
	# Mark registry as empty
	fake_registry._steps.clear()

	magics.list_steps("")
	out = capsys.readouterr().out
	assert "No steps registered" in out


def test_register_magics_registers_class():
	shell = DummyShell()
	register_magics(shell)
	assert shell.registered is MetaflowMagics

