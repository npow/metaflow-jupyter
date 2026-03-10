"""Friendly NBRunner compatibility layer for notebook UX."""

from __future__ import annotations

import ast
import html
import os
import re
import traceback
from dataclasses import dataclass, field
from typing import Iterable, Optional, Set

_MISSING_MODULE_RE = re.compile(r"No module named ['\"]([^'\"]+)['\"]")
_UNDEFINED_NAME_RE = re.compile(r"name ['\"]([^'\"]+)['\"] is not defined")

_ORIGINAL_NBRUNNER = None


@dataclass
class CellAnalysis:
    """Facts about current-cell code that can guide diagnostics."""

    has_truncated_code: bool = False
    truncated_from_line: Optional[int] = None
    flow_class_name: Optional[str] = None
    defined_names: Set[str] = field(default_factory=set)


@dataclass
class Diagnostic:
    """Structured, renderable diagnostic payload."""

    code: str
    title: str
    summary: str
    actions: list[str]
    severity: str = "error"
    raw_detail: str = ""


def _safe_restore_cwd(original_cwd: str) -> None:
    try:
        os.chdir(original_cwd)
    except OSError:
        # Best effort: diagnostics are more useful than secondary restore errors.
        return


def _get_current_cell_source() -> Optional[str]:
    try:
        from IPython import get_ipython
    except Exception:
        return None

    ipython = get_ipython()
    if ipython is None:
        return None

    history_manager = getattr(ipython, "history_manager", None)
    if history_manager is None:
        return None

    history = getattr(history_manager, "input_hist_raw", None)
    if not history:
        return None
    return history[-1]


def _collect_target_names(target: ast.expr) -> Set[str]:
    names: Set[str] = set()
    if isinstance(target, ast.Name):
        names.add(target.id)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for item in target.elts:
            names.update(_collect_target_names(item))
    return names


def _collect_defined_names(statements: Iterable[ast.stmt]) -> Set[str]:
    names: Set[str] = set()
    for stmt in statements:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(stmt.name)
        elif isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                names.update(_collect_target_names(target))
        elif isinstance(stmt, ast.AnnAssign):
            names.update(_collect_target_names(stmt.target))
        elif isinstance(stmt, ast.Import):
            for alias in stmt.names:
                if alias.asname:
                    names.add(alias.asname)
                else:
                    names.add(alias.name.split(".")[0])
        elif isinstance(stmt, ast.ImportFrom):
            for alias in stmt.names:
                if alias.asname:
                    names.add(alias.asname)
                else:
                    names.add(alias.name)
    return names


def _find_flow_class(tree: ast.Module, flow_name: Optional[str]) -> tuple[int, ast.ClassDef] | tuple[None, None]:
    if flow_name:
        for idx, node in enumerate(tree.body):
            if isinstance(node, ast.ClassDef) and node.name == flow_name:
                return idx, node

    for idx, node in enumerate(tree.body):
        if isinstance(node, ast.ClassDef):
            return idx, node
    return None, None


def _analyze_cell_for_truncation(flow) -> CellAnalysis:
    source = _get_current_cell_source()
    if not source:
        return CellAnalysis()

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return CellAnalysis()

    flow_name = getattr(flow, "__name__", None)
    class_index, flow_class = _find_flow_class(tree, flow_name)
    if flow_class is None or class_index is None:
        return CellAnalysis()

    lines = source.splitlines()
    end_lineno = flow_class.end_lineno or 0
    below_lines = lines[end_lineno:]
    has_truncated_code = any(
        line.strip() and not line.strip().startswith("#")
        for line in below_lines
    )
    if not has_truncated_code:
        return CellAnalysis(
            has_truncated_code=False,
            flow_class_name=flow_class.name,
        )

    truncated_statements = tree.body[class_index + 1 :]
    defined_names = _collect_defined_names(truncated_statements)

    return CellAnalysis(
        has_truncated_code=True,
        truncated_from_line=end_lineno + 1,
        flow_class_name=flow_class.name,
        defined_names=defined_names,
    )


def _extract_missing_module(text: str) -> Optional[str]:
    match = _MISSING_MODULE_RE.search(text)
    if match:
        return match.group(1)
    return None


def _extract_undefined_name(text: str) -> Optional[str]:
    match = _UNDEFINED_NAME_RE.search(text)
    if match:
        return match.group(1)
    return None


def _is_flowspec_detection_error(exc: Exception, raw_detail: str) -> bool:
    message = str(exc)
    if isinstance(exc, ModuleNotFoundError) and "inherits from 'FlowSpec'" in message:
        return True
    if isinstance(exc, AttributeError):
        has_id_error = "object has no attribute 'id'" in message
        mentions_flowfile = "format_flowfile" in raw_detail
        if has_id_error and mentions_flowfile:
            return True
    return False


