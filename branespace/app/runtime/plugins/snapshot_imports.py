"""Private snapshot-backed runtime import machinery for verified plugin artifacts."""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.util
import inspect
import sys
import threading
from collections.abc import Callable, Container, Iterable, Iterator
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import dataclass, field
from pathlib import Path
from types import CodeType, ModuleType
from typing import Any

from branespace.app.runtime.plugins.artifacts import (
    PluginRuntimeArtifactSnapshot,
)
from branespace.app.runtime.plugins.code_cache import compile_snapshot_module
from branespace.app.runtime.plugins.manifest_io import resolve_source_path
from branespace.app.runtime.plugins.private_modules import (
    PrivateRuntimeModule,
    PrivateRuntimeModules,
    private_snapshot_owner,
)

__all__: tuple[str, ...] = ()

_PLUGIN_RUNTIME_IMPORT_LOCK = threading.RLock()
_MISSING_MODULE = object()


class RuntimeEntrypointTargetImportError(RuntimeError):
    """Raised with a fixed diagnostic when one runtime target cannot be imported."""


@dataclass(frozen=True, slots=True)
class RuntimeArtifactModuleRecord:
    module_name: str
    relative_path: str
    content: bytes
    is_package: bool


@dataclass(frozen=True, slots=True)
class RuntimeArtifactImportProvenance:
    code_objects: tuple[CodeType, ...] = field(repr=False)
    module_names: tuple[str, ...] = ()
    code_artifact_paths: tuple[tuple[CodeType, str], ...] = field(
        default=(),
        repr=False,
    )

    def contains_callable(self, value: Any) -> bool:
        code = runtime_callable_code(value)
        return code is not None and any(code is candidate for candidate in self.code_objects)

    def artifact_path_for_callable(self, value: Any) -> str | None:
        code = runtime_callable_code(value)
        if code is None:
            return None
        for candidate, artifact_path in self.code_artifact_paths:
            if code is candidate:
                return artifact_path
        return None


class RuntimeArtifactModuleLoader(importlib.abc.Loader):
    def __init__(
        self,
        *,
        record: RuntimeArtifactModuleRecord,
        root_path: Path,
        code_recorder: Callable[[CodeType, str], None],
    ) -> None:
        self._record = record
        self._origin = str(root_path / record.relative_path)
        self._code_recorder = code_recorder

    def create_module(self, spec: Any) -> None:
        del spec
        return None

    def exec_module(self, module: ModuleType) -> None:
        code = compile_snapshot_module(self._record.content, self._origin)
        self._code_recorder(code, self._record.relative_path)
        exec(code, module.__dict__)

    def get_filename(self, fullname: str) -> str:
        del fullname
        return self._origin

    def is_package(self, fullname: str) -> bool:
        del fullname
        return self._record.is_package


class RuntimeArtifactModuleFinder(importlib.abc.MetaPathFinder):
    def __init__(self, snapshot: PluginRuntimeArtifactSnapshot) -> None:
        self._root_path = snapshot.root_path
        self._records = runtime_artifact_module_records(snapshot)
        self._code_objects: list[CodeType] = []
        self._code_artifact_paths: list[tuple[CodeType, str]] = []
        self._module_names: list[str] = []
        self._private_modules = PrivateRuntimeModules(
            snapshot=snapshot,
            records=self._records,
            record_code=self._record_compiled_code,
            record_module=self._record_module_name,
        )

    def find_spec(
        self,
        fullname: str,
        path: Any = None,
        target: ModuleType | None = None,
    ) -> Any | None:
        del path, target
        record = self._records.get(fullname)
        if record is None:
            return None
        if fullname not in self._module_names:
            self._module_names.append(fullname)
        loader = RuntimeArtifactModuleLoader(
            record=record,
            root_path=self._root_path,
            code_recorder=self._record_compiled_code,
        )
        spec = importlib.util.spec_from_loader(
            fullname,
            loader,
            origin=loader.get_filename(fullname),
            is_package=record.is_package,
        )
        if spec is not None:
            spec.has_location = True
            if record.is_package:
                spec.submodule_search_locations = []
        return spec

    def _record_module_name(self, name: str) -> None:
        if name not in self._module_names:
            self._module_names.append(name)

    def import_private_module(self, name: str) -> ModuleType:
        return self._private_modules.import_module(name)

    def provenance(self) -> RuntimeArtifactImportProvenance:
        return RuntimeArtifactImportProvenance(
            code_objects=tuple(self._code_objects),
            module_names=tuple(self._module_names),
            code_artifact_paths=tuple(self._code_artifact_paths),
        )

    def _record_compiled_code(self, code: CodeType, artifact_path: str) -> None:
        for candidate in nested_code_objects(code):
            if not any(candidate is existing for existing in self._code_objects):
                self._code_objects.append(candidate)
                self._code_artifact_paths.append((candidate, artifact_path))


