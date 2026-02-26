"""IPython magic commands for Metaflow."""
import os
import tempfile
from IPython.core.magic import Magics, magics_class, cell_magic, line_magic

from .registry import _registry
from .assembler import assemble_flow


@magics_class
class MetaflowMagics(Magics):

    @cell_magic
    def step(self, line, cell):
        """
        %%step <name>
        Register this cell as a Metaflow step.

        Example:
            %%step start
            self.data = [1, 2, 3]
            self.next(self.process)
        """
        name = line.strip()
        if not name:
            raise ValueError(
                "%%step requires a step name as the first argument.\n"
                "Example:  %%step start"
            )
        _registry.add(name, cell, step_type="normal")
        print(
            f"[metaflow-jupyter] Step '{name}' registered. "
            f"Steps so far: {_registry.names}"
        )

    @cell_magic
    def join_step(self, line, cell):
        """
        %%join_step <name>
        Register a Metaflow join step — generates def step(self, inputs):
        self.next(...) is optional for join steps.

        Example:
            %%join_step join_results
            self.results = [i.result for i in inputs]
            self.next(self.end)
        """
        name = line.strip()
        if not name:
            raise ValueError(
                "%%join_step requires a step name as the first argument.\n"
                "Example:  %%join_step join_results"
            )
        _registry.add(name, cell, step_type="join")
        print(
            f"[metaflow-jupyter] Join step '{name}' registered. "
            f"Steps so far: {_registry.names}"
        )

    @line_magic
    def flow_decorator(self, line):
        """
        %flow_decorator <decorator>
        Attach a decorator to the FlowSpec class itself.
        Can be called multiple times to stack decorators.
        Must be called before %run_flow.

        Example:
            %flow_decorator @project(name="myproject")
            %flow_decorator @schedule(daily=True)
        """
        decorator = line.strip()
        if not decorator:
            raise ValueError(
                "%flow_decorator requires a decorator argument.\n"
                'Example:  %flow_decorator @project(name="myproject")'
            )
        _registry.add_flow_decorator(decorator)
        print(
            f"[metaflow-jupyter] Flow decorator '{decorator.strip()}' registered."
        )

    @cell_magic
    def imports(self, line, cell):
        """
        %%imports
        Register imports to include at the top of the assembled flow file.
        Running it again overwrites the previous imports.

        Example:
            %%imports
            import pandas as pd
            from sklearn.linear_model import LogisticRegression
        """
        _registry.set_imports(cell)
        print(
            f"[metaflow-jupyter] Imports registered "
            f"({len(cell.splitlines())} lines)."
        )

    @cell_magic
    def params(self, line, cell):
        """
        %%params
        Define class-level attributes injected on the FlowSpec.
        Assignments must use valid Python identifier variable names.
        Running it again overwrites the previous params.
        'Parameter' is auto-imported if params are present.
        Parameter(...) assignments are common, but not strictly required.

        Example:
            %%params
            alpha = Parameter("alpha", default=0.01, help="Learning rate")
            batch_size = Parameter("batch_size", default=32)
        """
        _registry.set_params(cell)
        print(
            f"[metaflow-jupyter] Parameters registered "
            f"({len(cell.splitlines())} lines)."
        )

    @line_magic
    def step_decorator(self, line):
        """
        %step_decorator <step_name> <decorator>
        Attach a decorator to an already-registered step.
        Must be called AFTER the %%step cell for that step.
        Can be called multiple times to stack decorators.

        Example:
            %step_decorator train @retry(times=3)
            %step_decorator train @batch(memory=4096, cpu=2)
        """
        parts = line.strip().split(None, 1)  # split on first whitespace only
        if len(parts) != 2:
            raise ValueError(
                "%step_decorator requires two arguments: step name and decorator.\n"
                "Example:  %step_decorator train @retry(times=3)"
            )
        step_name, decorator = parts
        _registry.add_decorator(step_name, decorator)
        print(
            f"[metaflow-jupyter] Decorator '{decorator}' "
            f"attached to step '{step_name}'."
        )

    @line_magic
    def run_flow(self, line):
        """
        %run_flow [FlowName]
        Assemble registered cells into a FlowSpec and run it.
        Returns a Metaflow Run object.

        Example:
            run = %run_flow MyFlow
        """
        from metaflow import Runner

        flow_name = line.strip() or "NotebookFlow"
        source = assemble_flow(_registry, flow_name)

        tmp = tempfile.NamedTemporaryFile(
            mode="w",
            suffix=".py",
            prefix=f"{flow_name}_",
            delete=False,
            dir=tempfile.gettempdir(),
        )
        tmp.write(source)
        tmp.close()

        print(f"[metaflow-jupyter] Assembled flow -> {tmp.name}")
        print("-" * 60)
        print(source)
        print("-" * 60)

        try:
            with Runner(tmp.name, show_output=True).run() as running:
                run = running.run
            print(f"[metaflow-jupyter] Run complete: {run}")
            return run
        finally:
            os.unlink(tmp.name)

    @line_magic
    def show_flow(self, line):
        """Print assembled flow source without running."""
        flow_name = line.strip() or "NotebookFlow"
        print(assemble_flow(_registry, flow_name))

    @line_magic
    def clear_flow(self, line):
        """
        %clear_flow
        Clear all registered steps, imports, params, and decorators.
        Prints a summary of what was cleared so you know what you're resetting.

        Example:
            %clear_flow
        """
        summary = []
        if _registry.names:
            summary.append(f"steps: {_registry.names}")
        if _registry.imports:
            summary.append("imports: yes")
        if _registry.params:
            summary.append("params: yes")
        if _registry.flow_decorators:
            summary.append(f"flow decorators: {_registry.flow_decorators}")

        _registry.clear()

        if summary:
            print(f"[metaflow-jupyter] Cleared — {', '.join(summary)}")
        else:
            print("[metaflow-jupyter] Registry was already empty.")

    @line_magic
    def list_steps(self, line):
        """Show registered steps, their type, and attached decorators."""
        if not _registry:
            print("[metaflow-jupyter] No steps registered.")
            return
        if _registry.flow_decorators:
            print(f"  flow: {', '.join(_registry.flow_decorators)}")
        for i, entry in enumerate(_registry.steps, 1):
            kind = entry.step_type
            decs = ", ".join(entry.decorators) or "none"
            print(f"  {i}. {entry.name} ({kind})  [decorators: {decs}]")


def register_magics(ipython):
    """Register all metaflow-jupyter magics with the IPython instance."""
    ipython.register_magics(MetaflowMagics)