def _classify_exception(exc: Exception, raw_detail: str, cell: CellAnalysis) -> Diagnostic:
    detail = raw_detail or str(exc)

    if (
        isinstance(exc, TypeError)
        and "_vendor/typing_extensions.py" in detail
    ):
        return Diagnostic(
            code="vendored-typing-extensions",
            title="Metaflow vendored typing_extensions conflict",
            summary=(
                "The run failed inside Metaflow's vendored typing_extensions, which "
                "can conflict with project dependencies under Runner/NBRunner."
            ),
            actions=[
                "Try reproducing with `python flow.py run` to confirm the NBRunner-specific path.",
                "Minimize or isolate typing_extensions/pydantic usage in module top-level imports.",
                "If reproducible, link this failure to Netflix/metaflow#2462 in your report.",
            ],
            raw_detail=detail,
        )

    missing_module = _extract_missing_module(detail)
    if missing_module and (
        isinstance(exc, RuntimeError)
        or "Error executing:" in detail
        or "Stderr:" in detail
    ):
        return Diagnostic(
            code="subprocess-missing-module",
            title="Missing module in NBRunner subprocess",
            summary=(
                f"The flow subprocess could not import '{missing_module}'. "
                "Notebook and subprocess environments may differ."
            ),
            actions=[
                f"Install '{missing_module}' in the active runtime environment.",
                "Restart kernel after installation so NBRunner sees updated packages.",
                "Verify the missing import is available in the same interpreter used by Metaflow Runner.",
            ],
            raw_detail=detail,
        )

    if _is_flowspec_detection_error(exc, detail):
        return Diagnostic(
            code="flowspec-detection",
            title="FlowSpec class was not detected cleanly",
            summary=(
                "NBRunner expects a flow class directly inheriting from FlowSpec in "
                "the current cell. Indirect inheritance and certain base expressions "
                "can fail upstream parsing."
            ),
            actions=[
                "Define your flow class in the active cell as `class MyFlow(FlowSpec): ...`.",
                "If using a custom base class, define it above the flow class in the same cell.",
                "Avoid complex base expressions when running via NBRunner.",
            ],
            raw_detail=detail,
        )

    if isinstance(exc, NameError):
        missing_name = _extract_undefined_name(str(exc))
        if missing_name and missing_name in cell.defined_names:
            return Diagnostic(
                code="truncation-nameerror",
                title="NameError likely caused by NBRunner cell truncation",
                summary=(
                    f"'{missing_name}' appears to be defined below your FlowSpec class, "
                    "but upstream NBRunner truncates code after the flow class."
                ),
                actions=[
                    "Move helper functions/imports/constants above the flow class definition.",
                    "Keep only the flow class and execution guard in the final section of the cell.",
                ],
                raw_detail=detail,
            )

    return Diagnostic(
        code="generic-nbrunner-error",
        title="NBRunner execution failed",
        summary="NBRunner raised an exception. See the raw traceback for full context.",
        actions=[
            "Review the traceback and subprocess stderr details below.",
            "Retry after fixing the first failing import/type/runtime error.",
        ],
        raw_detail=detail,
    )


def _build_truncation_warning(cell: CellAnalysis) -> Diagnostic:
    flow_name = cell.flow_class_name or "FlowSpec class"
    line_hint = (
        f" starting at line {cell.truncated_from_line}"
        if cell.truncated_from_line is not None
        else ""
    )
    return Diagnostic(
        code="truncation-warning",
        title="Code below flow class will be dropped by NBRunner",
        summary=(
            f"NBRunner currently truncates notebook cell code after `{flow_name}`. "
            f"Additional code{line_hint} will not be included in the generated flow file."
        ),
        actions=[
            "Move helpers/imports/constants above the flow class definition.",
            "Keep post-class code minimal (ideally only `if __name__ == '__main__':`).",
        ],
        severity="warning",
    )


def _render_diagnostic(diagnostic: Diagnostic) -> None:
    title = html.escape(diagnostic.title)
    summary = html.escape(diagnostic.summary)
    actions_html = "".join(
        f"<li>{html.escape(action)}</li>" for action in diagnostic.actions
    )
    raw_detail = html.escape((diagnostic.raw_detail or "").strip())

    if diagnostic.severity == "warning":
        border_color = "#b54708"
        bg_color = "#fffaeb"
        label = "Warning"
    else:
        border_color = "#b42318"
        bg_color = "#fef3f2"
        label = "Error"

    panel = (
        f"<div style='border:1px solid {border_color}; border-left:6px solid {border_color}; "
        f"padding:12px; background:{bg_color}; border-radius:6px; margin:8px 0;'>"
        f"<div style='font-weight:600; margin-bottom:6px;'>{label}: {title}</div>"
        f"<div style='margin-bottom:8px;'>{summary}</div>"
        f"<ul style='margin:0 0 8px 18px; padding:0;'>{actions_html}</ul>"
    )
    if raw_detail:
        panel += (
            "<details style='margin-top:8px;'>"
            "<summary style='cursor:pointer;'>Raw error details</summary>"
            f"<pre style='white-space:pre-wrap; margin-top:8px;'>{raw_detail}</pre>"
            "</details>"
        )
    panel += "</div>"

    try:
        from IPython.display import HTML, display
    except Exception:
        print(f"{label}: {diagnostic.title}")
        print(diagnostic.summary)
        for action in diagnostic.actions:
            print(f"- {action}")
        if raw_detail:
            print("Raw error details:")
            print(diagnostic.raw_detail)
        return

    try:
        display(HTML(panel))
    except Exception:
        print(f"{label}: {diagnostic.title}")
        print(diagnostic.summary)


