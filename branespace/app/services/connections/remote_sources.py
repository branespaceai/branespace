"""Trusted local custom-source management; no gateway selection or network effect."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path

from branespace.app.services.agent_tools.function_tool_preparation import (
    validate_custom_remote_source_connection,
)
from branespace.app.services.connections.contract_resolution import (
    resolve_activated_connection_type,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.connections.remote_sources import (
    RemoteSourceCompareAndSetError,
    RemoteSourcePersistenceError,
    SQLiteRemoteSourceStore,
)
from branespace.data_layer.sqlite.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
)
from branespace.kernel.domain.remote_tools.sources import (
    CustomRemoteSource,
    CustomRemoteSourceContent,
)
from branespace.kernel.ports.transactions import TransactionError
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


class CustomRemoteSourceConflict(CustomRemoteSourceCommandError):
    """The expected source revision no longer matches."""


def read_custom_remote_source(
    *, home: Path | None, source_brane_id: str
) -> CustomRemoteSource | None:
    with (
        _boundary(),
        closing(connect_readonly_database(database_path(resolve_home(home)))) as database,
    ):
        return SQLiteRemoteSourceStore(database, transactions=SQLiteUnitOfWork(database)).get(
            source_brane_id
        )


def create_custom_remote_source(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    content: Mapping,
    connection_id: str,
    command_origin: str | None,
) -> CustomRemoteSource:
    _admit("create", command_origin)
    with _boundary():
        app_home = resolve_home(home)
        content = CustomRemoteSourceContent(content)
        with closing(connect_existing_database(database_path(app_home))) as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteRemoteSourceStore(database, transactions=transactions)
            with transactions.transaction() as scope:
                declaration = resolve_activated_connection_type(
                    app_home, plugin_source_roots, content.payload["connection_type_id"]
                )
                source = CustomRemoteSource(
                    str(uuid.uuid4()),
                    1,
                    "active",
                    content,
                    connection_id,
                    store.connection_creation_event_id(connection_id),
                )
                connection, _ = SQLiteConnectionStore(database).get_active_with_event_revision(
                    connection_id
                )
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
) -> CustomRemoteSource:
    _admit("update", command_origin)
    with _boundary():
        app_home = resolve_home(home)
        content = CustomRemoteSourceContent(content)
        with closing(connect_existing_database(database_path(app_home))) as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteRemoteSourceStore(database, transactions=transactions)
            with transactions.transaction() as scope:
                declaration = resolve_activated_connection_type(
                    app_home, plugin_source_roots, content.payload["connection_type_id"]
                )
                current = _expected(store, source_brane_id, expected_revision)
                source = replace(
                    current,
                    revision=current.revision + 1,
                    content=content,
                    connection_id=connection_id,
                    connection_created_event_id=store.connection_creation_event_id(connection_id),
                )
                connection, _ = SQLiteConnectionStore(database).get_active_with_event_revision(
                    connection_id
                )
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
) -> CustomRemoteSource:
    return _transition(
        home, source_brane_id, expected_revision, command_origin, "disable", "disabled"
    )


def delete_custom_remote_source(
    *,
    home: Path | None,
    source_brane_id: str,
    expected_revision: int,
    command_origin: str | None,
) -> CustomRemoteSource:
    return _transition(
        home, source_brane_id, expected_revision, command_origin, "delete", "deleted"
    )


def _transition(home, source_brane_id, revision, origin, action, state):
    _admit(action, origin)
    with (
        _boundary(),
        closing(connect_existing_database(database_path(resolve_home(home)))) as database,
    ):
        transactions = SQLiteUnitOfWork(database)
        store = SQLiteRemoteSourceStore(database, transactions=transactions)
        with transactions.transaction() as scope:
            current = _expected(store, source_brane_id, revision)
            return store.compare_and_set(
                scope=scope,
                expected=current,
                replacement=replace(current, revision=current.revision + 1, state=state),
            )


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
    except RemoteSourceCompareAndSetError:
        raise CustomRemoteSourceConflict("remote_source_revision_conflict") from None
    except (
        RemoteSourcePersistenceError,
        TransactionError,
        ValueError,
        TypeError,
        KeyError,
        *DATABASE_OPERATION_ERRORS,
    ):
        raise CustomRemoteSourceCommandError("remote_source_command_unavailable") from None
