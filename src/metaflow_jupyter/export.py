"""Convert notebooks with %%step cells to standalone Metaflow flow files."""

from __future__ import annotations

import argparse
import ast
import json
import keyword
import sys
import textwrap
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional

import nbformat
from nbformat.reader import NotJSONError
from nbformat.validator import NotebookValidationError


UNSUPPORTED_PROJECT_MAGICS = (
    "%%imports",
    "%%params",
    "%%join_step",
    "%flow_decorator",
    "%step_decorator",
    "%run_flow",
    "%show_flow",
    "%clear_flow",
    "%list_steps",
)


class ExportError(Exception):
    """Raised when notebook export cannot be completed safely."""


@dataclass(frozen=True)
class ParsedCell:
    """A parsed notebook code cell classified for export."""

    cell_index: int
    source: str
    kind: str  # "step" or "support"
    step_name: Optional[str] = None
    step_body: Optional[str] = None


@dataclass(frozen=True)
class StepSpec:
    """A parsed step definition extracted from a %%step cell."""

    name: str
    body: str
    cell_index: int


def load_notebook(path: str | Path):
    """Read and validate a notebook file."""
    notebook_path = Path(path)
    if not notebook_path.exists():
        raise ExportError(f"Notebook not found: {notebook_path}")
    if notebook_path.is_dir():
        raise ExportError(f"Expected a notebook file, got directory: {notebook_path}")

    try:
        with notebook_path.open("r", encoding="utf-8") as handle:
            notebook = nbformat.read(handle, as_version=4)
        nbformat.validate(notebook)
        return notebook
    except NotJSONError as exc:
        raise ExportError(f"Invalid .ipynb JSON in '{notebook_path}': {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ExportError(
            f"Invalid JSON in '{notebook_path}' at line {exc.lineno}, "
            f"column {exc.colno}: {exc.msg}"
        ) from exc
    except NotebookValidationError as exc:
        raise ExportError(f"Notebook validation failed for '{notebook_path}': {exc}") from exc
    except OSError as exc:
        raise ExportError(f"Failed to read notebook '{notebook_path}': {exc}") from exc


def parse_cells(notebook) -> List[ParsedCell]:
    """Classify code cells into step cells and support-code cells."""
    parsed: List[ParsedCell] = []

    for cell_index, cell in enumerate(notebook.cells, start=1):
        if cell.get("cell_type") != "code":
            continue

        source = cell.get("source", "")
        first_nonempty = _first_nonempty_line(source)
        if first_nonempty is None:
            continue

        unsupported_magic = _matching_unsupported_magic(first_nonempty)
        if unsupported_magic is not None:
            raise ExportError(
                f"Unsupported magic '{unsupported_magic}' in code cell {cell_index}. "
                "mf-export MVP currently supports only '%%step <name>' cells and "
                "regular Python support cells."
            )

        if _is_magic_command(first_nonempty, "%%step"):
            step_name = _parse_step_name(first_nonempty, cell_index)
            step_body = _extract_step_body(source)
            parsed.append(
                ParsedCell(
                    cell_index=cell_index,
                    source=source,
                    kind="step",
                    step_name=step_name,
                    step_body=step_body,
                )
            )
            continue

        parsed.append(ParsedCell(cell_index=cell_index, source=source, kind="support"))

    return parsed


def extract_steps(cells: Iterable[ParsedCell]) -> List[StepSpec]:
    """Extract validated steps in notebook order."""
    steps: List[StepSpec] = []
    seen: dict[str, int] = {}

    for cell in cells:
        if cell.kind != "step":
            continue

        assert cell.step_name is not None
        assert cell.step_body is not None

        if cell.step_name in seen:
            first_index = seen[cell.step_name]
            raise ExportError(
                f"Duplicate step name '{cell.step_name}' found in code cell "
                f"{cell.cell_index} (already defined in code cell {first_index})."
            )

        seen[cell.step_name] = cell.cell_index
        steps.append(StepSpec(name=cell.step_name, body=cell.step_body, cell_index=cell.cell_index))

    if not steps:
        raise ExportError(
            "No '%%step <name>' cells were found in the notebook. "
            "Add at least one %%step cell before exporting."
        )

    return steps


def extract_support_code(cells: Iterable[ParsedCell]) -> str:
    """Extract imports and safe top-level helpers from non-step cells."""
    selected_statements: List[str] = []

    for cell in cells:
        if cell.kind != "support":
            continue

        try:
            tree = ast.parse(cell.source)
        except SyntaxError as exc:
            raise ExportError(
                f"Unable to parse non-step code cell {cell.cell_index}: {exc.msg}. "
                "MVP export expects regular Python in non-step cells (no notebook-only "
                "magic or shell syntax)."
            ) from exc

        for stmt in tree.body:
            if _is_safe_support_statement(stmt):
                selected_statements.append(ast.unparse(stmt))

    return "\n\n".join(selected_statements)