def runtime_artifact_module_records(
    snapshot: PluginRuntimeArtifactSnapshot,
) -> dict[str, RuntimeArtifactModuleRecord]:
    records: dict[str, RuntimeArtifactModuleRecord] = {}
    for relative_path, content in snapshot.contents:
        components = relative_path.split("/")
        if not components[-1].endswith(".py"):
            continue
        if components[-1] == "__init__.py":
            module_parts = components[:-1]
            is_package = True
        else:
            module_parts = (*components[:-1], components[-1][:-3])
            is_package = False
        if not module_parts or any(not part.isidentifier() for part in module_parts):
            continue
        module_name = ".".join(module_parts)
        record = RuntimeArtifactModuleRecord(
            module_name=module_name,
            relative_path=relative_path,
            content=content,
            is_package=is_package,
        )
        existing = records.get(module_name)
        if existing is None or (existing.is_package and not record.is_package):
            records[module_name] = record
    return records


def nested_code_objects(code: CodeType) -> tuple[CodeType, ...]:
    nested = [code]
    for constant in code.co_consts:
        if isinstance(constant, CodeType):
            nested.extend(nested_code_objects(constant))
    return tuple(nested)


def runtime_callable_code(value: Any) -> CodeType | None:
    if inspect.isfunction(value):
        return value.__code__
    if inspect.ismethod(value) and inspect.isfunction(value.__func__):
        return value.__func__.__code__
    return None


@contextmanager
def runtime_artifact_snapshot_importer(
    snapshot: PluginRuntimeArtifactSnapshot,
) -> Iterator[RuntimeArtifactModuleFinder]:
    finder = RuntimeArtifactModuleFinder(snapshot)
    sys.meta_path.insert(0, finder)
    try:
        yield finder
    finally:
        with suppress(ValueError):
            sys.meta_path.remove(finder)


@contextmanager
def plugin_import_path(manifest_path: str) -> Iterator[None]:
    original_sys_path = tuple(sys.path)
    plugin_dir = str(Path(manifest_path).parent)
    sys.path.insert(0, plugin_dir)
    importlib.invalidate_caches()
    try:
        yield
    finally:
        sys.path[:] = original_sys_path
        importlib.invalidate_caches()


