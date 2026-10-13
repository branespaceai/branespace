from __future__ import annotations

import ast
from pathlib import Path

from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

PACKAGE_ROOT = PROJECT_ROOT / "branespace"
MEMORY_OPERATION_APP_ROOT = PACKAGE_ROOT / "app" / "services" / "memory"
MEMORY_OPERATION_CONTRACTS_ROOT = MEMORY_OPERATION_APP_ROOT / "operation_contracts"
MEMORY_OPERATION_AUTHORITY_ROOT = MEMORY_OPERATION_APP_ROOT / "operation_authority"
MEMORY_OPERATION_COORDINATION_ROOT = MEMORY_OPERATION_APP_ROOT / "operation_coordination"
MEMORY_OPERATION_DATABASES_ROOT = MEMORY_OPERATION_APP_ROOT / "operation_databases"
MEMORY_OPERATION_INVOCATIONS_ROOT = MEMORY_OPERATION_APP_ROOT / "operation_invocations"
MEMORY_OPERATION_APP_ROOTS = (
    MEMORY_OPERATION_CONTRACTS_ROOT,
    MEMORY_OPERATION_AUTHORITY_ROOT,
    MEMORY_OPERATION_COORDINATION_ROOT,
    MEMORY_OPERATION_DATABASES_ROOT,
    MEMORY_OPERATION_INVOCATIONS_ROOT,
)
MEMORY_OPERATION_PACKAGE_INIT_PATHS = (
    MEMORY_OPERATION_APP_ROOT / "__init__.py",
    MEMORY_OPERATION_CONTRACTS_ROOT / "__init__.py",
    MEMORY_OPERATION_AUTHORITY_ROOT / "__init__.py",
    MEMORY_OPERATION_COORDINATION_ROOT / "__init__.py",
    MEMORY_OPERATION_COORDINATION_ROOT / "active_generation" / "__init__.py",
    MEMORY_OPERATION_COORDINATION_ROOT / "plans" / "__init__.py",
    MEMORY_OPERATION_DATABASES_ROOT / "__init__.py",
    MEMORY_OPERATION_INVOCATIONS_ROOT / "__init__.py",
)
MEMORY_OPERATION_BINDINGS_PATH = MEMORY_OPERATION_CONTRACTS_ROOT / "bindings.py"
MEMORY_OPERATION_DTOS_PATH = MEMORY_OPERATION_CONTRACTS_ROOT / "dtos.py"
MEMORY_OPERATION_PLAN_PATHS = tuple(
    MEMORY_OPERATION_COORDINATION_ROOT / "plans" / module_name
    for module_name in (
        "currentness.py",
        "models.py",
        "preparation.py",
        "runtime_evidence.py",
    )
)
MEMORY_OPERATION_PLANS_PATH = MEMORY_OPERATION_COORDINATION_ROOT / "plans" / "preparation.py"
MEMORY_OPERATION_AUTHORITY_COMMANDS_PATH = MEMORY_OPERATION_AUTHORITY_ROOT / "authority_commands.py"
MEMORY_OPERATION_AUTHORITY_CHECKS_PATH = MEMORY_OPERATION_AUTHORITY_ROOT / "authority_checks.py"
MEMORY_OPERATION_DATABASE_FACETS_PATH = MEMORY_OPERATION_DATABASES_ROOT / "database_facets.py"
MEMORY_OPERATION_EXECUTION_PROFILES_PATH = MEMORY_OPERATION_CONTRACTS_ROOT / "execution_profiles.py"
MEMORY_OPERATION_INVOCATION_EVENTS_PATH = MEMORY_OPERATION_AUTHORITY_ROOT / "invocation_events.py"
MEMORY_OPERATION_OBSERVATIONS_PATH = MEMORY_OPERATION_CONTRACTS_ROOT / "observations.py"
MEMORY_OPERATION_ACTIVE_GENERATION_PATHS = tuple(
    sorted((MEMORY_OPERATION_COORDINATION_ROOT / "active_generation").glob("*.py"))
)
MEMORY_OPERATION_PARTICIPANT_MATERIALIZATION_PATH = (
    MEMORY_OPERATION_COORDINATION_ROOT / "active_generation" / "participant_materialization.py"
)
MEMORY_OPERATION_FANOUT_PATHS = (
    MEMORY_OPERATION_INVOCATIONS_ROOT / "fanout_types.py",
    MEMORY_OPERATION_INVOCATIONS_ROOT / "fanout_execution.py",
    MEMORY_OPERATION_INVOCATIONS_ROOT / "fanout_validation.py",
)
MEMORY_OPERATION_FANOUT_PATH = MEMORY_OPERATION_INVOCATIONS_ROOT / "fanout_execution.py"
MEMORY_OBSERVE_INVOCATION_PATHS = (
    MEMORY_OPERATION_INVOCATIONS_ROOT / "observe_context.py",
    MEMORY_OPERATION_INVOCATIONS_ROOT / "observe_context_values.py",
    MEMORY_OPERATION_INVOCATIONS_ROOT / "observe_execution.py",
    MEMORY_OPERATION_INVOCATIONS_ROOT / "observe_outcomes.py",
)
MEMORY_OBSERVE_CONTEXT_PATH = MEMORY_OPERATION_INVOCATIONS_ROOT / "observe_context_values.py"
MEMORY_OBSERVE_EXECUTION_PATH = MEMORY_OPERATION_INVOCATIONS_ROOT / "observe_execution.py"
MEMORY_RECALL_INVOCATION_PATHS = (
    MEMORY_OPERATION_INVOCATIONS_ROOT / "recall_context.py",
    MEMORY_OPERATION_INVOCATIONS_ROOT / "recall_execution.py",
    MEMORY_OPERATION_INVOCATIONS_ROOT / "recall_outcomes.py",
)
MEMORY_RECALL_CONTEXT_PATH = MEMORY_OPERATION_INVOCATIONS_ROOT / "recall_context.py"
MEMORY_RECALL_EXECUTION_PATH = MEMORY_OPERATION_INVOCATIONS_ROOT / "recall_execution.py"

