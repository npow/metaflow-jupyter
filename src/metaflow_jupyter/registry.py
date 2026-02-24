"""In-kernel registry of %%step definitions."""
from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class StepEntry:
    name: str
    source: str
    decorators: List[str] = field(default_factory=list)  # e.g. ["@retry(times=3)"]
    is_join: bool = False  # True -> def step(self, inputs):


class StepRegistry:
    def __init__(self):
        self._steps: List[StepEntry] = []
        self._imports: Optional[str] = None
        self._params: Optional[str] = None        # from %%params cell
        self._flow_decorators: List[str] = []    # from %flow_decorator

    def add(self, name: str, source: str):
        if not name.isidentifier():
            raise ValueError(f"'{name}' is not a valid Python identifier.")
        if name in self.names:
            raise ValueError(
                f"Step '{name}' already registered. "
                "Run %clear_flow to start fresh."
            )
        if name == "end":
            if "self.next(" in source:
                raise ValueError(
                    "The 'end' step must not call self.next(). "
                    "Just remove it — Metaflow treats 'end' as the terminal step."
                )
        else:
            if "self.next(" not in source:
                raise ValueError(
                    f"Step '{name}' has no self.next() call. "
                    "Every step except 'end' must declare the next step in the DAG."
                )
        self._steps.append(StepEntry(name=name, source=source))

    def add_join(self, name: str, source: str):
        """
        Register a join step — generates def step(self, inputs): instead of
        def step(self):. Called by %%join_step magic.
        """
        if not name.isidentifier():
            raise ValueError(f"'{name}' is not a valid Python identifier.")
        if name in self.names:
            raise ValueError(
                f"Step '{name}' already registered. "
                "Run %clear_flow to start fresh."
            )
        # Join steps may or may not call self.next() — allow both
        self._steps.append(StepEntry(name=name, source=source, is_join=True))

    def add_flow_decorator(self, decorator: str):
        """
        Attach a decorator to the FlowSpec class itself.
        e.g. '@project(name=\"myproject\")' or '@schedule(daily=True)'.
        """
        if not decorator.startswith("@"):
            decorator = f"@{decorator}"
        self._flow_decorators.append(decorator)
        print(f"[metaflow-jupyter] Flow decorator '{decorator}' registered.")

    def add_decorator(self, step_name: str, decorator: str):
        """
        Attach a decorator string to an already-registered step.
        decorator should be the full decorator expression, e.g. '@retry(times=3)'.
        """
        if step_name not in self.names:
            raise ValueError(
                f"Step '{step_name}' not found. "
                "Register it with %%step first, then attach decorators."
            )
        if not decorator.startswith("@"):
            decorator = f"@{decorator}"
        entry = next(s for s in self._steps if s.name == step_name)
        entry.decorators.append(decorator)
        print(
            f"[metaflow-jupyter] Decorator '{decorator}' "
            f"attached to step '{step_name}'."
        )

    def set_imports(self, source: str):
        """Store %%imports cell source. Overwrites previous imports."""
        self._imports = source.strip()
        print(
            f"[metaflow-jupyter] Imports registered "
            f"({len(source.splitlines())} lines)."
        )

    def set_params(self, source: str):
        """Store %%params cell source. Overwrites previous params."""
        self._params = source.strip()
        print(
            f"[metaflow-jupyter] Parameters registered "
            f"({len(source.splitlines())} lines)."
        )

    def clear(self):
        self._steps.clear()
        self._imports = None
        self._params = None
        self._flow_decorators.clear()

    @property
    def imports(self) -> Optional[str]:
        return self._imports

    @property
    def params(self) -> Optional[str]:
        return self._params

    @property
    def flow_decorators(self) -> List[str]:
        return list(self._flow_decorators)

    @property
    def names(self) -> List[str]:
        return [s.name for s in self._steps]

    @property
    def steps(self) -> List[StepEntry]:
        return list(self._steps)

    def __len__(self):
        return len(self._steps)

    def __bool__(self):
        return len(self._steps) > 0


# Module-level singleton — one registry per kernel session
_registry = StepRegistry()