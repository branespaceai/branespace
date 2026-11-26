"""Bounded reuse of pure declared catalogs; no discovery or authority is retained."""

from __future__ import annotations

import gc
import json
import sys
from collections import OrderedDict
from threading import RLock
from types import MappingProxyType

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractPackage,
    CapabilityContractReference,
    CapabilityContractSchema,
    CapabilityContractSemanticProfile,
    RequiredCapabilityContractRequirement,
)
from branespace.kernel.domain.extensions.plugins import (
    PluginCapabilities,
    PluginManifest,
    ProvidedCapability,
)
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray, detached_value
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    MAX_CAPABILITY_CONTRACT_CATALOG_RECORDS,
    DeclaredCapabilityContractCatalog,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginRecord

_MAX_ENTRIES = 16
_MAX_ENTRY_BYTES = 4 * 1024 * 1024
_MAX_TOTAL_BYTES = 16 * 1024 * 1024
_MAX_NODES = 100_000
_MAX_DEPTH = 64
_FIELDS = {
    SourcePluginRecord: ("source_root", "manifest_path", "manifest"),
    PluginManifest: ("id", "capabilities"),
    PluginCapabilities: ("contracts", "provides", "contract_requirements"),
    ProvidedCapability: ("name", "contract_references"),
    RequiredCapabilityContractRequirement: ("name", "accepts"),
    CapabilityContractPackage: (
        "contract_id",
        "capability_name",
        "semantic_profile",
        "request_schema",
        "response_schema",
    ),
    CapabilityContractSemanticProfile: ("profile_id", "media_type", "document"),
    CapabilityContractSchema: ("schema_id", "schema_language", "schema"),
    CapabilityContractReference: ("steward_plugin_id", "contract_id", "contract_digest"),
}
_memo: OrderedDict[bytes, tuple[DeclaredCapabilityContractCatalog, int]] = OrderedDict()
_memo_bytes = 0
_lock = RLock()


class _Uncacheable(Exception):
    pass


def _capture(value, budget, depth=0, *, bindings=None):
    """Detach exact inert types and retain their types/order in the content witness."""
    budget[0] += 1
    budget[1] += 32  # Conservative container/type-tag/JSON punctuation allowance.
    if depth > _MAX_DEPTH or budget[0] > _MAX_NODES or budget[1] > _MAX_ENTRY_BYTES:
        raise _Uncacheable
    kind = type(value)
    if value is None or kind is bool:
        return value, value
    if kind is str:
        # Six bytes per scalar bounds either strict UTF-8 or a JSON escape, and
        # is checked before allocating any encoded form of an oversized string.
        budget[1] += 2 + 6 * len(value)
        if budget[1] > _MAX_ENTRY_BYTES:
            raise _Uncacheable
        value.encode("utf-8", errors="strict")
        return value, value
    if kind is int:
        bits = value.bit_length()
        budget[1] += bits // 3 + 3
        if bits > 4096 or budget[1] > _MAX_ENTRY_BYTES:
            raise _Uncacheable
        return value, value
    if kind in _FIELDS:
        captured = object.__new__(kind)
        witness = []
        for name in _FIELDS[kind]:
            original = getattr(value, name)
            if bindings is not None:
                bindings.append(("field", value, kind, name, original))
            child, child_key = _capture(original, budget, depth + 1, bindings=bindings)
            object.__setattr__(captured, name, child)
            witness.append(child_key)
        return captured, [kind.__name__, witness]
    if kind in (tuple, list, FrozenJsonArray):
        values = value._values if kind is FrozenJsonArray else value
        if kind is FrozenJsonArray and type(values) is not tuple:
            raise _Uncacheable
        children, observed = [], []
        for child in values:
            children.append(_capture(child, budget, depth + 1, bindings=bindings))
            if bindings is not None and kind is list:
                observed.append(child)
        if bindings is not None and kind is not tuple:
            bindings.append(
                (
                    "array" if kind is FrozenJsonArray else "list",
                    value,
                    kind,
                    None,
                    values if kind is FrozenJsonArray else tuple(observed),
                )
            )
        values = [child[0] for child in children]
        captured = (
            FrozenJsonArray(iter(values))
            if kind is FrozenJsonArray
            else (tuple(values) if kind is tuple else values)
        )
        return captured, [
            kind.__name__,
            [child[1] for child in children],
        ]
    if kind in (dict, MappingProxyType):
        # A mappingproxy can wrap arbitrary user code. Only a real dict backing
        # is eligible; unsupported mappings use the unchanged kernel path.
        if kind is MappingProxyType:
            backing = gc.get_referents(value)
            if len(backing) != 1 or type(backing[0]) is not dict:
                raise _Uncacheable
        result, witness = {}, []
        items = []
        for name, child in value.items():
            if type(name) is not str:
                raise _Uncacheable
            _, name_key = _capture(name, budget, depth + 1, bindings=bindings)
            copied, child_key = _capture(child, budget, depth + 1, bindings=bindings)
            result[name] = copied
            witness.append([name_key, child_key])
            if bindings is not None:
                items.append((name, child))
        if bindings is not None:
            bindings.append(("mapping", value, kind, None, tuple(items)))
        return (MappingProxyType(result) if kind is MappingProxyType else result), [
            kind.__name__,
            witness,
        ]
    raise _Uncacheable


