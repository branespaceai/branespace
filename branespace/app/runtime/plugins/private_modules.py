"""Callback-owned imports for a verified in-process plugin byte snapshot.

Ordinary Python imports resolve plugin-local names through this private table.
No callback replaces another plugin's entries in the process import registry.
This is namespace isolation for trusted code, not an execution sandbox.
"""

from __future__ import annotations

import builtins
import importlib
import importlib.resources
import importlib.util
import sys
from contextlib import contextmanager
from functools import wraps
from pathlib import PurePosixPath
from threading import RLock
from types import ModuleType
from uuid import uuid4

from .code_cache import compile_snapshot_module
from .snapshot_resources import SnapshotResourcePath, SnapshotResourceReader

_MISSING_ANCHOR = object()


class PrivateRuntimeModule(ModuleType):
    """Private identity whose lifecycle belongs only to its snapshot owner."""


class PrivateRuntimeModules:
    def __init__(self, *, snapshot, records, record_code, record_module):
        self.snapshot = snapshot
        self._records = records
        self._record_code = record_code
        self._record_module = record_module
        self._prefix = f"_branespace_plugin_{uuid4().hex}"
        self._roots = frozenset(name.partition(".")[0] for name in records)
        self._modules = {}
        self._lock = RLock()
        self._active_scopes = 0
        self.builtins = dict(vars(builtins), __import__=self._import)
        self._resource_root = SnapshotResourcePath.from_contents(snapshot.contents)
        self._resources = ModuleType("importlib.resources")
        self._resources.__dict__.update(vars(importlib.resources))
        self._resources.files = self._resource_files
        for name in (
            "open_binary",
            "open_text",
            "read_binary",
            "read_text",
            "path",
            "is_resource",
            "contents",
        ):
            setattr(
                self._resources, name, self._resource_function(getattr(importlib.resources, name))
            )
        self._importlib = ModuleType("importlib")
        self._importlib.__dict__.update(vars(importlib))
        self._importlib.import_module = self.import_module
        self._importlib.resources = self._resources

    def get_resource_reader(self, fullname):
        record = self._records.get(self._logical_name(fullname))
        if record is None:
            return None
        parent = PurePosixPath(record.relative_path).parent
        return SnapshotResourceReader(self._resource_root.joinpath(parent))

    def _resource_anchor(self, anchor):
        return self.import_module(anchor) if isinstance(anchor, str) else anchor

    def _resource_files(self, anchor=_MISSING_ANCHOR, package=_MISSING_ANCHOR):
        if package is not _MISSING_ANCHOR:
            if anchor is not _MISSING_ANCHOR:
                return importlib.resources.files(anchor, package=package)
            return importlib.resources.files(package=self._resource_anchor(package))
        if anchor is _MISSING_ANCHOR or anchor is None:
            anchor = sys._getframe(1).f_globals["__name__"]
        return importlib.resources.files(self._resource_anchor(anchor))

    def _resource_function(self, function):
        @wraps(function)
        def bound(anchor, *args, **kwargs):
            return function(self._resource_anchor(anchor), *args, **kwargs)

        return bound

    @contextmanager
    def scope(self):
        with self._lock:
            self._active_scopes += 1
            for module in self._modules.values():
                sys.modules[module.__name__] = module
        try:
            yield
        finally:
            with self._lock:
                self._active_scopes -= 1
                if not self._active_scopes:
                    for module in self._modules.values():
                        if sys.modules.get(module.__name__) is module:
                            del sys.modules[module.__name__]

    def _logical_name(self, name):
        prefix = self._prefix + "."
        return name.removeprefix(prefix) if type(name) is str else name

    def import_module(self, name, package=None):
        name, package = self._logical_name(name), self._logical_name(package)
        if name.startswith("."):
            name = importlib.util.resolve_name(name, package)
        if name == "importlib.resources":
            return self._resources
        if name == "importlib":
            return self._importlib
        if name.partition(".")[0] not in self._roots:
            return importlib.import_module(name)
        with self._lock:
            existing = self._modules.get(name)
            if existing is not None:
                return existing
            record = self._records.get(name)
            if record is None:
                raise ModuleNotFoundError(f"No module named {name!r}")
            self._record_module(name)
            parent, _, child = name.rpartition(".")
            parent_module = self.import_module(parent) if parent else None
            # Importing a package can recursively initialize the requested child.
            if name in self._modules:
                return self._modules[name]
            unique_name = f"{self._prefix}.{name}"
            module = PrivateRuntimeModule(unique_name)
            module.__file__ = str(self.snapshot.root_path / record.relative_path)
            module.__package__ = name if record.is_package else parent
            module.__builtins__ = self.builtins
            module.__loader__ = self
            module.__spec__ = importlib.util.spec_from_loader(
                unique_name, loader=self, is_package=record.is_package
            )
            if record.is_package:
                module.__path__ = []
            self._modules[name] = module
            # Reflection and decorators need their defining module while loading
            # or executing a callback. Publish only our opaque name; no ordinary
            # plugin or host name is removed or replaced.
            sys.modules[unique_name] = module
            try:
                code = compile_snapshot_module(record.content, module.__file__)
                self._record_code(code, record.relative_path)
                exec(code, module.__dict__)
            except BaseException:
                self._modules.pop(name, None)
                if sys.modules.get(unique_name) is module:
                    del sys.modules[unique_name]
                raise
            finally:
                if not self._active_scopes and sys.modules.get(unique_name) is module:
                    del sys.modules[unique_name]
            if parent_module is not None:
                setattr(parent_module, child, module)
            return module

    def _import(self, name, globals=None, locals=None, fromlist=(), level=0):
        if level:
            package = self._logical_name((globals or {}).get("__package__"))
            name = importlib.util.resolve_name("." * level + name, package)
        if name.partition(".")[0] not in self._roots:
            result = builtins.__import__(name, globals, locals, fromlist, 0)
            if name == "importlib.resources" and fromlist:
                return self._resources
            if name == "importlib" or (name.startswith("importlib.") and not fromlist):
                # Dotted imports still return their root, including its bound
                # import_module and resource resolver. Host modules stay ordinary.
                self._importlib.__dict__.update(
                    {key: value for key, value in vars(importlib).items() if key != "import_module"}
                )
                self._importlib.resources = self._resources
                return self._importlib
            return result
        module = self.import_module(name)
        if fromlist:
            if hasattr(module, "__path__"):
                for item in fromlist:
                    if item == "*":
                        self._import(name, globals, locals, getattr(module, "__all__", ()))
                        continue
                    if not hasattr(module, item) and f"{name}.{item}" in self._records:
                        self.import_module(f"{name}.{item}")
            return module
        return self.import_module(name.partition(".")[0])


def private_snapshot_owner(value, snapshot):
    function = getattr(value, "__func__", value)
    namespace = getattr(function, "__globals__", {})
    builtin_namespace = namespace.get("__builtins__", {})
    if type(builtin_namespace) is not dict:
        return None
    importer = builtin_namespace.get("__import__")
    owner = getattr(importer, "__self__", None)
    return owner if type(owner) is PrivateRuntimeModules and owner.snapshot is snapshot else None
