"""In-kernel registry of %%step definitions."""
import ast
import keyword
from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class StepEntry:
    name: str
    source: str
    ast_tree: ast.Module
    next_steps: List[str]
    step_type: str
    decorators: List[str] = field(default_factory=list)  # e.g. ["@retry(times=3)"]

    @property
    def is_join(self) -> bool:
        return self.step_type == "join"


class _SelfNextCallCollector(ast.NodeVisitor):
    """Collect self.next(...) targets from executable step body statements."""

    def __init__(self):
        self.next_steps: List[str] = []

    def visit_Call(self, node: ast.Call):
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "next"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "self"
        ):
            for arg in node.args:
                if (
                    isinstance(arg, ast.Attribute)
                    and isinstance(arg.value, ast.Name)
                    and arg.value.id == "self"
                ):
                    self.next_steps.append(arg.attr)
                elif isinstance(arg, ast.Name):
                    self.next_steps.append(arg.id)
        self.generic_visit(node)

    # Ignore nested scopes; only top-level executable step body should count.
    def visit_FunctionDef(self, node: ast.FunctionDef):
        return None

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef):
        return None

    def visit_ClassDef(self, node: ast.ClassDef):
        return None

    def visit_Lambda(self, node: ast.Lambda):
        return None


class StepRegistry:
    def __init__(self):
        self._steps: List[StepEntry] = []
        self._imports: Optional[str] = None
        self._params: Optional[str] = None        # from %%params cell
        self._flow_decorators: List[str] = []    # from %flow_decorator

    def add(self, name: str, source: str, step_type: str = "normal"):
        self._validate_step_registration(name, step_type)
        tree = self._parse_source_tree(name, source)
        next_steps = self._extract_next_calls(tree)
        self._validate_step_logic(name, step_type, tree, next_steps)
        self._steps.append(
            StepEntry(
                name=name,
                source=source,
                ast_tree=tree,
                next_steps=next_steps,
                step_type=step_type,
            )
        )

    def add_flow_decorator(self, decorator: str):
        """
        Attach a decorator to the FlowSpec class itself.
        e.g. '@project(name="myproject")'.
        """
        validated_decorator, decorator_fingerprint = self._validate_metaflow_decorator(
            decorator, kind="flow"
        )
        existing_fingerprints = {
            self._decorator_fingerprint(existing) for existing in self._flow_decorators
        }
        if decorator_fingerprint in existing_fingerprints:
            raise ValueError(
                f"Flow decorator '{validated_decorator}' is already registered."
            )
        self._flow_decorators.append(validated_decorator)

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
        validated_decorator, decorator_fingerprint = self._validate_metaflow_decorator(
            decorator, kind="step"
        )
        entry = next(s for s in self._steps if s.name == step_name)
        existing_fingerprints = {
            self._decorator_fingerprint(existing) for existing in entry.decorators
        }
        if decorator_fingerprint in existing_fingerprints:
            raise ValueError(
                f"Decorator '{validated_decorator}' is already attached "
                f"to step '{step_name}'."
            )
        entry.decorators.append(validated_decorator)

    def set_params(self, source: str):
        """Store %%params cell source. Overwrites previous params."""
        self._validate_params_source(source)
        self._params = source.strip()

    def set_imports(self, source: str):
        """Store %%imports cell source. Overwrites previous imports."""
        self._imports = source.strip()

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

    def _validate_step_registration(self, name: str, step_type: str):
        if not name.isidentifier():
            raise ValueError(f"'{name}' is not a valid Python identifier.")
        if keyword.iskeyword(name):
            raise ValueError(f"'{name}' is a Python keyword and cannot be used as a step name.")
        if name in self.names:
            raise ValueError(
                f"Step '{name}' already registered. "
                "Run %clear_flow to start fresh."
            )
        if step_type not in {"normal", "join"}:
            raise ValueError(
                f"Invalid step_type '{step_type}'. Use 'normal' or 'join'."
            )

    def _parse_source_tree(self, name: str, source: str) -> ast.Module:
        try:
            return ast.parse(source)
        except SyntaxError as error:
            line = error.lineno if error.lineno is not None else "?"
            raise ValueError(
                f"Step '{name}' has invalid Python source (line {line}): {error.msg}"
            ) from error

    def _validate_step_logic(
        self,
        name: str,
        step_type: str,
        tree: ast.Module,
        next_steps: List[str],
    ):
        has_self_next_call = len(next_steps) > 0
        if name == "end":
            if has_self_next_call:
                raise ValueError(
                    "The 'end' step must not call self.next(). "
                    "Just remove it — Metaflow treats 'end' as the terminal step."
                )
            return

        if step_type == "normal" and not has_self_next_call:
            raise ValueError(
                f"Step '{name}' has no self.next() call. "
                "Every step except 'end' must declare the next step in the DAG."
            )

        if step_type == "join":
            self._validate_join_signature(name, tree)

    def _extract_next_calls(self, tree: ast.Module) -> List[str]:
        collector = _SelfNextCallCollector()
        for node in tree.body:
            collector.visit(node)
        return collector.next_steps

    def _validate_join_signature(self, name: str, tree: ast.Module):
        function_node = None
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                function_node = node
                break

        if function_node is None:
            return

        all_args = (
            list(function_node.args.posonlyargs)
            + list(function_node.args.args)
            + list(function_node.args.kwonlyargs)
        )
        if not any(arg.arg == "inputs" for arg in all_args):
            raise ValueError(
                f"Join step '{name}' function signature must include an 'inputs' argument."
            )

    def _validate_metaflow_decorator(self, decorator: str, kind: str):
        validated, target_name, decorator_fingerprint = self._parse_decorator(
            decorator
        )

        allowed_names = self._metaflow_decorator_names(kind)
        if target_name not in allowed_names:
            kind_label = "flow" if kind == "flow" else "step"
            raise ValueError(
                f"Unknown Metaflow {kind_label} decorator '@{target_name}'. "
                f"Available {kind_label} decorators: {sorted(allowed_names)}"
            )
        return validated, decorator_fingerprint

    def _decorator_fingerprint(self, decorator: str) -> str:
        _, _, decorator_fingerprint = self._parse_decorator(decorator)
        return decorator_fingerprint

    def _parse_decorator(self, decorator: str):
        normalized = decorator.strip()
        if not normalized:
            raise ValueError(
                "Decorator must be a non-empty string in the form "
                "'@name(...)' or '@name'."
            )
        if not normalized.startswith("@"):
            raise ValueError(
                "Decorator must start with '@'. "
                "Use explicit Python decorator syntax like '@project(name=\"myproject\")'."
            )

        try:
            tree = ast.parse(f"{normalized}\ndef _mf_dummy():\n    pass\n")
        except SyntaxError as error:
            raise ValueError(
                f"Invalid decorator syntax '{normalized}'. "
                "Use Python decorator syntax like '@project(name=\"myproject\")'."
            ) from error

        function_node = tree.body[0] if tree.body else None
        if not isinstance(function_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            raise ValueError(
                f"Invalid decorator syntax '{normalized}'. "
                "Use Python decorator syntax like '@project(name=\"myproject\")'."
            )

        if not function_node.decorator_list:
            raise ValueError(
                f"Invalid decorator syntax '{normalized}'. "
                "Use Python decorator syntax like '@project(name=\"myproject\")'."
            )

        decorator_node = function_node.decorator_list[0]
        if isinstance(decorator_node, ast.Name):
            target_name = decorator_node.id
        elif isinstance(decorator_node, ast.Call) and isinstance(
            decorator_node.func, ast.Name
        ):
            target_name = decorator_node.func.id
        else:
            raise ValueError(
                f"Decorator '{normalized}' must target a simple name, "
                "for example '@retry' or '@retry(times=3)'."
            )

        if not target_name.isidentifier():
            raise ValueError(
                f"Decorator name '{target_name}' is not a valid Python identifier."
            )

        decorator_fingerprint = ast.dump(
            decorator_node,
            annotate_fields=False,
            include_attributes=False,
        )
        return normalized, target_name, decorator_fingerprint
    
    def _metaflow_decorator_names(self, kind: str) -> List[str]:
        if kind == "flow":
            from metaflow.plugins import FLOW_DECORATORS

            return [cls.name for cls in FLOW_DECORATORS]
        if kind == "step":
            from metaflow.plugins import STEP_DECORATORS

            return [cls.name for cls in STEP_DECORATORS]
        raise ValueError(f"Unknown decorator kind '{kind}'.")

    def _validate_params_source(self, source: str):
        try:
            tree = ast.parse(source)
        except SyntaxError as error:
            line = error.lineno if error.lineno is not None else "?"
            raise ValueError(
                f"%%params has invalid Python source (line {line}): {error.msg}"
            ) from error

        if not tree.body:
            return

        for stmt in tree.body:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
                target = stmt.targets[0]
                param_name = target.id if isinstance(target, ast.Name) else None
            elif (
                isinstance(stmt, ast.AnnAssign)
                and isinstance(stmt.target, ast.Name)
                and stmt.value is not None
            ):
                param_name = stmt.target.id
            else:
                param_name = None

            if param_name is None:
                raise ValueError(
                    "%%params must contain only parameter assignments, "
                    "for example: learning_rate = Parameter('learning_rate', default=0.01)."
                )
            if not (param_name.isidentifier() and not keyword.iskeyword(param_name)):
                raise ValueError(
                    f"Parameter variable '{param_name}' is not a valid Python identifier."
                )


# Module-level singleton — one registry per kernel session
_registry = StepRegistry()