def build_flow_source(step_specs: Iterable[StepSpec], support_code: str) -> str:
    """Build a runnable Metaflow flow source file from parsed notebook content."""
    flow_name = "NotebookFlow"
    steps = list(step_specs)
    step_names = [step.name for step in steps]

    if "end" not in step_names:
        steps.append(StepSpec(name="end", body="pass", cell_index=-1))

    chunks: List[str] = ["from metaflow import FlowSpec, step"]

    if support_code.strip():
        chunks.append("")
        chunks.append(support_code.strip())

    chunks.append("")
    chunks.append(f"class {flow_name}(FlowSpec):")

    for step in steps:
        body = textwrap.dedent(step.body).strip("\n")
        if not body.strip():
            body = "pass"
        indented_body = textwrap.indent(body, " " * 8)

        chunks.append("")
        chunks.append("    @step")
        chunks.append(f"    def {step.name}(self):")
        chunks.append(indented_body)

    chunks.append("")
    chunks.append("if __name__ == \"__main__\":")
    chunks.append(f"    {flow_name}()")
    chunks.append("")

    return "\n".join(chunks)


def validate_source(source: str) -> None:
    """Validate generated source before writing it out."""
    try:
        ast.parse(source)
    except SyntaxError as exc:
        raise ExportError(
            f"Generated flow source is invalid Python (line {exc.lineno}): {exc.msg}"
        ) from exc


def write_output(path: str | Path, source: str, force: bool = False) -> Path:
    """Write generated source, guarding against accidental overwrite."""
    output_path = Path(path)

    if output_path.exists() and not force:
        raise ExportError(
            f"Output file already exists: {output_path}. "
            "Use --force to overwrite it."
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(source, encoding="utf-8")
    return output_path


def main(argv: Optional[Iterable[str]] = None) -> int:
    """CLI entrypoint for mf-export."""
    parser = argparse.ArgumentParser(
        prog="mf-export",
        description="Export notebook %%step cells into a standalone Metaflow flow file.",
    )
    parser.add_argument("notebook_path", help="Path to input .ipynb notebook")
    parser.add_argument("--output", required=True, help="Path to output .py file")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite the output file if it already exists",
    )

    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        notebook = load_notebook(args.notebook_path)
        parsed_cells = parse_cells(notebook)
        step_specs = extract_steps(parsed_cells)
        support_code = extract_support_code(parsed_cells)
        source = build_flow_source(step_specs, support_code)
        validate_source(source)
        output_path = write_output(args.output, source, force=args.force)
    except ExportError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"Exported flow to {output_path}")
    return 0


def _first_nonempty_line(source: str) -> Optional[str]:
    for line in source.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return None


def _is_magic_command(line: str, magic: str) -> bool:
    return line == magic or line.startswith(f"{magic} ")


def _matching_unsupported_magic(line: str) -> Optional[str]:
    for magic in UNSUPPORTED_PROJECT_MAGICS:
        if _is_magic_command(line, magic):
            return magic
    return None


def _parse_step_name(first_nonempty_line: str, cell_index: int) -> str:
    raw = first_nonempty_line[len("%%step") :].strip()
    tokens = raw.split()
    if len(tokens) != 1:
        raise ExportError(
            f"Invalid %%step header in code cell {cell_index}: '{first_nonempty_line}'. "
            "Expected exactly: %%step <identifier>."
        )

    step_name = tokens[0]
    if not step_name.isidentifier() or keyword.iskeyword(step_name):
        raise ExportError(
            f"Invalid step name '{step_name}' in code cell {cell_index}. "
            "Step names must be valid Python identifiers."
        )
    return step_name


def _extract_step_body(source: str) -> str:
    lines = source.splitlines()
    for idx, line in enumerate(lines):
        if line.strip():
            return "\n".join(lines[idx + 1 :])
    return ""


def _is_safe_support_statement(stmt: ast.stmt) -> bool:
    if isinstance(stmt, (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return True
    return _is_safe_literal_assignment(stmt)


def _is_safe_literal_assignment(stmt: ast.stmt) -> bool:
    if isinstance(stmt, ast.Assign):
        if not stmt.targets:
            return False
        if not all(_is_safe_assignment_target(target) for target in stmt.targets):
            return False
        return _is_literal_expr(stmt.value)

    if isinstance(stmt, ast.AnnAssign):
        if stmt.value is None:
            return False
        if not _is_safe_assignment_target(stmt.target):
            return False
        return _is_literal_expr(stmt.value)

    return False


def _is_safe_assignment_target(target: ast.expr) -> bool:
    if isinstance(target, ast.Name):
        return True
    if isinstance(target, (ast.Tuple, ast.List)):
        return all(isinstance(item, ast.Name) for item in target.elts)
    return False


def _is_literal_expr(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return True

    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return all(_is_literal_expr(item) for item in node.elts)

    if isinstance(node, ast.Dict):
        return all(
            (key is None or _is_literal_expr(key)) and _is_literal_expr(value)
            for key, value in zip(node.keys, node.values)
        )

    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        return isinstance(node.operand, ast.Constant) and isinstance(
            node.operand.value, (int, float, complex)
        )

    return False
