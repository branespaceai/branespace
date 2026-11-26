"""Invocation-scoped adapter for the existing canonical domain-record owner.

The generic tool coordinator supplies admitted caller/lifetime authority. This
module owns record grammar and routing; it provides no SQL or feature grammar.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from contextlib import nullcontext
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from threading import get_ident
from types import FunctionType as _FunctionType
from typing import Any
from uuid import UUID, uuid5

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_published_runtime_sources,
)
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.external_authority import (
    DomainRecordExternalAuthorityRequest,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    selected_domain_record_authority_mode_id,
)
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordValidationError,
    domain_record_declaration_manifest_value,
    validate_domain_record_document,
    validate_domain_record_revision,
    validate_domain_record_uuid,
)
from branespace.kernel.domain.substrate.json_values import (
    FrozenJsonArray,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.substrate.secrets import SecretVault

from .authority import (
    CoreLocalRecordStorage,
    DomainRecordAuthorityConflict,
    DomainRecordAuthorityUnavailable,
    ResolvedDomainRecordAuthority,
    _local_coordinate_digest,
    local_domain_record_authority_coordinate_digest,
    resolve_domain_record_authority,
)
from .catalog import (
    ActivatedDomainRecordType,
    DomainRecordCatalogUnavailable,
    _list_activated_domain_record_types_from_sources,
    list_activated_domain_record_types,
)
from .commands import (
    DomainRecordCommandOutcomeUnknown,
    DomainRecordCommandRejected,
    DomainRecordCommandUnavailable,
    create_domain_record,
    replace_domain_record,
    tombstone_domain_record,
)
from .dtos import DomainRecordCommandAuthority
from .external_authority import inspect_external_domain_record_route, invoke_external_domain_record
from .queries import (
    query_domain_records,
    read_domain_record,
)

DOMAIN_RECORD_SERVICE_ID = "domain.records.service.v1"

_OPERATIONS = frozenset({"describe", "query", "read", "create", "replace", "tombstone"})
_MUTATIONS = frozenset({"create", "replace", "tombstone"})
_CONFIRMED = frozenset({"created", "updated", "tombstoned", "duplicate_completed"})
_MAX_REQUEST_BYTES = 70 * 1024
_MAX_RESPONSE_BYTES = 4 * 1024 * 1024


class DomainRecordServiceUnavailable(RuntimeError):
    """A fixed owner error; text contains no source, arguments, or private diagnostics."""


class DomainRecordServiceOutcomeUnknown(DomainRecordServiceUnavailable):
    """A host-observed uncertain write, independently retained by the coordinator."""


def validate_domain_record_service_scope(scope: Mapping[str, Any]) -> Mapping[str, Any]:
    if not isinstance(scope, Mapping) or set(scope) != {"record_access"}:
        raise ValueError("domain_record_service_scope_invalid")
    entries = scope["record_access"]
    if not isinstance(entries, (list, tuple, FrozenJsonArray)) or not 1 <= len(entries) <= 32:
        raise ValueError("domain_record_service_scope_invalid")
    normalized = []
    for entry in entries:
        if not isinstance(entry, Mapping) or set(entry) != {"record_type_id", "operations"}:
            raise ValueError("domain_record_service_scope_invalid")
        record_type_id, operations = entry["record_type_id"], entry["operations"]
        if (
            type(record_type_id) is not str
            or not record_type_id
            or len(record_type_id) > 255
            or not isinstance(operations, (list, tuple, FrozenJsonArray))
            or not 1 <= len(operations) <= 6
            or not all(
                type(operation) is str and operation in _OPERATIONS for operation in operations
            )
            or len(set(operations)) != len(operations)
        ):
            raise ValueError("domain_record_service_scope_invalid")
        normalized.append({"record_type_id": record_type_id, "operations": sorted(operations)})
    if len({entry["record_type_id"] for entry in normalized}) != len(normalized):
        raise ValueError("domain_record_service_scope_invalid")
    return freeze_json_like(
        {"record_access": sorted(normalized, key=lambda item: item["record_type_id"])}
    )


@dataclass(frozen=True, slots=True, repr=False)
class _Source:
    records: tuple[ActivatedDomainRecordType, ...]
    selected: ResolvedDomainRecordAuthority
    scope_digest: str
    data_egress_class: str
    dependencies: tuple[tuple[str, str], ...]


def prepare_domain_record_service(
    *,
    home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime | None,
    provider_plugin_id: str,
    scope: Mapping[str, Any],
    storage_provider: ConversationStorageProvider,
    vault: SecretVault | None = None,
    storage_session=None,
) -> PreparedDomainRecordService:
    return PreparedDomainRecordService(
        home=home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        provider_plugin_id=provider_plugin_id,
        scope=scope,
        storage_provider=storage_provider,
        vault=vault if vault is not None else default_secret_vault_registry(),
        storage_session=storage_session,
    )


class PreparedDomainRecordService:
    def __init__(
        self,
        *,
        home,
        plugin_source_roots,
        mounted_runtime,
        provider_plugin_id,
        scope,
        vault,
        storage_provider: ConversationStorageProvider,
        storage_session=None,
    ):
        self._home = Path(home)
        self._roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime, self._plugin, self._vault = mounted_runtime, provider_plugin_id, vault
        if storage_provider is None:
            raise TypeError("domain-record tool services require a storage provider")
        history = None
        if mounted_runtime is not None:
            publication = mounted_runtime.loading_result_for_host(
                app_home=self._home, source_roots=self._roots
            )._publication_metadata
            if publication is not None:
                if publication.home != resolve_home(self._home):
                    raise DomainRecordServiceUnavailable("domain_record_service_source_unavailable")
                history = publication.history
        self._storage = CoreLocalRecordStorage(
            self._home,
            provider=storage_provider,
            expected_history=history,
            storage_session=storage_session,
        )
        self._scope = validate_domain_record_service_scope(scope)
        self._source_inputs = None
        self._source = self._capture(storage_session=storage_session)
        allowed = {
            entry["record_type_id"]: entry["operations"] for entry in self._scope["record_access"]
        }
        self._records = {
            record.declaration.record_type_id: record
            for record in self._source.records
            if record.declaration.record_type_id in allowed
        }
        if set(self._records) != set(allowed):
            raise DomainRecordServiceUnavailable("domain_record_service_scope_unavailable")
        self._allowed = allowed
        self.authority_descriptor = self._descriptor(self._source)
        self.fingerprint = _digest(self.authority_descriptor)
        self.data_egress_class = self._source.data_egress_class
        self.effect_floor = self.authority_descriptor["effect_floor"]
        self.risk_floor = self.authority_descriptor["risk_floor"]
        self.dependencies = self._source.dependencies

    def accepts_binding_fingerprint(self, fingerprint: str, *, storage_session=None) -> bool:
        """Prove exact equivalence of a legacy local binding without rewriting it."""
        if fingerprint == self.fingerprint:
            return True
        source = self._source
        anchor = source.records[0]
        if not source.selected.is_core_local or anchor.authority is None:
            return False
        with (
            self._storage.snapshot() if storage_session is None else nullcontext(storage_session)
        ) as session:
            self._storage.require_current(session)
            for snapshot in session.settings.history(plugin_id=self._plugin):
                if (
                    snapshot.plugin_version != anchor.plugin_version
                    or snapshot.manifest_digest != anchor.manifest_digest
                    or selected_domain_record_authority_mode_id(anchor.authority, snapshot.settings)
                    != source.selected.mode.id
                ):
                    continue
                legacy_scope = _local_coordinate_digest(
                    source.records,
                    selected=source.selected,
                    settings_revision=snapshot.revision,
                )
                if (
                    _digest(self._descriptor(replace(source, scope_digest=legacy_scope)))
                    == fingerprint
                ):
                    return True
        return False

    def _capture(self, *, storage_session=None, transaction_scope=None) -> _Source:
        borrowed = nullcontext(None)
        if self._runtime is not None:
            runtime = self._runtime.loading_result_for_host(
                app_home=self._home, source_roots=self._roots
            )
            borrowed = _borrow_published_runtime_sources(
                home=self._home,
                plugin_source_roots=self._roots,
                mounted_runtime=self._runtime,
                runtime=runtime,
                storage_session=storage_session,
                transaction_scope=transaction_scope,
            )
        with borrowed as inputs:
            if storage_session is not None:
                self._storage.require_current(storage_session, transaction_scope)
                return self._capture_snapshot(inputs, storage_session)
            return self._capture_with_sources(inputs)

    def _capture_with_sources(self, inputs) -> _Source:
        with self._storage.snapshot() as session:
            return self._capture_snapshot(inputs, session)

    def _capture_snapshot(self, inputs, session) -> _Source:
        previous = getattr(self, "_source", None)
        if inputs is not None and inputs is self._source_inputs and previous is not None:
            records = previous.records
        else:
            catalog = (
                list_activated_domain_record_types(
                    app_home=self._home, plugin_source_roots=self._roots, storage_session=session
                )
                if inputs is None
                else _list_activated_domain_record_types_from_sources(
                    app_home=self._home, activation_candidates=inputs[1], storage_session=session
                )
            )
            records = tuple(
                record for record in catalog if record.declaring_plugin_id == self._plugin
            )
        if not records:
            raise DomainRecordServiceUnavailable("domain_record_service_source_unavailable")
        selected = resolve_domain_record_authority(
            app_home=self._home, activated=records[0], storage_session=session
        )
        if previous is not None and previous.selected.is_core_local and not selected.is_core_local:
            # A retained local service cannot switch to an external inspection
            # while borrowing its caller's fresh read or writer.
            raise DomainRecordServiceUnavailable("domain_record_service_source_changed")
        dependencies = {("plugin", self._plugin)}
        if selected.is_core_local:
            if (
                previous is not None
                and records is previous.records
                and selected == previous.selected
            ):
                # Only immutable release facts are reused. Settings above are
                # live; the namespace/mount guard surrounds this whole read.
                return previous
            digest = local_domain_record_authority_coordinate_digest(records, selected=selected)
            egress = "none"
        elif selected.is_external and self._runtime is not None:
            inspected = inspect_external_domain_record_route(
                app_home=self._home,
                plugin_source_roots=self._roots,
                mounted_runtime=self._runtime,
                declaring_plugin_id=self._plugin,
                authority_mode_id=selected.mode.id,
                settings_revision=selected.settings_revision,
                vault=self._vault,
                storage_session=session,
                _record_storage=self._storage,
            )
            if not inspected.ready or inspected.scope is None or inspected._preseal is None:
                raise DomainRecordServiceUnavailable("domain_record_service_source_unavailable")
            digest, egress = inspected.scope.digest, "user_owned_remote"
            connection = inspected._preseal.connection
            dependencies.update(
                {
                    ("connection", connection.connection_id),
                    ("connection_type", connection.connection_type_id),
                }
            )
        else:
            raise DomainRecordServiceUnavailable("domain_record_service_source_unavailable")
        if previous is None:
            self._source_inputs = inputs
        return _Source(records, selected, digest, egress, tuple(sorted(dependencies)))

    def _descriptor(self, source: _Source) -> Mapping[str, Any]:
        records = {record.declaration.record_type_id: record for record in source.records}
        can_mutate = any(
            _MUTATIONS.intersection(entry["operations"]) for entry in self._scope["record_access"]
        )
        return freeze_json_like(
            {
                "schema_id": "domain.records.service.binding.v1",
                "schema_version": 1,
                "service_id": DOMAIN_RECORD_SERVICE_ID,
                "provider_plugin_id": self._plugin,
                "authority_kind": source.selected.mode.kind.value,
                "authority_scope_digest": source.scope_digest,
                "data_egress_class": source.data_egress_class,
                "effect_floor": "non_idempotent_write" if can_mutate else "read_only",
                "risk_floor": "high" if can_mutate or source.selected.is_external else "low",
                "record_access": [
                    {
                        **dict(entry),
                        "declaration_digest": records[entry["record_type_id"]].declaration_digest,
                    }
                    for entry in self._scope["record_access"]
                ],
            }
        )

    def require_current(self, *, storage_session=None, transaction_scope=None) -> None:
        try:
            current = self._capture(
                storage_session=storage_session,
                transaction_scope=transaction_scope,
            )
            if (
                current is not self._source
                and self._descriptor(current) != self.authority_descriptor
            ):
                raise ValueError
        except Exception:
            raise DomainRecordServiceUnavailable("domain_record_service_source_changed") from None

    def open(
        self,
        *,
        invocation_id: str,
        caller_plugin_id: str,
        actor_id: str,
        command_origin: str,
        require_current: Callable[[], None],
        on_effect: Callable[[str], None],
    ):
        validate_domain_record_uuid("invocation_id", invocation_id)
        if not callable(require_current) or not callable(on_effect):
            raise DomainRecordServiceUnavailable("domain_record_service_binding_invalid")
        self.require_current()
        return _DomainRecordInvocation(
            self,
            invocation_id,
            DomainRecordCommandAuthority(command_origin, actor_id, caller_plugin_id),
            require_current,
            on_effect,
        )

    def __repr__(self):
        return "<prepared domain record service>"


class _DomainRecordInvocation:
    def __init__(self, prepared, invocation_id, authority, require_current, on_effect):
        self._prepared, self._invocation_id, self._authority = prepared, invocation_id, authority
        self._require_current, self._on_effect = require_current, on_effect
        self._open, self._busy, self._thread, self._mutations = True, False, get_ident(), 0
        self._effects: list[Mapping[str, Any]] = []

    @property
    def effects(self) -> tuple[Mapping[str, Any], ...]:
        """Host-only child correlations; never returned through the provider facade."""
        return tuple(self._effects)

    def invoke(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        if not self._open or self._busy or get_ident() != self._thread:
            raise DomainRecordServiceUnavailable("domain_record_service_context_closed")
        self._busy = True
        try:
            request = _request(payload)
            self._require_current()
            self._prepared.require_current()
            operation = request["operation"]
            if operation == "describe":
                result = self._describe()
            else:
                record_type_id = request["record_type_id"]
                if operation not in self._prepared._allowed.get(record_type_id, ()):
                    raise DomainRecordServiceUnavailable("domain_record_service_access_denied")
                record = self._prepared._records[record_type_id]
                result = (
                    self._mutate(record, request)
                    if operation in _MUTATIONS
                    else self._read(record, request)
                )
            self._require_current()
            self._prepared.require_current()
            if not self._open or len(canonical_json_bytes(result)) > _MAX_RESPONSE_BYTES:
                raise DomainRecordServiceUnavailable("domain_record_service_response_unavailable")
            return freeze_json_like(result)
        except DomainRecordServiceUnavailable:
            raise
        except Exception:
            raise DomainRecordServiceUnavailable("domain_record_service_unavailable") from None
        finally:
            self._busy = False

    def _describe(self):
        fields = {
            "record_type_id",
            "record_schema_id",
            "record_schema",
            "record_references",
            "display",
            "semantic_fields",
        }
        return {
            "record_types": [
                {
                    "record_references": [],
                    **{
                        key: value
                        for key, value in domain_record_declaration_manifest_value(
                            record.declaration
                        ).items()
                        if key in fields
                    },
                }
                for record_type, record in self._prepared._records.items()
                if "describe" in self._prepared._allowed[record_type]
            ]
        }

    def _common(self, record):
        source = self._prepared._source
        return {
            "app_home": self._prepared._home,
            "plugin_source_roots": self._prepared._roots,
            "storage": self._prepared._storage,
            "declaring_plugin_id": self._prepared._plugin,
            "record_type_id": record.declaration.record_type_id,
            "declaration_digest": record.declaration_digest,
            "expected_authority": {
                "mode_id": source.selected.mode.id,
                "settings_revision": source.selected.settings_revision,
                "scope_digest": source.scope_digest,
            },
        }

    def _read(self, record, request):
        operation = request["operation"]
        if self._prepared._source.selected.is_external:
            result = self._external(record, request)
            response = result.response.payload
            if operation == "query":
                return {
                    "record_type_id": record.declaration.record_type_id,
                    "corpus_revision": response["corpus_revision"],
                    "records": [_summary(item) for item in result.projections],
                    "next_cursor": response.get("cursor"),
                }
            return {
                "record": None
                if not response["found"]
                else _read_value(
                    result.projections[0],
                    response["corpus_revision"],
                    record.declaration.record_type_id,
                )
            }
        if operation == "query":
            page = query_domain_records(
                **self._common(record), limit=request["limit"], cursor=request.get("cursor")
            )
            return {
                "record_type_id": page.record_type_id,
                "corpus_revision": page.corpus_revision,
                "records": [_summary(item) for item in page.records],
                "next_cursor": page.next_cursor,
            }
        result = read_domain_record(**self._common(record), record_id=request["record_id"])
        return {
            "record": None
            if result is None
            else {
                **_summary(result.record),
                "record_type_id": record.declaration.record_type_id,
                "version_brane_id": result.version_brane_id,
                "document": result.document,
                "corpus_revision": result.corpus_revision,
            }
        }

    def _mutate(self, record, request):
        operation = request["operation"]
        if "document" in request:
            validate_domain_record_document(record.declaration, request["document"])
        self._mutations += 1
        action_id = (
            self._invocation_id
            if self._mutations == 1
            else str(
                uuid5(
                    UUID(self._invocation_id),
                    f"{DOMAIN_RECORD_SERVICE_ID}:{self._mutations}",
                )
            )
        )
        try:
            if self._prepared._source.selected.is_external:
                result = self._external(record, request, action_id=action_id)
                response = result.response.payload
                projected = result.projections[0] if result.projections else None
                value = {
                    "result_state": response["result_state"],
                    "record_id": projected.record_id if projected else request.get("record_id"),
                    "revision": projected.revision if projected else None,
                    "lifecycle_state": projected.lifecycle_state if projected else None,
                    "corpus_revision": response["corpus_revision"],
                    "replayed": response["replayed"],
                }
            else:
                command = {
                    "create": create_domain_record,
                    "replace": replace_domain_record,
                    "tombstone": tombstone_domain_record,
                }[operation]
                result = command(
                    **self._common(record),
                    authority_scope=self._operation_scope(),
                    idempotency_key=action_id,
                    action_id=action_id,
                    command_authority=self._authority,
                    **{
                        key: request[key]
                        for key in ("record_id", "expected_revision", "document")
                        if key in request
                    },
                )
                value = {
                    key: item
                    for key, item in asdict(result).items()
                    if key
                    not in {
                        "declaring_plugin_id",
                        "record_type_id",
                        "declaration_digest",
                        "action_id",
                    }
                }
        except DomainRecordCommandOutcomeUnknown, DomainRecordServiceOutcomeUnknown:
            self._effect(action_id, "unknown")
            raise DomainRecordServiceOutcomeUnknown(
                "domain_record_service_outcome_unknown"
            ) from None
        except (
            DomainRecordAuthorityConflict,
            DomainRecordAuthorityUnavailable,
            DomainRecordCatalogUnavailable,
            DomainRecordCommandRejected,
            DomainRecordCommandUnavailable,
            DomainRecordValidationError,
            DomainRecordServiceUnavailable,
        ):
            raise DomainRecordServiceUnavailable("domain_record_service_mutation_refused") from None
        except BaseException:
            self._effect(action_id, "unknown")
            raise DomainRecordServiceOutcomeUnknown(
                "domain_record_service_outcome_unknown"
            ) from None
        if value["result_state"] in _CONFIRMED:
            self._effect(action_id, "confirmed")
        elif value["result_state"] == "duplicate_in_progress":
            self._effect(action_id, "unknown")
            raise DomainRecordServiceOutcomeUnknown("domain_record_service_outcome_unknown")
        return value

    def _operation_scope(self):
        return f"agent.tool.service:{self._authority.caller_plugin_id}:{self._invocation_id}"

    def _effect(self, action_id, state):
        self._effects.append(freeze_json_like({"action_id": action_id, "certainty": state}))
        self._on_effect(state)

    def _external(self, record, request, *, action_id=None):
        operation = request["operation"]
        payload = {
            "schema_version": 1,
            "operation": operation,
            "record_type_id": record.declaration.record_type_id,
            "declaration_digest": record.declaration_digest,
        }
        payload.update(
            {
                key: request[key]
                for key in ("record_id", "expected_revision", "limit", "cursor")
                if key in request
            }
        )
        if "document" in request:
            payload["document_json"] = canonical_json_bytes(request["document"]).decode("utf-8")
        if action_id is not None:
            payload["action_id"] = action_id
            payload["request_digest"] = _digest(
                {
                    "protocol": "domain.records.external_authority.request_digest.v1",
                    "authority_scope": self._operation_scope(),
                    "request": payload,
                }
            )
        prepared = self._prepared
        result = invoke_external_domain_record(
            app_home=prepared._home,
            plugin_source_roots=prepared._roots,
            mounted_runtime=prepared._runtime,
            declaring_plugin_id=prepared._plugin,
            authority_mode_id=prepared._source.selected.mode.id,
            request=DomainRecordExternalAuthorityRequest.from_payload(payload),
            vault=prepared._vault,
            expected_authority_scope_digest=prepared._source.scope_digest,
        )
        if result.invocation_state == "outcome_unknown":
            raise DomainRecordServiceOutcomeUnknown("domain_record_service_outcome_unknown")
        if result.invocation_state != "succeeded" or result.response is None:
            raise DomainRecordServiceUnavailable("domain_record_service_source_unavailable")
        return result

    def close(self):
        self._open = False

    def __repr__(self):
        return "<invocation domain record service>"

    def __reduce__(self):
        raise TypeError("domain_record_service_context_is_nonserializable")


def _request(payload):
    try:
        if (
            not isinstance(payload, Mapping)
            or len(canonical_json_bytes(payload)) > _MAX_REQUEST_BYTES
        ):
            raise ValueError
        request = to_json_compatible(freeze_json_like(payload))
        operation = request.get("operation")
        fields = {
            "describe": {"operation"},
            "query": {"operation", "record_type_id", "limit"},
            "read": {"operation", "record_type_id", "record_id"},
            "create": {"operation", "record_type_id", "document"},
            "replace": {
                "operation",
                "record_type_id",
                "record_id",
                "expected_revision",
                "document",
            },
            "tombstone": {"operation", "record_type_id", "record_id", "expected_revision"},
        }
        required = fields[operation]
        optional = {"cursor"} if operation == "query" else set()
        if not required <= set(request) <= required | optional:
            raise ValueError
        if operation != "describe" and type(request["record_type_id"]) is not str:
            raise ValueError
        if operation == "query" and (
            type(request["limit"]) is not int or not 1 <= request["limit"] <= 50
        ):
            raise ValueError
        if "cursor" in request and (
            type(request["cursor"]) is not str or not 1 <= len(request["cursor"]) <= 1024
        ):
            raise ValueError
        if "record_id" in request:
            validate_domain_record_uuid("record_id", request["record_id"])
        if "expected_revision" in request:
            validate_domain_record_revision(
                request["expected_revision"], field_name="expected_revision"
            )
        if "document" in request and not isinstance(request["document"], Mapping):
            raise ValueError
        return request
    except Exception:
        raise DomainRecordServiceUnavailable("domain_record_service_request_invalid") from None


def _summary(record):
    return {
        key: getattr(record, key)
        for key in ("record_id", "revision", "lifecycle_state", "label", "summary")
    }


def _read_value(record, corpus_revision, record_type_id):
    return {
        **_summary(record),
        "record_type_id": record_type_id,
        "version_brane_id": record.version_brane_id,
        "document": record.document,
        "corpus_revision": corpus_revision,
    }


def _digest(value):
    return "sha256:" + hashlib.sha256(canonical_json_bytes(value)).hexdigest()


# Only these Core-owned readers may join a Profile's admitted phase. A replaced
# method or source reader keeps its original independently owned call path.
_PREPARATION_DISPATCH = tuple(
    (
        kind,
        tuple(
            (name, value)
            for name, value in vars(kind).items()
            if isinstance(value, (_FunctionType, staticmethod, classmethod, property))
        ),
    )
    for kind in (PreparedDomainRecordService, CoreLocalRecordStorage)
)
_PREPARATION_READERS = tuple(
    (name, globals()[name])
    for name in (
        "prepare_domain_record_service",
        "resolve_domain_record_authority",
        "_list_activated_domain_record_types_from_sources",
        "list_activated_domain_record_types",
        "_borrow_published_runtime_sources",
        "local_domain_record_authority_coordinate_digest",
        "_local_coordinate_digest",
        "validate_domain_record_service_scope",
    )
)