@contextmanager
def isolated_runtime_modules(
    module_name: str,
    *,
    manifest_path: str,
    owned_module_names: Iterable[str] = (),
) -> Iterator[None]:
    plugin_dir = Path(manifest_path).parent.resolve()
    module_names = {module_name, *owned_module_names}
    # Owning a dotted module already owns every parent namespace and therefore
    # all its descendants. Retain just the roots instead of walking each host
    # module's dotted prefixes on every entry and exit.
    module_roots = frozenset(name.partition(".")[0] for name in module_names)
    module_registry = sys.modules
    # The identity snapshot makes unchanged host modules a cheap comparison.
    # Only modules introduced by this scope need filesystem-origin resolution.
    module_snapshot = tuple(module_registry.items())
    exact_snapshot = {name: module for name, module in module_snapshot if type(name) is str}
    for name, module in module_snapshot:
        if type(module) is PrivateRuntimeModule:
            continue
        if module_name_is_owned(
            name,
            module_roots=module_roots,
        ):
            remove_module_entry_if_unchanged(module_registry, name, module)
    try:
        yield
    finally:
        if getattr(sys, "modules", None) is not module_registry:
            sys.modules = module_registry
        for name, module in tuple(module_registry.items()):
            if type(module) is PrivateRuntimeModule:
                continue
            if module_name_is_owned(
                name,
                module_roots=module_roots,
            ):
                remove_module_entry_if_unchanged(module_registry, name, module)
                continue
            if type(name) is not str:
                previous = module_value_for_key_identity(module_snapshot, name)
                if previous is _MISSING_MODULE or module is not previous:
                    remove_module_entry_if_unchanged(module_registry, name, module)
                continue
            previous = exact_snapshot.get(name, _MISSING_MODULE)
            if previous is not _MISSING_MODULE:
                continue
            if invalid_new_module_entry(module) or module_originates_from(
                module,
                plugin_dir,
            ):
                remove_module_entry_if_unchanged(module_registry, name, module)
        restore_module_snapshot(module_registry, module_snapshot)


def module_name_is_owned(
    name: object,
    *,
    module_roots: frozenset[str],
) -> bool:
    if type(name) is str:
        return exact_module_name_is_owned(name, module_roots)
    if not isinstance(name, str):
        return False
    return exact_module_name_is_owned(str.__str__(name), module_roots)


def exact_module_name_is_owned(
    name: str,
    module_roots: Container[str],
) -> bool:
    root = name.partition(".")[0]
    return bool(root) and root in module_roots


def module_value_for_key_identity(
    entries: tuple[tuple[str, ModuleType], ...],
    name: object,
) -> object:
    for candidate_name, module in entries:
        if candidate_name is name:
            return module
    return _MISSING_MODULE


def remove_module_entry_if_unchanged(
    module_registry: dict[str, ModuleType],
    name: object,
    module: object,
) -> None:
    if type(name) is str:
        if module_registry.get(name, _MISSING_MODULE) is module:
            module_registry.pop(name, None)
        return
    for candidate_name, candidate_module in tuple(module_registry.items()):
        if candidate_name is name and candidate_module is module:
            module_registry.pop(candidate_name, None)
            return


def restore_module_snapshot(
    module_registry: dict[str, ModuleType],
    module_snapshot: tuple[tuple[str, ModuleType], ...],
) -> None:
    for name, module in module_snapshot:
        # Private snapshot scopes can finish concurrently with this legacy
        # scope. Only their own reference-counted owner may publish/remove them.
        if type(module) is PrivateRuntimeModule:
            continue
        if type(name) is str:
            if module_registry.get(name, _MISSING_MODULE) is not module:
                module_registry[name] = module
            continue
        current = module_value_for_key_identity(tuple(module_registry.items()), name)
        if current is module:
            continue
        if current is not _MISSING_MODULE:
            remove_module_entry_if_unchanged(module_registry, name, current)
        module_registry[name] = module


def invalid_new_module_entry(module: object) -> bool:
    if not isinstance(module, ModuleType):
        return True
    module_file = ModuleType.__getattribute__(module, "__dict__").get("__file__")
    return module_file is not None and type(module_file) is not str


def module_originates_from(module: object, plugin_dir: Path) -> bool:
    if not isinstance(module, ModuleType):
        return False
    module_file = ModuleType.__getattribute__(module, "__dict__").get("__file__")
    if type(module_file) is not str:
        return False
    try:
        Path(module_file).resolve().relative_to(plugin_dir)
    except OSError, RuntimeError, ValueError:
        return False
    return True