def _get_upstream_nbrunner():
    global _ORIGINAL_NBRUNNER
    if _ORIGINAL_NBRUNNER is not None:
        return _ORIGINAL_NBRUNNER

    import metaflow.runner.nbrun as metaflow_nbrun

    if metaflow_nbrun.NBRunner is FriendlyNBRunner:
        raise RuntimeError("Original NBRunner reference is unavailable.")
    _ORIGINAL_NBRUNNER = metaflow_nbrun.NBRunner
    return _ORIGINAL_NBRUNNER


class FriendlyNBRunner:
    """Wrapper around Metaflow NBRunner with friendly diagnostics."""

    def __init__(
        self,
        flow,
        show_output: bool = True,
        profile: Optional[str] = None,
        env: Optional[dict] = None,
        base_dir: Optional[str] = None,
        file_read_timeout: int = 3600,
        **kwargs,
    ):
        self._cell_analysis = _analyze_cell_for_truncation(flow)
        upstream_cls = _get_upstream_nbrunner()
        original_cwd = os.getcwd()
        try:
            self._inner = upstream_cls(
                flow,
                show_output=show_output,
                profile=profile,
                env=env,
                base_dir=base_dir,
                file_read_timeout=file_read_timeout,
                **kwargs,
            )
        except Exception as exc:
            self._handle_exception(exc)
            raise
        finally:
            _safe_restore_cwd(original_cwd)

        if self._cell_analysis.has_truncated_code:
            _render_diagnostic(_build_truncation_warning(self._cell_analysis))

    def _handle_exception(self, exc: Exception) -> None:
        raw_detail = "".join(
            traceback.format_exception(type(exc), exc, exc.__traceback__)
        )
        diagnostic = _classify_exception(exc, raw_detail, self._cell_analysis)
        _render_diagnostic(diagnostic)

    def _invoke(self, callback, **kwargs):
        original_cwd = os.getcwd()
        try:
            return callback(**kwargs)
        except Exception as exc:
            self._handle_exception(exc)
            raise
        finally:
            _safe_restore_cwd(original_cwd)

    async def _invoke_async(self, callback, **kwargs):
        original_cwd = os.getcwd()
        try:
            return await callback(**kwargs)
        except Exception as exc:
            self._handle_exception(exc)
            raise
        finally:
            _safe_restore_cwd(original_cwd)

    def nbrun(self, **kwargs):
        return self._invoke(self._inner.nbrun, **kwargs)

    def nbresume(self, **kwargs):
        return self._invoke(self._inner.nbresume, **kwargs)

    def run(self, **kwargs):
        return self._invoke(self._inner.run, **kwargs)

    def resume(self, **kwargs):
        return self._invoke(self._inner.resume, **kwargs)

    async def async_run(self, **kwargs):
        return await self._invoke_async(self._inner.async_run, **kwargs)

    async def async_resume(self, **kwargs):
        return await self._invoke_async(self._inner.async_resume, **kwargs)

    def cleanup(self):
        return self._invoke(self._inner.cleanup)

    def __getattr__(self, item):
        return getattr(self._inner, item)


def install_nbrunner_patch():
    """Install FriendlyNBRunner patch into metaflow modules."""
    import metaflow
    import metaflow.runner.nbrun as metaflow_nbrun

    global _ORIGINAL_NBRUNNER

    if (
        metaflow.NBRunner is FriendlyNBRunner
        and metaflow_nbrun.NBRunner is FriendlyNBRunner
    ):
        return FriendlyNBRunner

    if _ORIGINAL_NBRUNNER is None:
        if metaflow_nbrun.NBRunner is not FriendlyNBRunner:
            _ORIGINAL_NBRUNNER = metaflow_nbrun.NBRunner
        elif metaflow.NBRunner is not FriendlyNBRunner:
            _ORIGINAL_NBRUNNER = metaflow.NBRunner
        else:
            raise RuntimeError("Unable to locate original NBRunner for patching.")

    metaflow.NBRunner = FriendlyNBRunner
    metaflow_nbrun.NBRunner = FriendlyNBRunner
    return FriendlyNBRunner