_MEMORY_AUTHORITY_MODULE = "branespace.kernel.domain.memory.memory_operation_authority"
_MEMORY_BINDING_CLASS_NAMES = frozenset(
    {
        "MemoryObserveBinding",
        "MemoryRecallBinding",
    }
)
_RAW_MEMORY_BINDING_INPUT_NAMES = frozenset(
    {
        "authority_scope_digest",
        "authority_scope_schema_id",
        "binding_digest",
        "binding_schema_id",
        "caller_activated_manifest_digest",
        "dependency_digest",
        "downstream_flow_digest",
        "limits_digest",
        "memory_scope_digest",
        "provider_activated_manifest_digest",
        "provider_plugin_id",
        "provider_runtime_artifact_revision",
        "raw_scope",
        "recipient_digest",
        "scope_json",
        "policy_digest",
    }
)
_OUTPUT_ONLY_MEMORY_APP_CLASS_NAMES = frozenset(
    {
        "MemoryOperationAuthorityCommandResult",
        "_MemoryObserveFanoutLaneResult",
        "_MemoryObserveFanoutResult",
        "_MemoryRecallAttributedItem",
        "_MemoryRecallFanoutLaneResult",
        "_MemoryRecallFanoutResult",
    }
)
_OPEN_BAG_FIELD_NAMES = frozenset(
    {
        "attributes",
        "context",
        "data",
        "extensions",
        "extra",
        "extras",
        "metadata",
        "options",
        "payload",
    }
)
_SEMANTIC_VALUE_TOKENS = frozenset(
    {
        "body",
        "content",
        "goal",
        "input",
        "message",
        "payload",
        "prompt",
        "text",
    }
)
_CONTENT_IDENTITY_TOKENS = frozenset(
    {
        "checksum",
        "digest",
        "fingerprint",
        "hash",
    }
)


def _python_source_files(root: Path) -> tuple[Path, ...]:
    return tuple(
        sorted(
            path
            for path in root.rglob("*.py")
            if path.is_file() and "__pycache__" not in path.parts
        )
    )


def _display_path(path: Path) -> str:
    try:
        return path.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return str(path)