def plugin_local_module_names(plugin_dir: Path) -> tuple[str, ...]:
    module_names: set[str] = set()
    for path in plugin_dir.rglob("*.py"):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        relative_parts = path.relative_to(plugin_dir).parts
        if relative_parts[-1] == "__init__.py":
            module_parts = relative_parts[:-1]
        else:
            module_parts = (*relative_parts[:-1], Path(relative_parts[-1]).stem)
        if module_parts and all(part.isidentifier() for part in module_parts):
            module_names.add(".".join(module_parts))
    return tuple(sorted(module_names))


@contextmanager
def plugin_runtime_callback_gate() -> Iterator[None]:
    """Reserve the process-local plugin lane before taking host writer locks.

    Retained callbacks may call back into Core to commit provenance. A host
    operation that can call plugin code must therefore enter this gate before
    opening its write transaction, including before its currentness locks.
    Reentrancy preserves nested callbacks on the same thread. This gate grants
    no authority and changes neither transaction nor effect outcomes.
    """
    with _PLUGIN_RUNTIME_IMPORT_LOCK:
        yield


@contextmanager
def runtime_import_scope(
    module_name: str,
    *,
    manifest_path: str,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
    retained_callable: Callable[..., Any] | None = None,
) -> Iterator[RuntimeArtifactModuleFinder | None]:
    private_owner = private_snapshot_owner(retained_callable, runtime_artifact_snapshot)
    if runtime_artifact_snapshot is not None and private_owner is not None:
        with private_owner.scope():
            yield None
        return
    plugin_dir = Path(manifest_path).parent
    if runtime_artifact_snapshot is None:
        owned_module_names = plugin_local_module_names(plugin_dir)
        import_context = nullcontext(None)
        path_context = plugin_import_path(manifest_path)
    else:
        owned_module_names = tuple(
            sorted(runtime_artifact_module_records(runtime_artifact_snapshot))
        )
        import_context = runtime_artifact_snapshot_importer(runtime_artifact_snapshot)
        path_context = nullcontext()
    with (
        plugin_runtime_callback_gate(),
        isolated_runtime_modules(
            module_name,
            manifest_path=manifest_path,
            owned_module_names=owned_module_names,
        ),
        import_context as artifact_finder,
        path_context,
    ):
        yield artifact_finder


@contextmanager
def runtime_entrypoint_target(
    entrypoint: str,
    *,
    manifest_path: str,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
) -> Iterator[tuple[Callable[..., Any], RuntimeArtifactModuleFinder | None]]:
    """Load one target inside the same isolated scope used for its invocation."""

    module_name, separator, attribute_name = entrypoint.partition(":")
    if separator != ":" or not module_name or not attribute_name:
        raise RuntimeEntrypointTargetImportError(
            "python entrypoint must use module:attribute format"
        )
    plugin_dir = Path(manifest_path).parent
    if runtime_artifact_snapshot is None:
        plugin_module_path = resolve_plugin_local_module_path(
            module_name,
            plugin_dir=plugin_dir,
        )
        parent_package_error = (
            plugin_local_parent_package_error(
                module_name,
                expected_path=plugin_module_path,
                plugin_dir=plugin_dir,
            )
            if plugin_module_path is not None
            else None
        )
    else:
        plugin_module_path = runtime_artifact_entrypoint_module_path(
            module_name,
            snapshot=runtime_artifact_snapshot,
        )
        parent_package_error = runtime_artifact_parent_package_error(
            module_name,
            snapshot=runtime_artifact_snapshot,
        )
    if plugin_module_path is None:
        raise RuntimeEntrypointTargetImportError(
            "runtime entrypoint module is absent from the activated plugin runtime."
        )
    if parent_package_error is not None:
        raise RuntimeEntrypointTargetImportError(parent_package_error)

    private_finder = (
        RuntimeArtifactModuleFinder(runtime_artifact_snapshot)
        if runtime_artifact_snapshot is not None
        else None
    )
    scope = (
        nullcontext(private_finder)
        if private_finder is not None
        else runtime_import_scope(
            module_name,
            manifest_path=manifest_path,
            runtime_artifact_snapshot=None,
        )
    )
    with (
        scope as artifact_finder,
        private_finder._private_modules.scope() if private_finder is not None else nullcontext(),
    ):
        try:
            module: ModuleType = (
                artifact_finder.import_private_module(module_name)
                if private_finder is not None
                else importlib.import_module(module_name)
            )
        except Exception as exc:
            raise RuntimeEntrypointTargetImportError(
                "python runtime entrypoint import failed."
            ) from exc
        origin_error = imported_module_origin_error(
            module_name,
            module,
            expected_path=plugin_module_path,
            plugin_dir=plugin_dir,
        )
        if origin_error is not None:
            raise RuntimeEntrypointTargetImportError(origin_error)
        try:
            target: Any = module
            for part in attribute_name.split("."):
                target = getattr(target, part)
        except Exception as exc:
            raise RuntimeEntrypointTargetImportError(
                "python runtime entrypoint import failed."
            ) from exc
        if not callable(target):
            raise RuntimeEntrypointTargetImportError("python runtime entrypoint import failed.")
        yield target, artifact_finder


