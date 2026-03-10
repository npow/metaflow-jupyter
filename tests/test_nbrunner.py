import os

import pytest

import metaflow
import metaflow.runner.nbrun as metaflow_nbrun
import metaflow_jupyter as metaflow_jupyter_pkg
import metaflow_jupyter.nbrunner as nbrunner


@pytest.fixture(autouse=True)
def restore_patch_state():
    original_metaflow_nbrunner = metaflow.NBRunner
    original_module_nbrunner = metaflow_nbrun.NBRunner
    original_original_nbrunner = nbrunner._ORIGINAL_NBRUNNER
    original_get_cell = nbrunner._get_current_cell_source
    original_render = nbrunner._render_diagnostic
    yield
    metaflow.NBRunner = original_metaflow_nbrunner
    metaflow_nbrun.NBRunner = original_module_nbrunner
    nbrunner._ORIGINAL_NBRUNNER = original_original_nbrunner
    nbrunner._get_current_cell_source = original_get_cell
    nbrunner._render_diagnostic = original_render


def _flow_class(name="MyFlow"):
    return type(name, (), {})


def test_install_nbrunner_patch_is_idempotent():
    class FakeNBRunner:
        pass

    metaflow.NBRunner = FakeNBRunner
    metaflow_nbrun.NBRunner = FakeNBRunner
    nbrunner._ORIGINAL_NBRUNNER = None

    first = nbrunner.install_nbrunner_patch()
    second = nbrunner.install_nbrunner_patch()

    assert first is nbrunner.FriendlyNBRunner
    assert second is nbrunner.FriendlyNBRunner
    assert metaflow.NBRunner is nbrunner.FriendlyNBRunner
    assert metaflow_nbrun.NBRunner is nbrunner.FriendlyNBRunner
    assert nbrunner._ORIGINAL_NBRUNNER is FakeNBRunner


def test_cwd_restored_when_wrapped_call_raises(tmp_path):
    original_cwd = os.getcwd()

    class FailingNBRunner:
        def __init__(self, *args, **kwargs):
            pass

        def run(self, **kwargs):
            os.chdir(tmp_path)
            raise RuntimeError("simulated failure")

    nbrunner._ORIGINAL_NBRUNNER = FailingNBRunner
    runner = nbrunner.FriendlyNBRunner(_flow_class())

    with pytest.raises(RuntimeError, match="simulated failure"):
        runner.run()

    assert os.getcwd() == original_cwd


def test_cwd_restored_when_wrapped_call_succeeds(tmp_path):
    original_cwd = os.getcwd()

    class SuccessNBRunner:
        def __init__(self, *args, **kwargs):
            pass

        def run(self, **kwargs):
            os.chdir(tmp_path)
            return "ok"

    nbrunner._ORIGINAL_NBRUNNER = SuccessNBRunner
    runner = nbrunner.FriendlyNBRunner(_flow_class())
    result = runner.run()

    assert result == "ok"
    assert os.getcwd() == original_cwd


def test_classifier_detects_flowspec_limitation():
    exc = ModuleNotFoundError(
        "The cell doesn't contain any class that inherits from 'FlowSpec'"
    )
    diag = nbrunner._classify_exception(exc, str(exc), nbrunner.CellAnalysis())

    assert diag.code == "flowspec-detection"
    assert "directly inheriting from FlowSpec" in diag.summary


def test_classifier_extracts_subprocess_missing_module():
    detail = (
        "Error executing: 'python flow.py run'\n"
        "Stderr:\n"
        "Traceback ...\n"
        "ModuleNotFoundError: No module named 'pydantic'\n"
    )
    exc = RuntimeError(detail)
    diag = nbrunner._classify_exception(exc, detail, nbrunner.CellAnalysis())

    assert diag.code == "subprocess-missing-module"
    assert "pydantic" in diag.summary


def test_classifier_detects_vendored_typing_extensions_conflict():
    exc = TypeError("Type parameter +RV without a default follows type parameter")
    detail = (
        "Traceback...\n"
        "metaflow/_vendor/typing_extensions.py:3072\n"
        "TypeError: Type parameter +RV without a default follows type parameter\n"
    )
    diag = nbrunner._classify_exception(exc, detail, nbrunner.CellAnalysis())

    assert diag.code == "vendored-typing-extensions"
    assert "typing_extensions" in diag.summary


def test_classifier_falls_back_for_unknown_error():
    exc = ValueError("boom")
    diag = nbrunner._classify_exception(exc, "ValueError: boom", nbrunner.CellAnalysis())

    assert diag.code == "generic-nbrunner-error"


def test_truncation_warning_is_emitted_for_code_below_flow(monkeypatch):
    cell_source = (
        "class MyFlow:\n"
        "    pass\n"
        "\n"
        "def helper():\n"
        "    return 42\n"
    )
    seen = []

    class FakeNBRunner:
        def __init__(self, *args, **kwargs):
            pass

    monkeypatch.setattr(nbrunner, "_get_current_cell_source", lambda: cell_source)
    monkeypatch.setattr(nbrunner, "_render_diagnostic", lambda diag: seen.append(diag))
    nbrunner._ORIGINAL_NBRUNNER = FakeNBRunner

    nbrunner.FriendlyNBRunner(_flow_class())

    assert any(diag.code == "truncation-warning" for diag in seen)


def test_truncation_nameerror_gets_specific_hint(monkeypatch):
    cell_source = (
        "class MyFlow:\n"
        "    pass\n"
        "\n"
        "def helper():\n"
        "    return 42\n"
    )
    seen = []

    class NameErrorNBRunner:
        def __init__(self, *args, **kwargs):
            pass

        def run(self, **kwargs):
            raise NameError("name 'helper' is not defined")

    monkeypatch.setattr(nbrunner, "_get_current_cell_source", lambda: cell_source)
    monkeypatch.setattr(nbrunner, "_render_diagnostic", lambda diag: seen.append(diag))
    nbrunner._ORIGINAL_NBRUNNER = NameErrorNBRunner

    runner = nbrunner.FriendlyNBRunner(_flow_class())
    with pytest.raises(NameError, match="helper"):
        runner.run()

    assert any(diag.code == "truncation-nameerror" for diag in seen)


def test_friendly_runner_reraises_original_exception(monkeypatch):
    seen = []

    class ValueErrorNBRunner:
        def __init__(self, *args, **kwargs):
            pass

        def run(self, **kwargs):
            raise ValueError("boom")

    monkeypatch.setattr(nbrunner, "_render_diagnostic", lambda diag: seen.append(diag))
    nbrunner._ORIGINAL_NBRUNNER = ValueErrorNBRunner

    runner = nbrunner.FriendlyNBRunner(_flow_class())
    with pytest.raises(ValueError, match="boom"):
        runner.run()

    assert any(diag.code == "generic-nbrunner-error" for diag in seen)


def test_load_ipython_extension_installs_patch_and_registers_magics(monkeypatch):
    calls = {"patch": 0, "register": 0}

    def fake_install():
        calls["patch"] += 1

    def fake_register(ipython):
        calls["register"] += 1
        calls["ipython"] = ipython

    monkeypatch.setattr("metaflow_jupyter.nbrunner.install_nbrunner_patch", fake_install)
    monkeypatch.setattr("metaflow_jupyter.magics.register_magics", fake_register)

    shell = object()
    metaflow_jupyter_pkg.load_ipython_extension(shell)
    metaflow_jupyter_pkg.load_ipython_extension(shell)

    assert calls["patch"] == 2
    assert calls["register"] == 2
    assert calls["ipython"] is shell