def _dotted_name(node: ast.AST) -> str | None:
    parts: list[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    parts.append(current.id)
    return ".".join(reversed(parts))


def _memory_binding_from_parts_references(
    source: str,
) -> tuple[tuple[str, int], ...]:
    """Return exact Memory binding raw-constructor references in one source file."""

    tree = ast.parse(source)
    class_aliases: dict[str, str] = {}
    module_aliases: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.module == _MEMORY_AUTHORITY_MODULE:
                for alias in node.names:
                    if alias.name in _MEMORY_BINDING_CLASS_NAMES:
                        class_aliases[alias.asname or alias.name] = alias.name
                continue
            if node.module == "branespace.kernel.domain":
                for alias in node.names:
                    if alias.name == "memory_operation_authority":
                        module_aliases.add(alias.asname or alias.name)
                continue
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name != _MEMORY_AUTHORITY_MODULE:
                    continue
                module_aliases.add(alias.asname or alias.name.partition(".")[0])

    def resolved_class(node: ast.AST) -> str | None:
        if isinstance(node, ast.Name):
            return class_aliases.get(node.id)
        if not isinstance(node, ast.Attribute) or node.attr not in _MEMORY_BINDING_CLASS_NAMES:
            return None
        dotted = _dotted_name(node)
        if dotted is None:
            return None
        prefix, _, class_name = dotted.rpartition(".")
        if prefix == _MEMORY_AUTHORITY_MODULE or prefix in module_aliases:
            return class_name
        return None

    assignments = tuple(
        node for node in ast.walk(tree) if isinstance(node, ast.Assign | ast.AnnAssign)
    )
    changed = True
    while changed:
        changed = False
        for assignment in assignments:
            value = assignment.value
            if value is None:
                continue
            class_name = resolved_class(value)
            if class_name is None:
                continue
            targets = (
                assignment.targets if isinstance(assignment, ast.Assign) else (assignment.target,)
            )
            for target in targets:
                if not isinstance(target, ast.Name) or target.id in class_aliases:
                    continue
                class_aliases[target.id] = class_name
                changed = True

    references: set[tuple[str, int]] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "from_parts":
            class_name = resolved_class(node.value)
            if class_name is not None:
                references.add((class_name, node.lineno))
            continue
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        if node.func.id != "getattr" or len(node.args) < 2:
            continue
        member = node.args[1]
        if not (isinstance(member, ast.Constant) and member.value == "from_parts"):
            continue
        class_name = resolved_class(node.args[0])
        if class_name is not None:
            references.add((class_name, node.lineno))

    return tuple(sorted(references, key=lambda item: (item[1], item[0])))


def _function_parameter_names(function: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[str, ...]:
    arguments = function.args
    names = [argument.arg for argument in arguments.posonlyargs]
    names.extend(argument.arg for argument in arguments.args)
    if arguments.vararg is not None:
        names.append(arguments.vararg.arg)
    names.extend(argument.arg for argument in arguments.kwonlyargs)
    if arguments.kwarg is not None:
        names.append(arguments.kwarg.arg)
    return tuple(names)


def _input_like_class(class_name: str) -> bool:
    return class_name.endswith(("Body", "Command", "Input", "Params", "Query", "Request"))


def _memory_input_boundary(relative: Path, tree: ast.Module) -> bool:
    """Find Memory-owned inputs; generic digest names alone do not identify an owner."""

    def memory_name(name: str) -> bool:
        return "memory" in name.replace(".", "_").split("_") or name.lstrip("_").startswith(
            "Memory"
        )

    if any(memory_name(part) for part in relative.parts):
        return True
    for node in ast.walk(tree):
        if isinstance(node, ast.Import | ast.ImportFrom):
            names = [alias.name for alias in node.names]
            if isinstance(node, ast.ImportFrom) and node.module is not None:
                names.append(node.module)
            if any(memory_name(name) for name in names):
                return True
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and memory_name(
            node.name
        ):
            return True
        if isinstance(node, ast.arg) and memory_name(node.arg):
            return True
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value.startswith(("memory.", "--memory-"))
        ):
            return True
    return False


def _raw_public_input_references(path: Path) -> tuple[str, ...]:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    relative = path.relative_to(PACKAGE_ROOT)
    if not _memory_input_boundary(relative, tree):
        return ()
    is_memory_app_file = relative.parts[:3] == ("app", "services", "memory")
    offenders: set[tuple[int, str]] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            for parameter_name in _function_parameter_names(node):
                if parameter_name in _RAW_MEMORY_BINDING_INPUT_NAMES:
                    offenders.add((node.lineno, f"parameter {parameter_name}"))
            continue
        if isinstance(node, ast.ClassDef):
            if is_memory_app_file and node.name in _OUTPUT_ONLY_MEMORY_APP_CLASS_NAMES:
                continue
            if not is_memory_app_file and not _input_like_class(node.name):
                continue
            for statement in node.body:
                if not isinstance(statement, ast.AnnAssign):
                    continue
                if not isinstance(statement.target, ast.Name):
                    continue
                if statement.target.id in _RAW_MEMORY_BINDING_INPUT_NAMES:
                    offenders.add((statement.lineno, f"input field {statement.target.id}"))
            continue
        if not (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value.startswith("--")
        ):
            continue
        option_name = node.value[2:].replace("-", "_")
        if option_name in _RAW_MEMORY_BINDING_INPUT_NAMES:
            offenders.add((node.lineno, f"CLI option {node.value}"))

    return tuple(
        f"{_display_path(path)} accepts raw Memory {reference} on line {lineno}"
        for lineno, reference in sorted(offenders)
    )


def _semantic_content_identity_name(name: str) -> bool:
    tokens = frozenset(part for part in name.casefold().split("_") if part)
    return bool(tokens & _SEMANTIC_VALUE_TOKENS) and bool(tokens & _CONTENT_IDENTITY_TOKENS)


def _dataclass_options(class_node: ast.ClassDef) -> dict[str, object] | None:
    for decorator in class_node.decorator_list:
        if isinstance(decorator, ast.Name) and decorator.id == "dataclass":
            return {}
        if not isinstance(decorator, ast.Call):
            continue
        if not isinstance(decorator.func, ast.Name) or decorator.func.id != "dataclass":
            continue
        options: dict[str, object] = {}
        for keyword in decorator.keywords:
            if keyword.arg is None or not isinstance(keyword.value, ast.Constant):
                options[keyword.arg or "**"] = ast.unparse(keyword.value)
            else:
                options[keyword.arg] = keyword.value.value
        return options
    return None


def _open_annotation(annotation: str) -> bool:
    return annotation in {"Any", "object"} or any(
        marker in annotation
        for marker in (
            "Mapping[",
            "MutableMapping[",
            "dict[",
        )
    )


def _plan_input_shape_references(path: Path) -> tuple[str, ...]:
    """Reject semantic hashes and open bags from stable public plan inputs."""

    tree = ast.parse(path.read_text(encoding="utf-8"))
    offenders: set[tuple[int, str]] = set()

    def inspect_input(name: str, annotation: ast.expr | None, lineno: int) -> None:
        if name in {"self", "cls"} or name.startswith("_"):
            return
        rendered_annotation = None if annotation is None else ast.unparse(annotation)
        if name in _OPEN_BAG_FIELD_NAMES:
            offenders.add((lineno, f"open input {name}"))
        if _semantic_content_identity_name(name):
            offenders.add((lineno, f"semantic content identity {name}"))
        if rendered_annotation is not None and _open_annotation(rendered_annotation):
            offenders.add((lineno, f"open annotation {name}: {rendered_annotation}"))

    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            if _dataclass_options(node) is None:
                continue
            for statement in node.body:
                if not isinstance(statement, ast.AnnAssign):
                    continue
                if not isinstance(statement.target, ast.Name):
                    continue
                inspect_input(
                    statement.target.id,
                    statement.annotation,
                    statement.lineno,
                )
            continue
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if not (
            node.name == "__init__"
            or node.name.startswith("derive_")
            or node.name.startswith("for_")
        ):
            continue
        for argument in (
            *node.args.posonlyargs,
            *node.args.args,
            *node.args.kwonlyargs,
        ):
            inspect_input(argument.arg, argument.annotation, argument.lineno)
        if node.args.vararg is not None:
            inspect_input(
                node.args.vararg.arg,
                node.args.vararg.annotation,
                node.args.vararg.lineno,
            )
        if node.args.kwarg is not None:
            inspect_input(
                node.args.kwarg.arg,
                node.args.kwarg.annotation,
                node.args.kwarg.lineno,
            )

    return tuple(
        f"{_display_path(path)} exposes {reference} on line {lineno}"
        for lineno, reference in sorted(offenders)
    )
