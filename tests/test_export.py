"""Tests for metaflow_jupyter.export (mf-export MVP)."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import nbformat
import pytest

from metaflow_jupyter.export import (
    ExportError,
    build_flow_source,
    extract_steps,
    extract_support_code,
    load_notebook,
    main,
    parse_cells,
)


def _make_notebook(cells):
    return nbformat.v4.new_notebook(cells=cells)


def _write_notebook(path: Path, cells):
    nb = _make_notebook(cells)
    with path.open("w", encoding="utf-8") as handle:
        nbformat.write(nb, handle)


class TestParseAndSteps:
    def test_valid_step_detection(self):
        nb = _make_notebook(
            [
                nbformat.v4.new_code_cell("%%step start\nself.next(self.end)"),
                nbformat.v4.new_code_cell("import math"),
                nbformat.v4.new_markdown_cell("text"),
            ]
        )

        parsed = parse_cells(nb)
        steps = extract_steps(parsed)

        assert len(parsed) == 2
        assert len(steps) == 1
        assert steps[0].name == "start"
        assert "self.next(self.end)" in steps[0].body

    def test_duplicate_step_names_raise(self):
        nb = _make_notebook(
            [
                nbformat.v4.new_code_cell("%%step start\nself.next(self.end)"),
                nbformat.v4.new_code_cell("%%step start\nprint('dup')"),
            ]
        )

        parsed = parse_cells(nb)
        with pytest.raises(ExportError, match="Duplicate step name"):
            extract_steps(parsed)

    def test_no_steps_raise(self):
        nb = _make_notebook([nbformat.v4.new_code_cell("import os")])

        parsed = parse_cells(nb)
        with pytest.raises(ExportError, match="No '%%step <name>' cells"):
            extract_steps(parsed)

    @pytest.mark.parametrize(
        "magic",
        [
            "%%imports",
            "%%params",
            "%%join_step join",
            "%flow_decorator @project(name='x')",
            "%step_decorator train @retry(times=2)",
            "%run_flow MyFlow",
            "%show_flow",
            "%clear_flow",
            "%list_steps",
        ],
    )
    def test_unsupported_project_magics_raise_clear_error(self, magic):
        nb = _make_notebook([nbformat.v4.new_code_cell(f"{magic}\npass")])

        with pytest.raises(ExportError, match="supports only '%%step <name>'"):
            parse_cells(nb)


class TestSupportCodeExtraction:
    def test_includes_imports_helpers_and_literal_assignments(self):
        nb = _make_notebook(
            [
                nbformat.v4.new_code_cell(
                    "\n".join(
                        [
                            "import os",
                            "from math import sqrt",
                            "CONST = {'a': [1, 2, 3]}",
                            "VALUE: int = 7",
                            "def helper(x):",
                            "    return sqrt(x)",
                            "class Tool:",
                            "    pass",
                        ]
                    )
                ),
                nbformat.v4.new_code_cell("%%step start\nself.next(self.end)"),
            ]
        )

        parsed = parse_cells(nb)
        support_code = extract_support_code(parsed)

        assert "import os" in support_code
        assert "from math import sqrt" in support_code
        assert "CONST = {'a': [1, 2, 3]}" in support_code
        assert "VALUE: int = 7" in support_code
        assert "def helper(x):" in support_code
        assert "class Tool:" in support_code

    def test_skips_side_effect_statements(self):
        nb = _make_notebook(
            [
                nbformat.v4.new_code_cell(
                    "\n".join(
                        [
                            "import os",
                            "result = loader()",
                            "print('hello')",
                            "for i in range(2):",
                            "    print(i)",
                            "SAFE = 123",
                        ]
                    )
                ),
                nbformat.v4.new_code_cell("%%step start\nself.next(self.end)"),
            ]
        )

        parsed = parse_cells(nb)
        support_code = extract_support_code(parsed)

        assert "import os" in support_code
        assert "SAFE = 123" in support_code
        assert "loader" not in support_code
        assert "print(" not in support_code
        assert "for i in" not in support_code

    def test_non_python_non_step_cell_raises(self):
        nb = _make_notebook(
            [
                nbformat.v4.new_code_cell("%matplotlib inline"),
                nbformat.v4.new_code_cell("%%step start\nself.next(self.end)"),
            ]
        )

        parsed = parse_cells(nb)
        with pytest.raises(ExportError, match="Unable to parse non-step code cell"):
            extract_support_code(parsed)


class TestFlowSourceGeneration:
    def test_build_flow_source_valid_and_ordered_and_auto_end(self):
        nb = _make_notebook(
            [
                nbformat.v4.new_code_cell("%%step start\nself.next(self.train)"),
                nbformat.v4.new_code_cell(
                    "%%step train\nself.model = 'ok'\nself.next(self.end)"
                ),
            ]
        )

        parsed = parse_cells(nb)
        steps = extract_steps(parsed)
        source = build_flow_source(steps, support_code="")

        ast.parse(source)
        assert "class NotebookFlow(FlowSpec):" in source

        start_pos = source.index("def start(self):")
        train_pos = source.index("def train(self):")
        end_pos = source.index("def end(self):")
        assert start_pos < train_pos < end_pos
        assert "if __name__ == \"__main__\":" in source
        assert "NotebookFlow()" in source


class TestCLI:
    def test_cli_writes_output(self, tmp_path: Path, capsys):
        notebook_path = tmp_path / "flow.ipynb"
        output_path = tmp_path / "flow.py"

        _write_notebook(
            notebook_path,
            [
                nbformat.v4.new_code_cell("import math"),
                nbformat.v4.new_code_cell("%%step start\nself.next(self.end)"),
            ],
        )

        result = main([str(notebook_path), "--output", str(output_path)])

        assert result == 0
        assert output_path.exists()
        exported = output_path.read_text(encoding="utf-8")
        assert "class NotebookFlow(FlowSpec):" in exported
        assert "def start(self):" in exported
        assert "def end(self):" in exported

        out = capsys.readouterr().out
        assert "Exported flow to" in out

    def test_cli_prevents_overwrite_without_force(self, tmp_path: Path, capsys):
        notebook_path = tmp_path / "flow.ipynb"
        output_path = tmp_path / "flow.py"

        _write_notebook(
            notebook_path,
            [nbformat.v4.new_code_cell("%%step start\nself.next(self.end)")],
        )
        output_path.write_text("existing", encoding="utf-8")

        result = main([str(notebook_path), "--output", str(output_path)])

        assert result == 1
        assert output_path.read_text(encoding="utf-8") == "existing"

        err = capsys.readouterr().err
        assert "Output file already exists" in err

    def test_cli_force_overwrite(self, tmp_path: Path):
        notebook_path = tmp_path / "flow.ipynb"
        output_path = tmp_path / "flow.py"

        _write_notebook(
            notebook_path,
            [nbformat.v4.new_code_cell("%%step start\nself.next(self.end)")],
        )
        output_path.write_text("existing", encoding="utf-8")

        result = main(
            [str(notebook_path), "--output", str(output_path), "--force"]
        )

        assert result == 0
        exported = output_path.read_text(encoding="utf-8")
        assert "class NotebookFlow(FlowSpec):" in exported


class TestIntegration:
    def test_generated_flow_runs_with_metaflow(self, tmp_path: Path):
        notebook_path = tmp_path / "flow.ipynb"
        output_path = tmp_path / "generated_flow.py"

        _write_notebook(
            notebook_path,
            [
                nbformat.v4.new_code_cell(
                    "\n".join(
                        [
                            "def load_dataset():",
                            "    return [1, 2, 3]",
                        ]
                    )
                ),
                nbformat.v4.new_code_cell(
                    "\n".join(
                        [
                            "%%step start",
                            "self.data = load_dataset()",
                            "self.next(self.end)",
                        ]
                    )
                ),
            ],
        )

        assert main([str(notebook_path), "--output", str(output_path)]) == 0

        proc = subprocess.run(
            [sys.executable, str(output_path), "run"],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            env={
                **os.environ,
                "METAFLOW_DEFAULT_METADATA": "local",
                "METAFLOW_DATASTORE_SYSROOT_LOCAL": str(tmp_path / ".metaflow"),
            },
            check=False,
        )

        assert proc.returncode == 0, (
            f"stdout:\n{proc.stdout}\n\nstderr:\n{proc.stderr}"
        )


class TestNotebookLoading:
    def test_load_notebook_rejects_missing_file(self, tmp_path: Path):
        missing = tmp_path / "missing.ipynb"
        with pytest.raises(ExportError, match="Notebook not found"):
            load_notebook(missing)

    def test_load_notebook_rejects_invalid_json(self, tmp_path: Path):
        bad = tmp_path / "bad.ipynb"
        bad.write_text("{not json", encoding="utf-8")

        with pytest.raises(ExportError, match="Invalid .ipynb JSON|Invalid JSON"):
            load_notebook(bad)