def _snapshot(records, maximum_records, *, bindings=None):
    captured, witness = _capture(records, [0, 0], bindings=bindings)
    key = json.dumps(
        [maximum_records, witness], ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode("utf-8", errors="strict")
    if len(key) > _MAX_ENTRY_BYTES:
        raise _Uncacheable
    return captured, key


_CAPTURE_INPUT_PROTOCOL = (_capture, _snapshot, json.dumps)


def _bindings_unchanged(bindings):
    """A call-local exact mutation check, never an authorization or cached input."""
    try:
        for role, value, kind, name, original in bindings:
            if type(value) is not kind:
                return False
            if role == "field":
                if getattr(value, name) is not original:
                    return False
            elif role == "array":
                if value._values is not original:
                    return False
            elif role == "list":
                if len(value) != len(original) or any(
                    left is not right for left, right in zip(value, original, strict=True)
                ):
                    return False
            elif len(value) != len(original) or any(
                key is not old_key or item is not old_item
                for (key, item), (old_key, old_item) in zip(value.items(), original, strict=True)
            ):
                return False
        return True
    except AttributeError, RuntimeError, TypeError, ValueError:
        return False


def _detach(catalog):
    # These records came from the complete kernel factory and remain private.
    # Detach their validated graph without rerunning package schema freezing.
    # No cached DTO or mapping backing crosses the caller boundary.
    packages, references, diagnostics = detached_value(
        (
            catalog.packages(),
            catalog.references(),
            catalog.diagnostics(),
        )
    )
    return DeclaredCapabilityContractCatalog(
        packages=packages,
        references=references,
        diagnostics=diagnostics,
    )


def _retained_size(value):
    """Conservative graph size; count shared objects repeatedly, not less often."""
    size = sys.getsizeof(value)
    if isinstance(value, (str, bytes)) or value is None:
        return size
    if type(value) in (tuple, list):
        return size + sum(_retained_size(item) for item in value)
    if type(value) in (dict, MappingProxyType):
        if type(value) is MappingProxyType:
            size += sys.getsizeof(gc.get_referents(value)[0])
        return size + sum(_retained_size(k) + _retained_size(v) for k, v in value.items())
    if hasattr(value, "__dict__"):
        return size + _retained_size(value.__dict__)
    return size


def _clear():
    global _memo_bytes
    with _lock:
        _memo.clear()
        _memo_bytes = 0


def declared_contract_catalog(records, *, maximum_records=MAX_CAPABILITY_CONTRACT_CATALOG_RECORDS):
    """Compile current declaration values, reusing only exact detached content."""
    global _memo_bytes
    original = DeclaredCapabilityContractCatalog.from_source_records
    # Preserve the factory's validation-before-iteration order and subclass path.
    if type(maximum_records) is not int or not (
        0 <= maximum_records <= MAX_CAPABILITY_CONTRACT_CATALOG_RECORDS
    ):
        return original(records, maximum_records=maximum_records)
    records = tuple(records)
    bindings = []
    limits = (_MAX_NODES, _MAX_DEPTH, _MAX_ENTRY_BYTES)
    fields = tuple(_FIELDS.items())
    try:
        captured, key = _snapshot(records, maximum_records, bindings=bindings)
    except Exception:
        return original(records, maximum_records=maximum_records)
    with _lock:
        entry = _memo.get(key)
        if entry is not None:
            _memo.move_to_end(key)
    if entry is not None:
        return _detach(entry[0])
    # Compile the captured input, so an ABA edit cannot put a different result
    # under the original key. The public kernel factory remains authoritative.
    catalog = original(captured, maximum_records=maximum_records)
    try:
        stable = (
            all(
                left is right
                for left, right in zip(
                    _CAPTURE_INPUT_PROTOCOL, (_capture, _snapshot, json.dumps), strict=True
                )
            )
            and limits == (_MAX_NODES, _MAX_DEPTH, _MAX_ENTRY_BYTES)
            and len(fields) == len(_FIELDS)
            and all(_FIELDS.get(kind) is names for kind, names in fields)
            and _bindings_unchanged(bindings)
        )
        # The first bounded visitor already captured every mutable input edge.
        # A changed edge/protocol uses the original complete second snapshot.
        current_key = key if stable else _snapshot(records, maximum_records)[1]
        size = _retained_size(key) + _retained_size(catalog)
        if current_key != key or size > min(_MAX_ENTRY_BYTES, _MAX_TOTAL_BYTES):
            return _detach(catalog)
    except Exception:
        return _detach(catalog)
    with _lock:
        previous = _memo.pop(key, None)
        if previous is not None:
            _memo_bytes -= previous[1]
        if _MAX_ENTRIES > 0:
            while _memo and (len(_memo) >= _MAX_ENTRIES or _memo_bytes + size > _MAX_TOTAL_BYTES):
                _memo_bytes -= _memo.popitem(last=False)[1][1]
            _memo[key] = catalog, size
            _memo_bytes += size
    return _detach(catalog)