def runtime_artifact_entrypoint_module_path(
    module_name: str,
    *,
    snapshot: PluginRuntimeArtifactSnapshot,
) -> Path | None:
    record = runtime_artifact_module_records(snapshot).get(module_name)
    if record is None:
        return None
    return snapshot.root_path / record.relative_path


def runtime_artifact_parent_package_error(
    module_name: str,
    *,
    snapshot: PluginRuntimeArtifactSnapshot,
) -> str | None:
    records = runtime_artifact_module_records(snapshot)
    module_parts = module_name.split(".")
    for index in range(1, len(module_parts)):
        parent_name = ".".join(module_parts[:index])
        parent = records.get(parent_name)
        if parent is None or not parent.is_package:
            return "runtime entrypoint parent package is absent from the activated artifact set."
    return None


def resolve_plugin_local_module_path(module_name: str, *, plugin_dir: Path) -> Path | None:
    module_parts = module_name.split(".")
    if any(not part.isidentifier() for part in module_parts):
        return None

    plugin_dir = plugin_dir.resolve()
    module_path = plugin_dir.joinpath(*module_parts)
    candidates = (
        module_path.with_suffix(".py"),
        module_path / "__init__.py",
    )
    for candidate in candidates:
        try:
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(plugin_dir)
        except FileNotFoundError, ValueError:
            continue
        return resolved
    return None


def plugin_local_parent_package_error(
    module_name: str,
    *,
    expected_path: Path,
    plugin_dir: Path,
) -> str | None:
    module_parts = module_name.split(".")
    plugin_dir = plugin_dir.resolve()
    current_path = plugin_dir
    for package_part in module_parts[:-1]:
        current_path = current_path / package_part
        package_init = current_path / "__init__.py"
        try:
            resolved_init = package_init.resolve(strict=True)
            resolved_init.relative_to(plugin_dir)
        except OSError, RuntimeError, ValueError:
            return (
                "runtime entrypoint module "
                f"{module_name!r} expected plugin-local file {expected_path} under "
                f"activated plugin directory {plugin_dir}, but parent package "
                f"{current_path} is not a plugin-local package"
            )
        if not resolved_init.is_file():
            return (
                "runtime entrypoint module "
                f"{module_name!r} expected plugin-local file {expected_path} under "
                f"activated plugin directory {plugin_dir}, but parent package "
                f"{current_path} is not a plugin-local package"
            )
    return None


def module_file_matches(module: ModuleType, expected_path: Path) -> bool:
    module_file = getattr(module, "__file__", None)
    if module_file is None:
        return False
    try:
        return resolve_source_path(Path(module_file)) == resolve_source_path(expected_path)
    except OSError, RuntimeError, ValueError:
        return False


def imported_module_origin_error(
    module_name: str,
    module: ModuleType,
    *,
    expected_path: Path,
    plugin_dir: Path,
) -> str | None:
    del module_name, plugin_dir
    if module_file_matches(module, expected_path):
        return None
    return "runtime entrypoint module did not originate from the activated plugin runtime."
