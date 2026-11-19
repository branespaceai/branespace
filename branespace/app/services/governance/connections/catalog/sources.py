"""Trusted local custom-source management; no gateway selection or network effect."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from heapq import nsmallest
from pathlib import Path

from branespace.app.services.agents.tools.preparation.tools import (
    _current_contributions,
    validate_custom_remote_source_connection,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.governance.authorizations.registration.sources import (
    OAuthSourceUnavailable,
    current_oauth_profile,
    validate_oauth_source_connection,
)
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    resolve_activated_connection_type_in_session,
)
from branespace.app.services.governance.connections.lifecycle.storage import connection_storage
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
    validate_idempotency_key,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
)
from branespace.kernel.domain.substrate.connections import validate_connection_id
from branespace.kernel.domain.tools.agent.declarations.facets import REMOTE_PACKAGE_COORDINATES
from branespace.kernel.domain.tools.agent.values.json_values import bounded_text
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.domain.tools.remote.sources import (
    CUSTOM_REMOTE_SOURCE_SCHEMA_ID,
    CustomRemoteSource,
    CustomRemoteSourceContent,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.ports.tools.remote_sources import RemoteSourceCompareAndSetError
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied

_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor(
            name="kernel.agent_tools.remote_source." + action,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        )
        for action in ("create", "update", "disable", "delete")
    )
)


class CustomRemoteSourceCommandError(RuntimeError):
    """Fixed diagnostic; source content and connection material remain private."""


class CustomRemoteSourceOAuthUnavailable(CustomRemoteSourceCommandError):
    """OAuth prerequisite failed before any source or idempotency mutation."""


class CustomRemoteSourceConflict(CustomRemoteSourceCommandError):
    """The expected source revision no longer matches."""


class CustomRemoteSourceOutcomeUnknown(CustomRemoteSourceCommandError):
    """Inspect the source and exact command key after an unconfirmed transaction."""


@dataclass(frozen=True, slots=True)
class CustomRemoteSourceMutation:
    source: CustomRemoteSource
    duplicate: bool


@dataclass(frozen=True, slots=True)
class RemoteSourceMetadata:
    source_id: str
    origin_class: str
    public_name: str
    state: str
    revision: int | None
    connection_type_id: str
    endpoint_setting_field: str
    authentication_class: str
    connection_id: str | None
    owner_plugin_id: str | None


@dataclass(frozen=True, slots=True)
class RemoteSourcePage:
    sources: tuple[RemoteSourceMetadata, ...]
    limit: int
    returned_count: int
    next_after_source_id: str | None


class RemoteSourceInventory:
    """Current declared sources and canonical custom intent, never readiness."""

    def __init__(self, *, home, plugin_source_roots, mounted_runtime, storage_provider=None):
        self._home = resolve_home(home)
        self._roots = tuple(Path(root).resolve() for root in plugin_source_roots)
        if type(mounted_runtime) is not MountedPluginRuntime:
            raise CustomRemoteSourceCommandError("remote_source_inventory_unavailable")
        self._mounted = mounted_runtime
        with _boundary():
            self._provider = connection_storage(storage_provider)

    def list(self, *, limit=50, after_source_id=None):
        with _boundary():
            if type(limit) is not int or not 1 <= limit <= 100:
                raise ValueError
            if after_source_id is not None:
                bounded_text(after_source_id, 255, minimum=1)

            def read(declared, storage):
                custom = storage.remote_sources.list_page(
                    limit=limit + 1, after_source_id=after_source_id
                )
                candidates = (
                    item
                    for item in (
                        *declared,
                        *(custom_remote_source_metadata(source) for source in custom),
                    )
                    if after_source_id is None or item.source_id > after_source_id
                )
                page = nsmallest(limit + 1, candidates, key=lambda item: item.source_id)
                if len({item.source_id for item in page}) != len(page):
                    raise ValueError
                rows = tuple(page[:limit])
                return RemoteSourcePage(
                    rows, limit, len(rows), rows[-1].source_id if len(page) > limit else None
                )

            return self._read(read)

    def get(self, *, source_id):
        with _boundary():
            bounded_text(source_id, 255, minimum=1)

            def read(declared, storage):
                matches = tuple(item for item in declared if item.source_id == source_id)
                if len(matches) > 1:
                    raise ValueError
                if matches:
                    return matches[0]
                try:
                    require_correlation_id(source_id)
                except ValueError:
                    return None
                source = storage.remote_sources.get(source_id)
                return None if source is None else custom_remote_source_metadata(source)

            return self._read(read)

    def _read(self, operation):
        with self._mounted.open_operation_scope() as scope:

            def read():
                runtime = self._mounted.loading_result_for_host(
                    app_home=self._home, source_roots=self._roots
                )
                sources = tuple(
                    RemoteSourceMetadata(
                        facet.payload["source_id"],
                        "plugin_facet",
                        facet.payload["public_name"],
                        "declared",
                        None,
                        facet.payload["connection_type_id"],
                        facet.payload["endpoint_setting_field"],
                        facet.payload["authentication_class"],
                        None,
                        owner.plugin_id,
                    )
                    for owner in _current_contributions(runtime)
                    for facet in owner.remote_sources
                )
                with self._provider.session(readonly=True) as storage, storage.read_snapshot():
                    metadata = runtime._publication_metadata
                    if metadata is None or metadata.history is None:
                        raise CustomRemoteSourceCommandError("remote_source_inventory_unavailable")
                    storage.history.require_current(metadata.history)
                    result = operation(sources, storage)
                    storage.history.require_current(metadata.history)
                    return result

            return scope._run_while_active(read)


def custom_remote_source_metadata(source):
    content = source.content.payload
    return RemoteSourceMetadata(
        source.source_brane_id,
        "custom_brane",
        content["public_name"],
        source.state,
        source.revision,
        content["connection_type_id"],
        content["endpoint_setting_field"],
        content["authentication_class"],
        source.connection_id,
        None,
    )


class CustomRemoteSourceCommands:
    """Closed public source commands derive contract commitments in Core.

    Source creation never reads credentials or selects a gateway. OAuth metadata
    requires the current fixed profile; registration and authorization remain separate.
    """

    def __init__(
        self,
        *,
        home: Path | None,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime=None,
        storage_provider=None,
    ):
        self._home = resolve_home(home)
        self._roots = tuple(Path(root).resolve() for root in plugin_source_roots)
        self._mounted = mounted_runtime
        with _boundary():
            self._provider = connection_storage(storage_provider)

    def create(
        self,
        *,
        connection_id,
        public_name,
        endpoint_setting_field,
        authentication_class,
        idempotency_key,
        command_origin,
    ):
        return self._execute(
            "create",
            command_origin,
            idempotency_key,
            dict(
                source_brane_id=None,
                expected_revision=0,
                connection_id=connection_id,
                public_name=public_name,
                endpoint_setting_field=endpoint_setting_field,
                authentication_class=authentication_class,
            ),
        )

    def update(
        self,
        *,
        source_brane_id,
        expected_revision,
        connection_id,
        public_name,
        endpoint_setting_field,
        authentication_class,
        idempotency_key,
        command_origin,
    ):
        return self._execute(
            "update",
            command_origin,
            idempotency_key,
            dict(
                source_brane_id=source_brane_id,
                expected_revision=expected_revision,
                connection_id=connection_id,
                public_name=public_name,
                endpoint_setting_field=endpoint_setting_field,
                authentication_class=authentication_class,
            ),
        )

    def disable(self, *, source_brane_id, expected_revision, idempotency_key, command_origin):
        return self._execute(
            "disable",
            command_origin,
            idempotency_key,
            dict(
                source_brane_id=source_brane_id,
                expected_revision=expected_revision,
            ),
        )

    def delete(self, *, source_brane_id, expected_revision, idempotency_key, command_origin):
        return self._execute(
            "delete",
            command_origin,
            idempotency_key,
            dict(
                source_brane_id=source_brane_id,
                expected_revision=expected_revision,
            ),
        )

    def _execute(self, action, origin, key, payload):
        _admit(action, origin)
        with _boundary():
            validate_idempotency_key(key)
            if action != "create":
                require_correlation_id(payload["source_brane_id"])
                value = payload["expected_revision"]
                if type(value) is not int or not 1 <= value < 2**63:
                    raise CustomRemoteSourceConflict("remote_source_revision_conflict")
            if action in ("create", "update"):
                validate_connection_id(payload["connection_id"])
                bounded_text(payload["public_name"], 128, minimum=1)
                bounded_text(payload["endpoint_setting_field"], 128, minimum=1)
                if payload["authentication_class"] not in ("none", "static_bearer", "oauth_bearer"):
                    raise CustomRemoteSourceCommandError("remote_source_authentication_unavailable")
            command_scope = CommandIdempotencyScope(
                command_name="kernel.agent_tools.remote_source." + action,
                command_origin=origin,
                authority_scope="local_operator",
                profile_namespace="agent_tools.remote_sources",
            )
            digest = command_idempotency_request_digest(scope=command_scope, payload=payload)
            if payload.get("authentication_class") == "oauth_bearer":
                # A completed OAuth command can be inspected even after the
                # authorizing runtime is withdrawn.
                previous = self._completed(command_scope, key, digest)
                if previous is not None:
                    return CustomRemoteSourceMutation(previous, True)
                if type(self._mounted) is not MountedPluginRuntime:
                    raise CustomRemoteSourceOAuthUnavailable(
                        "remote_source_oauth_runtime_unavailable"
                    )
                with self._mounted.open_operation_scope() as runtime_scope:
                    return runtime_scope._run_while_active(
                        lambda: self._mutate(
                            action, payload, command_scope, key, digest, oauth=True
                        )
                    )
            return self._mutate(action, payload, command_scope, key, digest)

    def _completed(self, command_scope, key, digest):
        with self._provider.session(readonly=True) as storage, storage.read_snapshot():
            return self._receipt(storage, command_scope, key, digest)

    @staticmethod
    def _receipt(storage, command_scope, key, digest):
        entry = storage.idempotency.get(scope=command_scope, idempotency_key=key)
        if entry is None:
            return None
        if entry.request_digest != digest:
            raise CustomRemoteSourceConflict("remote_source_idempotency_conflict")
        if entry.state is not CommandIdempotencyRecordState.COMPLETED:
            raise CustomRemoteSourceOutcomeUnknown("remote_source_command_outcome_unknown")
        source = storage.remote_sources.get(entry.invocation_id)
        if source is None:
            raise CustomRemoteSourceOutcomeUnknown("remote_source_command_outcome_unknown")
        return source

    def _mutate(self, action, payload, command_scope, key, digest, *, oauth=False):
        now = datetime.now(UTC)
        timestamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        identity = payload["source_brane_id"] or str(uuid.uuid4())
        duplicate = False
        with ExitStack() as owner:
            try:
                storage, scope = owner.enter_context(_source_writer(self._provider))
            except Exception:
                # No command body ran. A read-only installation can still
                # report a previously completed command.
                if not oauth:
                    previous = self._completed(command_scope, key, digest)
                    if previous is not None:
                        return CustomRemoteSourceMutation(previous, True)
                raise
            store, commands = storage.remote_sources, storage.idempotency
            if not oauth:
                previous = self._receipt(storage, command_scope, key, digest)
                if previous is not None:
                    return CustomRemoteSourceMutation(previous, True)
            # This prerequisite is checked before reserving the command or
            # writing a source. Its refusal is not an uncertain effect.
            try:
                profile = (
                    current_oauth_profile(
                        runtime=self._mounted.loading_result_for_host(
                            app_home=self._home, source_roots=self._roots
                        ),
                        home=self._home,
                        plugin_source_roots=self._roots,
                        storage_session=storage,
                    )
                    if oauth
                    else None
                )
            except OAuthSourceUnavailable:
                raise CustomRemoteSourceOAuthUnavailable(
                    "remote_source_oauth_runtime_unavailable"
                ) from None
            reservation = commands.reserve(
                scope=command_scope,
                idempotency_key=key,
                request_digest=digest,
                selected_provider_id=None,
                invocation_id=identity,
                now=timestamp,
                expires_at=(now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
            if reservation.state is CommandIdempotencyReservationState.DUPLICATE_COMPLETED:
                duplicate = True
            elif reservation.state is not CommandIdempotencyReservationState.RESERVED:
                raise CustomRemoteSourceConflict("remote_source_idempotency_conflict")
            else:
                current = (
                    None
                    if action == "create"
                    else _expected(store, identity, payload["expected_revision"])
                )
                if current is not None and (
                    current.state == "deleted" or (action != "delete" and current.state != "active")
                ):
                    raise CustomRemoteSourceConflict("remote_source_state_conflict")
                if action in ("create", "update"):
                    content, connection, declaration = self._content(
                        storage, payload, profile=profile
                    )
                    source = CustomRemoteSource(
                        identity,
                        1 if current is None else current.revision + 1,
                        "active",
                        content,
                        connection.connection_id,
                        store.connection_creation_event_id(connection.connection_id),
                    )
                    if profile is not None:
                        validate_oauth_source_connection(
                            source=source,
                            connection=connection,
                            declaration=declaration,
                            profile=profile,
                        )
                    else:
                        validate_custom_remote_source_connection(
                            content,
                            connection=connection,
                            declaration=declaration,
                            binding=source.binding,
                        )
                else:
                    source = replace(
                        current,
                        revision=current.revision + 1,
                        state="disabled" if action == "disable" else "deleted",
                    )
                if current is None:
                    store.create(scope=scope, source=source)
                else:
                    store.compare_and_set(scope=scope, expected=current, replacement=source)
                commands.complete(
                    expected_reservation=reservation.record,
                    scope=command_scope,
                    idempotency_key=key,
                    selected_provider_id=None,
                    invocation_id=identity,
                    trace_event_id=None,
                    trace_event_sequence=None,
                    now=timestamp,
                )
        try:
            source = self._completed(command_scope, key, digest)
            if source is None:
                raise ValueError
        except Exception:
            raise CustomRemoteSourceOutcomeUnknown(
                "remote_source_command_outcome_unknown"
            ) from None
        return CustomRemoteSourceMutation(source, duplicate)

    def _content(self, storage, payload, *, profile=None):
        connection, _ = storage.connections.get_active_with_event_revision(payload["connection_id"])
        declaration = resolve_activated_connection_type_in_session(
            self._home, self._roots, connection.connection_type_id, storage_session=storage
        )
        content = CustomRemoteSourceContent(
            {
                "schema_id": CUSTOM_REMOTE_SOURCE_SCHEMA_ID,
                "schema_version": 1,
                "public_name": payload["public_name"],
                "transport_class": "streamable_http",
                "connection_type_id": declaration.connection_type_id,
                "connection_type_declaration_digest": declaration.digest,
                "endpoint_setting_field": payload["endpoint_setting_field"],
                "authentication_class": payload["authentication_class"],
                **REMOTE_PACKAGE_COORDINATES,
                "authorization_profile_id": None
                if profile is None
                else profile.profile.payload["schema_id"],
                "authorization_profile_digest": None if profile is None else profile.profile.digest,
                "registration_requirement_class": None if profile is None else "local_operator",
                "client_registration_declaration_id": None,
                "client_registration_declaration_digest": None,
            }
        )
        return content, connection, declaration


def read_custom_remote_source(
    *, home: Path | None, source_brane_id: str, storage_provider=None
) -> CustomRemoteSource | None:
    with (
        _boundary(),
        connection_storage(storage_provider).session(readonly=True) as storage,
        storage.read_snapshot(),
    ):
        return storage.remote_sources.get(source_brane_id)


def create_custom_remote_source(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    content: Mapping,
    connection_id: str,
    command_origin: str | None,
    storage_provider=None,
) -> CustomRemoteSource:
    _admit("create", command_origin)
    with _boundary():
        app_home = resolve_home(home)
        content = CustomRemoteSourceContent(content)
        with _source_writer(connection_storage(storage_provider)) as (storage, scope):
            store = storage.remote_sources
            declaration = resolve_activated_connection_type_in_session(
                app_home,
                plugin_source_roots,
                content.payload["connection_type_id"],
                storage_session=storage,
            )
            source = CustomRemoteSource(
                str(uuid.uuid4()),
                1,
                "active",
                content,
                connection_id,
                store.connection_creation_event_id(connection_id),
            )
            connection, _ = storage.connections.get_active_with_event_revision(connection_id)
            validate_custom_remote_source_connection(
                content, connection=connection, declaration=declaration, binding=source.binding
            )
            return store.create(scope=scope, source=source)


def update_custom_remote_source(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    source_brane_id: str,
    expected_revision: int,
    content: Mapping,
    connection_id: str,
    command_origin: str | None,
    storage_provider=None,
) -> CustomRemoteSource:
    _admit("update", command_origin)
    with _boundary():
        app_home = resolve_home(home)
        content = CustomRemoteSourceContent(content)
        with _source_writer(connection_storage(storage_provider)) as (storage, scope):
            store = storage.remote_sources
            declaration = resolve_activated_connection_type_in_session(
                app_home,
                plugin_source_roots,
                content.payload["connection_type_id"],
                storage_session=storage,
            )
            current = _expected(store, source_brane_id, expected_revision)
            source = replace(
                current,
                revision=current.revision + 1,
                content=content,
                connection_id=connection_id,
                connection_created_event_id=store.connection_creation_event_id(connection_id),
            )
            connection, _ = storage.connections.get_active_with_event_revision(connection_id)
            validate_custom_remote_source_connection(
                content, connection=connection, declaration=declaration, binding=source.binding
            )
            return store.compare_and_set(scope=scope, expected=current, replacement=source)


def disable_custom_remote_source(
    *,
    home: Path | None,
    source_brane_id: str,
    expected_revision: int,
    command_origin: str | None,
    storage_provider=None,
) -> CustomRemoteSource:
    return _transition(
        home,
        source_brane_id,
        expected_revision,
        command_origin,
        "disable",
        "disabled",
        storage_provider,
    )


def delete_custom_remote_source(
    *,
    home: Path | None,
    source_brane_id: str,
    expected_revision: int,
    command_origin: str | None,
    storage_provider=None,
) -> CustomRemoteSource:
    return _transition(
        home,
        source_brane_id,
        expected_revision,
        command_origin,
        "delete",
        "deleted",
        storage_provider,
    )


def _transition(home, source_brane_id, revision, origin, action, state, storage_provider):
    _admit(action, origin)
    with (
        _boundary(),
        _source_writer(connection_storage(storage_provider)) as (
            storage,
            scope,
        ),
    ):
        store = storage.remote_sources
        current = _expected(store, source_brane_id, revision)
        return store.compare_and_set(
            scope=scope,
            expected=current,
            replacement=replace(current, revision=current.revision + 1, state=state),
        )


@contextmanager
def _source_writer(provider):
    committed = False
    try:
        with provider.session() as storage:
            scope = None
            try:
                with storage.transaction() as scope:
                    yield storage, scope
            except Exception:
                if scope is not None:
                    try:
                        storage.require_rolled_back(scope)
                    except Exception:
                        raise CustomRemoteSourceOutcomeUnknown(
                            "remote_source_command_outcome_unknown"
                        ) from None
                raise
            committed = True
    except Exception:
        if committed:
            raise CustomRemoteSourceOutcomeUnknown(
                "remote_source_command_outcome_unknown"
            ) from None
        raise


def _expected(store, identity, revision):
    if type(revision) is not int or not 1 <= revision < 2**63:
        raise CustomRemoteSourceConflict("remote_source_revision_conflict")
    current = store.get(identity)
    if current is None or current.revision != revision:
        raise CustomRemoteSourceConflict("remote_source_revision_conflict")
    return current


def _admit(action, origin):
    try:
        _POLICY.require_allowed(
            CommandRequest(
                command_name="kernel.agent_tools.remote_source." + action,
                origin=origin,
                actor_id=None,
            )
        )
    except CommandPolicyDenied, ValueError:
        raise CustomRemoteSourceCommandError("remote_source_command_not_allowed") from None


@contextmanager
def _boundary():
    try:
        yield
    except TransactionOutcomeUnknownError:
        raise CustomRemoteSourceOutcomeUnknown("remote_source_command_outcome_unknown") from None
    except CustomRemoteSourceCommandError:
        raise
    except RemoteSourceCompareAndSetError:
        raise CustomRemoteSourceConflict("remote_source_revision_conflict") from None
    except Exception:
        raise CustomRemoteSourceCommandError("remote_source_command_unavailable") from None
