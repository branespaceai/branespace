"""Private snapshot-backed runtime import machinery for verified plugin artifacts."""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.util
import inspect
import sys
import threading
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import dataclass, field
from pathlib import Path
from types import CodeType, ModuleType
from typing import Any

from branespace.app.runtime.plugin_runtime_artifacts import (
    PluginRuntimeArtifactSnapshot,
)

__all__: tuple[str, ...] = ()

_PLUGIN_RUNTIME_IMPORT_LOCK = threading.RLock()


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

    def contains_callable(self, value: Any) -> bool:
        code = runtime_callable_code(value)
        return code is not None and any(code is candidate for candidate in self.code_objects)


class RuntimeArtifactModuleLoader(importlib.abc.Loader):
    def __init__(
        self,
        *,
        record: RuntimeArtifactModuleRecord,
        root_path: Path,
        code_recorder: Callable[[CodeType], None],
    ) -> None:
        self._record = record
        self._origin = str(root_path / record.relative_path)
        self._code_recorder = code_recorder

    def create_module(self, spec: Any) -> None:
        del spec
        return None

    def exec_module(self, module: ModuleType) -> None:
        code = compile(
            self._record.content,
            self._origin,
            "exec",
            dont_inherit=True,
        )
        self._code_recorder(code)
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
        self._module_names: list[str] = []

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

    def provenance(self) -> RuntimeArtifactImportProvenance:
        return RuntimeArtifactImportProvenance(
            code_objects=tuple(self._code_objects),
            module_names=tuple(self._module_names),
        )

    def _record_compiled_code(self, code: CodeType) -> None:
        for candidate in nested_code_objects(code):
            if not any(candidate is existing for existing in self._code_objects):
                self._code_objects.append(candidate)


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
    module_prefixes = {
        ".".join(module_parts[:index])
        for owned_module_name in module_names
        for module_parts in (owned_module_name.split("."),)
        for index in range(1, len(module_parts) + 1)
    }
    module_prefix_dots = tuple(f"{prefix}." for prefix in module_prefixes)
    previous_modules = {
        name: module
        for name, module in sys.modules.items()
        if name in module_prefixes or name.startswith(module_prefix_dots)
    }
    for name in previous_modules:
        sys.modules.pop(name, None)
    try:
        yield
    finally:
        for name in tuple(sys.modules):
            module = sys.modules[name]
            if (
                name in module_prefixes
                or name.startswith(module_prefix_dots)
                or module_originates_from(module, plugin_dir)
            ):
                sys.modules.pop(name, None)
        sys.modules.update(previous_modules)


def module_originates_from(module: ModuleType, plugin_dir: Path) -> bool:
    module_file = getattr(module, "__file__", None)
    if module_file is None:
        return False
    try:
        Path(module_file).resolve().relative_to(plugin_dir)
    except ValueError:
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
def runtime_import_scope(
    module_name: str,
    *,
    manifest_path: str,
    runtime_artifact_snapshot: PluginRuntimeArtifactSnapshot | None,
) -> Iterator[RuntimeArtifactModuleFinder | None]:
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
        _PLUGIN_RUNTIME_IMPORT_LOCK,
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

    with runtime_import_scope(
        module_name,
        manifest_path=manifest_path,
        runtime_artifact_snapshot=runtime_artifact_snapshot,
    ) as artifact_finder:
        try:
            module: ModuleType = importlib.import_module(module_name)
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
        return Path(module_file).resolve(strict=True) == expected_path.resolve(strict=True)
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
