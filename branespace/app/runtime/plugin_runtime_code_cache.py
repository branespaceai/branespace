"""Bounded process-local compilation reuse for the verified snapshot loader."""

from __future__ import annotations

import builtins
import marshal
import re
import sys
import threading
import warnings
from collections import OrderedDict
from types import CodeType
from typing import cast

_BUILTIN_WARNING_CATEGORIES = frozenset(
    value for value in vars(builtins).values() if type(value) is type and issubclass(value, Warning)
)


def _compiler_warning_policy() -> object | None:
    current_filters = getattr(warnings, "filters", None)
    default_action = getattr(warnings, "defaultaction", None)
    if (
        sys.flags.context_aware_warnings
        or type(current_filters) is not list
        or type(default_action) is not str
        or default_action == "always"
    ):
        return None
    filters = tuple(current_filters)
    for rule in filters:
        if (
            type(rule) is not tuple
            or len(rule) != 5
            or type(rule[0]) is not str
            or type(rule[1]) not in (type(None), re.Pattern, str)
            or type(rule[2]) is not type
            or not issubclass(rule[2], Warning)
            or type(rule[3]) not in (type(None), re.Pattern, str)
            or type(rule[4]) is not int
        ):
            return None
        # Library-specific warning categories cannot match builtin compiler
        # diagnostics. Their repeated runtime warnings still run during exec.
        if rule[0] == "always" and rule[2] in _BUILTIN_WARNING_CATEGORIES:
            return None
    return filters, default_action


class _SnapshotCodeCache:
    """Retain compiler output, never live modules, callables or authority.

    Only bytes produced here by this interpreter enter the cache. Nothing is
    persisted or decoded from a plugin. Exact source and origin identify an
    entry; every hit decodes fresh nested code identities for import provenance.
    The snapshot loader still verifies artifacts and executes each module anew.
    Compiler warnings occur on cache misses; changed warning policy invalidates
    the cache, and explicit repeated builtin compiler diagnostics bypass it.
    """

    def __init__(self, *, max_entries: int = 256, max_bytes: int = 16 * 1024 * 1024):
        self._max_entries = max_entries
        self._max_bytes = max_bytes
        self._entries: OrderedDict[tuple[bytes, str], tuple[bytes, int]] = OrderedDict()
        self._retained_bytes = 0
        self._warning_policy: object = None
        self._lock = threading.Lock()

    def compile(self, content: bytes, origin: str) -> CodeType:
        # Context-local warning filters are not exposed by warnings.filters.
        # Preserve repeated builtin compiler diagnostics and nonstandard inputs.
        policy = _compiler_warning_policy()
        if type(content) is not bytes or type(origin) is not str or policy is None:
            return compile(content, origin, "exec", dont_inherit=True)
        key = (content, origin)
        with self._lock:
            if self._warning_policy != policy:
                self._entries.clear()
                self._retained_bytes = 0
                self._warning_policy = policy
            found = self._entries.get(key)
            if found is not None:
                self._entries.move_to_end(key)
        if found is not None:
            # A hit must not bypass a host audit hook's compile veto.
            sys.audit("compile", content, origin)
            return cast(CodeType, marshal.loads(found[0]))

        code = compile(content, origin, "exec", dont_inherit=True)
        source_size = len(content) + len(origin.encode("utf-8", errors="surrogatepass"))
        if self._max_entries <= 0 or source_size >= self._max_bytes:
            return code
        encoded = marshal.dumps(code)
        size = source_size + len(encoded)
        if size > self._max_bytes:
            return code
        with self._lock:
            if self._warning_policy != policy:
                return code
            previous = self._entries.pop(key, None)
            if previous is not None:
                self._retained_bytes -= previous[1]
            while self._entries and (
                len(self._entries) >= self._max_entries
                or self._retained_bytes + size > self._max_bytes
            ):
                _, (_, removed_size) = self._entries.popitem(last=False)
                self._retained_bytes -= removed_size
            self._entries[key] = (encoded, size)
            self._retained_bytes += size
        return code


_SNAPSHOT_CODE_CACHE = _SnapshotCodeCache()


def compile_snapshot_module(content: bytes, origin: str) -> CodeType:
    return _SNAPSHOT_CODE_CACHE.compile(content, origin)
