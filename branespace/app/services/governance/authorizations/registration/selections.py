"""Explicit local choices from host-issued, short-lived client options."""

from __future__ import annotations

import secrets
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.oauth.registration_terminal import select_oauth_client_registration
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.governance.authorizations.registration.clients import (
    oauth_callback_uri,
)
from branespace.app.services.governance.authorizations.registration.sources import (
    OAuthSourceRegistrationRequired,
    oauth_selection_parents,
    resolve_oauth_source_registration,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.connections.oauth_registration_selections import (
    SQLiteAuthorizationRegistrationSelectionStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID,
    OAuthClientRegistrationSelection,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.selections import (
    registration_selection_slot,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    bounded_value,
    identity,
    value_digest,
)

_COMMAND = "kernel.connection_authorization.oauth.client_registration.select"
_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(_COMMAND, (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN)),
    )
)
_OPTIONS_ID = "connection.authorization.oauth.client_registration_options.v1"


class ClientSelectionUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("client_registration_selection_unavailable")


class ClientRegistrationRequired(ClientSelectionUnavailable):
    """No registered client is available for this admitted custom source."""


class ClientSelectionDeclined(RuntimeError):
    def __init__(self):
        super().__init__("client_registration_selection_declined")


class ClientSelectionOutcomeUnknown(RuntimeError):
    def __init__(self, selection_id):
        super().__init__("client_registration_selection_outcome_unknown")
        self.selection_id = selection_id


def _inspection_only(*_args):
    raise ClientSelectionUnavailable


class OAuthClientRegistrationSelectionCommands:
    def __init__(self, *, home, plugin_source_roots, mounted_runtime, core_port):
        self._home = resolve_home(home)
        self._roots = tuple(Path(root).resolve() for root in plugin_source_roots)
        if type(mounted_runtime) is not MountedPluginRuntime:
            raise ClientSelectionUnavailable
        self._mounted, self._callback = mounted_runtime, oauth_callback_uri(core_port)

    def select_from_controlling_terminal(
        self,
        *,
        source_id,
        expected_source_revision,
        connection_id=None,
        consumer_class="remote_mcp",
    ):
        with _boundary(), self._mounted.open_operation_scope() as runtime_scope:
            prepared = self.prepare(
                runtime_scope=runtime_scope,
                source_id=source_id,
                expected_source_revision=expected_source_revision,
                connection_id=connection_id,
                consumer_class=consumer_class,
            )
            option_id = select_oauth_client_registration(snapshot=prepared.snapshot)
            if option_id is None:
                raise ClientSelectionDeclined
            return self.select_prepared(prepared, option_id, runtime_scope=runtime_scope)

    def prepare(
        self,
        *,
        runtime_scope,
        source_id,
        expected_source_revision,
        connection_id=None,
        presenter_session_id=None,
        consumer_class="remote_mcp",
    ):
        """Host-only ephemeral options; neither a caller-supplied snapshot nor consent."""
        with _boundary():
            origin = (
                LOCAL_CLI_COMMAND_ORIGIN
                if presenter_session_id is None
                else LOCAL_HTTP_COMMAND_ORIGIN
            )
            _POLICY.require_allowed(CommandRequest(_COMMAND, origin, "local.node.operator"))
            if presenter_session_id is not None:
                identity(presenter_session_id)
            end = time.monotonic() + 120
            parents = runtime_scope._run_while_active(
                lambda: self._prepare(
                    source_id,
                    expected_source_revision,
                    connection_id,
                    presenter_session_id,
                    consumer_class,
                )
            )
            prepared = _PreparedSelection(
                self,
                source_id,
                expected_source_revision,
                connection_id,
                consumer_class,
                end,
                *parents,
            )
            prepared.require_live()
            return prepared

    def select_prepared(self, prepared, option_id, *, runtime_scope):
        with _boundary():
            if type(prepared) is not _PreparedSelection or prepared.owner is not self:
                raise ClientSelectionUnavailable
            prepared.require_live()
            origin, registration, expected, snapshot = (
                prepared.origin,
                prepared.registration,
                prepared.expected,
                prepared.snapshot,
            )
            if not any(
                type(option_id) is str and item["option_id"] == option_id
                for item in snapshot["options"]
            ):
                raise ClientSelectionUnavailable
            selection = OAuthClientRegistrationSelection(
                {
                    "schema_id": OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID,
                    "schema_version": 1,
                    "selection_id": str(uuid4()),
                    "revision": expected.revision + 1,
                    "slot_digest": expected.slot_digest,
                    **oauth_selection_parents(origin, registration),
                    **{
                        name: snapshot[name]
                        for name in (
                            "presenter_origin",
                            "presenter_session_id",
                            "nonce",
                        )
                    },
                    "options_snapshot_id": snapshot["snapshot_id"],
                    "options_snapshot_digest": value_digest(_OPTIONS_ID, snapshot),
                    "option_id": option_id,
                    "option_expires_at_epoch_ms": snapshot["expires_at_epoch_ms"],
                }
            )
            # One attempted choice consumes this ephemeral request, including uncertain CAS.
            prepared.closed = True

            def publish():
                with closing(connect_existing_database(database_path(self._home))) as database:
                    transactions = SQLiteUnitOfWork(database)

                    def admitted(proposed, scope):
                        transactions.require_active_for_connection(scope, connection=database)
                        prepared.require_time()
                        if proposed != selection or self._parents(
                            database,
                            prepared.source_id,
                            prepared.revision,
                            prepared.connection_id,
                            prepared.consumer_class,
                        ) != (origin, registration):
                            raise ClientSelectionUnavailable
                        prepared.require_time()

                    store = SQLiteAuthorizationRegistrationSelectionStore(
                        database,
                        transactions=transactions,
                        require_choice_current=admitted,
                    )
                    with transactions.transaction() as scope:
                        return store.publish(scope=scope, expected=expected, selection=selection)

            try:
                result = runtime_scope._run_while_active(publish)
            except TransactionOutcomeUnknownError:
                raise ClientSelectionOutcomeUnknown(selection.payload["selection_id"]) from None
            try:
                if (
                    inspect_oauth_registration_selection(
                        home=self._home,
                        selection_id=selection.payload["selection_id"],
                    )
                    != result
                ):
                    raise ClientSelectionOutcomeUnknown(selection.payload["selection_id"])
                return result
            except Exception:
                raise ClientSelectionOutcomeUnknown(selection.payload["selection_id"]) from None

    def _prepare(
        self,
        source_id,
        revision,
        connection_id=None,
        presenter_session_id=None,
        consumer_class="remote_mcp",
    ):
        with closing(connect_existing_database(database_path(self._home))) as database:
            transactions = SQLiteUnitOfWork(database)
            with transactions.transaction():
                origin, registration = self._parents(
                    database, source_id, revision, connection_id, consumer_class
                )
                slot_digest = registration_selection_slot(
                    oauth_selection_parents(origin, registration)
                )
                selections = SQLiteAuthorizationRegistrationSelectionStore(
                    database, transactions=transactions, require_choice_current=_inspection_only
                )
                expected = selections.get_slot(slot_digest)
                current = selections.get_current(slot_digest)
                snapshot = bounded_value(
                    {
                        "schema_id": _OPTIONS_ID,
                        "schema_version": 1,
                        "snapshot_id": str(uuid4()),
                        "consumer_class": origin.consumer_class,
                        "consumer_binding": origin.consumer_binding,
                        "connection_id": origin.connection_id,
                        "connection_revision": origin.connection_revision,
                        "connection_binding_digest": origin.connection_digest,
                        "protected_resource_endpoint": origin.endpoint,
                        **{
                            name: registration.payload[name]
                            for name in (
                                "connection_type_id",
                                "connection_type_declaration_digest",
                                "authorization_profile_id",
                                "authorization_profile_digest",
                            )
                        },
                        "presenter_origin": "local.cli"
                        if presenter_session_id is None
                        else "local.http",
                        "presenter_session_id": presenter_session_id,
                        "expires_at_epoch_ms": time.time_ns() // 1_000_000 + 120_000,
                        "nonce": secrets.token_hex(32),
                        "expected_slot": {
                            "slot_digest": expected.slot_digest,
                            "revision": expected.revision,
                            "current": None
                            if expected.current is None
                            else {
                                "selection_id": expected.current.registration_id,
                                "record_digest": expected.current.record_digest,
                            },
                        },
                        "options": [
                            {
                                "option_id": str(uuid4()),
                                "registration_record": registration.payload,
                                "registration_record_digest": registration.digest,
                            }
                        ],
                    },
                    maximum_bytes=65536,
                )
                return origin, registration, expected, snapshot, current

    def _parents(
        self, database, source_id, revision, connection_id=None, consumer_class="remote_mcp"
    ):
        return resolve_oauth_source_registration(
            database=database,
            home=self._home,
            plugin_source_roots=self._roots,
            runtime=self._mounted.loading_result_for_host(
                app_home=self._home, source_roots=self._roots
            ),
            source_id=source_id,
            revision=revision,
            callback_uri=self._callback,
            connection_id=connection_id,
            consumer_class=consumer_class,
        )


