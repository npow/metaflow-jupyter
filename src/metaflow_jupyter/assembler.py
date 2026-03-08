"""Assemble a FlowSpec .py file from registered steps."""
import ast
from functools import lru_cache
import re
import textwrap
from .registry import StepRegistry


def _extract_decorator_name(decorator: str) -> str:
    """Extract bare name from a decorator string, e.g. '@retry(times=3)' -> 'retry'."""
    name = decorator.lstrip("@")
    return re.split(r"[\(\s]", name)[0]


@lru_cache(maxsize=1)
def _metaflow_decorator_names() -> set:
    """Return decorator names from installed Metaflow plugin registries."""
    from metaflow.plugins import FLOW_DECORATORS, STEP_DECORATORS

    return {cls.name for cls in FLOW_DECORATORS} | {cls.name for cls in STEP_DECORATORS}


def assemble_flow(registry: StepRegistry, flow_name: str) -> str:
    if not flow_name.isidentifier():
        raise ValueError(f"'{flow_name}' is not a valid Python class name.")
    if len(registry) == 0:
        raise ValueError(
            "No steps registered. Use %%step to define at least one step."
        )

    indent = "    "
    methods = []

    # Collect all Metaflow decorator names used (steps + flow-level)
    used_mf_decorators = set()
    mf_decorator_names = _metaflow_decorator_names()
    all_decorators = (
        [d for e in registry.steps for d in e.decorators]
        + registry.flow_decorators
    )
    for dec in all_decorators:
        dec_name = _extract_decorator_name(dec)
        if dec_name in mf_decorator_names:
            used_mf_decorators.add(dec_name)

    for entry in registry.steps:
        body = textwrap.dedent(entry.source).strip()
        if not body:
            body = "pass"
        indented_body = textwrap.indent(body, indent * 2)

        # Build decorator lines — @step always last (closest to def)
        decorator_lines = [f"{indent}{d}" for d in entry.decorators]
        decorator_lines.append(f"{indent}@step")

        # Join steps receive (self, inputs) instead of (self)
        signature = f"{indent}def {entry.name}(self, inputs):\n" if entry.is_join \
            else f"{indent}def {entry.name}(self):\n"

        methods.append(
            "\n".join(decorator_lines) + "\n"
            + signature
            + f"{indented_body}\n"
        )

    methods_block = "\n".join(methods)

    # Class-level Parameter definitions injected before the first step
    params_block = ""
    if registry.params:
        params_block = (
            textwrap.indent(textwrap.dedent(registry.params).strip(), indent)
            + "\n\n"
        )

    # User imports injected after the metaflow import line
    user_imports = f"\n{registry.imports}" if registry.imports else ""

    # Build metaflow import — always include FlowSpec + step,
    # then auto-add Parameter and any used decorators
    mf_names = ["FlowSpec", "step"]
    if registry.params:
        mf_names.append("Parameter")
    mf_names.extend(sorted(used_mf_decorators))
    mf_import = f"from metaflow import {', '.join(mf_names)}"

    # Flow-level decorators sit immediately above the class line
    flow_dec_block = ""
    if registry.flow_decorators:
        flow_dec_block = "\n".join(registry.flow_decorators) + "\n"

    generated_source = (
        f"{mf_import}"
        f"{user_imports}\n\n\n"
        f"{flow_dec_block}"
        f"class {flow_name}(FlowSpec):\n\n"
        f"{params_block}"
        f"{methods_block}\n"
        f"if __name__ == '__main__':\n"
        f"{indent}{flow_name}()\n"
    )

    try:
        ast.parse(generated_source)
    except SyntaxError as error:
        line = error.lineno if error.lineno is not None else "?"
        raise ValueError(
            f"Generated flow source is invalid Python (line {line}): {error.msg}"
        ) from error

    return generated_source