@dataclass(slots=True, repr=False)
class _PreparedSelection:
    owner: object
    source_id: str
    revision: int | None
    connection_id: str | None
    consumer_class: str
    monotonic_end: float
    origin: object
    registration: object
    expected: object
    snapshot: object
    current: object
    closed: bool = False

    def require_time(self):
        if (
            time.monotonic() >= self.monotonic_end
            or time.time_ns() // 1_000_000 >= self.snapshot["expires_at_epoch_ms"]
        ):
            raise ClientSelectionUnavailable

    def require_live(self):
        self.require_time()
        if self.closed:
            raise ClientSelectionUnavailable

    @property
    def has_current_choice(self):
        expected = oauth_selection_parents(self.origin, self.registration)
        return self.current is not None and all(
            self.current.payload[name] == value for name, value in expected.items()
        )


def inspect_oauth_registration_selection(*, home, selection_id):
    with (
        _boundary(),
        closing(connect_readonly_database(database_path(resolve_home(home)))) as database,
    ):
        return SQLiteAuthorizationRegistrationSelectionStore(
            database,
            transactions=SQLiteUnitOfWork(database),
            require_choice_current=_inspection_only,
        ).get_selection(selection_id)


@contextmanager
def _boundary():
    try:
        yield
    except ClientSelectionUnavailable, ClientSelectionDeclined, ClientSelectionOutcomeUnknown:
        raise
    except OAuthSourceRegistrationRequired:
        raise ClientRegistrationRequired from None
    except Exception:
        raise ClientSelectionUnavailable from None
