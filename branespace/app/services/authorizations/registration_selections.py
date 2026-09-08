"""Explicit local choices from host-issued, short-lived client options."""

from __future__ import annotations

import secrets
import time
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.oauth_registration_terminal import select_oauth_client_registration
from branespace.app.services.authorizations.client_registrations import oauth_callback_uri
from branespace.app.services.authorizations.source_admission import resolve_oauth_source_origin
from branespace.app.services.plugin_runtime import MountedPluginRuntime
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.authorizations.registration_selections import (
    SQLiteAuthorizationRegistrationSelectionStore,
)
from branespace.data_layer.sqlite.authorizations.registrations import (
    SQLiteAuthorizationRegistrationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
)
from branespace.kernel.ports.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID,
    OAuthClientRegistrationSelection,
    oauth_resource_matches_endpoint,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._values import (
    bounded_value,
    identity,
    value_digest,
)

_COMMAND = "kernel.connection_authorization.oauth.client_registration.select"
_POLICY = CommandPolicy(descriptors=(CommandDescriptor(_COMMAND, (LOCAL_CLI_COMMAND_ORIGIN,)),))
_OPTIONS_ID = "connection.authorization.oauth.client_registration_options.v1"


class ClientSelectionUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("client_registration_selection_unavailable")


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

    def select_from_controlling_terminal(self, *, source_id, expected_source_revision):
        """No caller-supplied snapshot, default choice, Boolean consent or network work."""
        with _boundary():
            _POLICY.require_allowed(
                CommandRequest(_COMMAND, LOCAL_CLI_COMMAND_ORIGIN, "local.node.operator")
            )
            identity(source_id)
            if (
                type(expected_source_revision) is not int
                or not 1 <= expected_source_revision < 2**63
            ):
                raise ClientSelectionUnavailable
            with self._mounted.open_operation_scope() as runtime_scope:
                monotonic_end = time.monotonic() + 120
                origin, registration, expected, snapshot = runtime_scope._run_while_active(
                    lambda: self._prepare(source_id, expected_source_revision)
                )
                if time.monotonic() >= monotonic_end:
                    raise ClientSelectionUnavailable
                option_id = select_oauth_client_registration(snapshot=snapshot)
                if option_id is None:
                    raise ClientSelectionDeclined
                options = tuple(
                    option
                    for option in snapshot["options"]
                    if type(option_id) is str and option["option_id"] == option_id
                )
                if len(options) != 1:
                    raise ClientSelectionUnavailable
                selection = OAuthClientRegistrationSelection(
                    {
                        "schema_id": OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID,
                        "schema_version": 1,
                        "selection_id": str(uuid4()),
                        "revision": expected.revision + 1,
                        "slot_digest": expected.slot_digest,
                        **{
                            name: snapshot[name]
                            for name in (
                                "consumer_class",
                                "consumer_binding",
                                "connection_id",
                                "connection_revision",
                                "connection_binding_digest",
                                "connection_type_id",
                                "connection_type_declaration_digest",
                                "authorization_profile_id",
                                "authorization_profile_digest",
                                "presenter_origin",
                                "presenter_session_id",
                                "nonce",
                            )
                        },
                        "registration_id": registration.payload["registration_id"],
                        "registration_record_digest": registration.digest,
                        "options_snapshot_id": snapshot["snapshot_id"],
                        "options_snapshot_digest": value_digest(_OPTIONS_ID, snapshot),
                        "option_id": option_id,
                        "option_expires_at_epoch_ms": snapshot["expires_at_epoch_ms"],
                    }
                )

                def publish():
                    with closing(connect_existing_database(database_path(self._home))) as database:
                        transactions = SQLiteUnitOfWork(database)

                        def admitted(proposed, scope):
                            transactions.require_active_for_connection(scope, connection=database)
                            if (
                                time.time_ns() // 1_000_000 >= snapshot["expires_at_epoch_ms"]
                                or time.monotonic() >= monotonic_end
                                or proposed != selection
                            ):
                                raise ClientSelectionUnavailable
                            fresh_origin, fresh_registration = self._parents(
                                database, source_id, expected_source_revision
                            )
                            if fresh_origin != origin or fresh_registration != registration:
                                raise ClientSelectionUnavailable
                            if (
                                time.time_ns() // 1_000_000 >= snapshot["expires_at_epoch_ms"]
                                or time.monotonic() >= monotonic_end
                            ):
                                raise ClientSelectionUnavailable

                        store = SQLiteAuthorizationRegistrationSelectionStore(
                            database, transactions=transactions, require_choice_current=admitted
                        )
                        with transactions.transaction() as scope:
                            return store.publish(
                                scope=scope, expected=expected, selection=selection
                            )

                try:
                    result = runtime_scope._run_while_active(publish)
                except TransactionOutcomeUnknownError:
                    raise ClientSelectionOutcomeUnknown(selection.payload["selection_id"]) from None
                try:
                    if (
                        inspect_oauth_registration_selection(
                            home=self._home, selection_id=selection.payload["selection_id"]
                        )
                        != result
                    ):
                        raise ClientSelectionOutcomeUnknown(selection.payload["selection_id"])
                    return result
                except Exception:
                    raise ClientSelectionOutcomeUnknown(selection.payload["selection_id"]) from None

    def _prepare(self, source_id, revision):
        with closing(connect_existing_database(database_path(self._home))) as database:
            transactions = SQLiteUnitOfWork(database)
            with transactions.transaction():
                origin, registration = self._parents(database, source_id, revision)
                slot_digest = value_digest(
                    "connection.authorization.oauth.client_registration_selection.slot.v1",
                    {
                        "consumer_class": "remote_mcp",
                        "connection_id": origin.connection_id,
                        "source_id": source_id,
                    },
                )
                expected = SQLiteAuthorizationRegistrationSelectionStore(
                    database, transactions=transactions, require_choice_current=_inspection_only
                ).get_slot(slot_digest)
                snapshot = bounded_value(
                    {
                        "schema_id": _OPTIONS_ID,
                        "schema_version": 1,
                        "snapshot_id": str(uuid4()),
                        "consumer_class": "remote_mcp",
                        "consumer_binding": {
                            "remote_source_binding": origin.source.binding.payload,
                            "remote_source_binding_digest": origin.source.binding.digest,
                        },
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
                        "presenter_origin": "local.cli",
                        "presenter_session_id": None,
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
                return origin, registration, expected, snapshot

    def _parents(self, database, source_id, revision):
        origin = resolve_oauth_source_origin(
            database=database,
            home=self._home,
            plugin_source_roots=self._roots,
            runtime=self._mounted.loading_result_for_host(
                app_home=self._home, source_roots=self._roots
            ),
            source_id=source_id,
            revision=revision,
        )
        registration = SQLiteAuthorizationRegistrationStore(
            database,
            transactions=SQLiteUnitOfWork(database),
            require_origin_current=_inspection_only,
        ).get_current(
            value_digest(
                "connection.authorization.oauth.client_registration.slot.v1",
                {"origin_class": "local_operator", "remote_source_brane_id": source_id},
            )
        )
        if registration is None:
            raise ClientSelectionUnavailable
        value, source = registration.payload, origin.source.content.payload
        provenance = value["origin"]
        if (
            value["callback_uri"] != self._callback
            or provenance["origin_class"] != "local_operator"
            or any(
                provenance[name] != expected
                for name, expected in (
                    ("remote_source_brane_id", source_id),
                    ("source_revision", revision),
                    ("source_content_digest", origin.source.content.digest),
                    ("source_relation_digest", origin.source.relation_digest),
                )
            )
            or any(
                value[name] != source[name]
                for name in (
                    "connection_type_id",
                    "connection_type_declaration_digest",
                    "authorization_profile_id",
                    "authorization_profile_digest",
                    "endpoint_setting_field",
                )
            )
        ):
            raise ClientSelectionUnavailable
        requirement = value["client_secret_requirement"]
        if origin.allowed_secret_names != (
            frozenset() if requirement is None else frozenset((requirement,))
        ) or not oauth_resource_matches_endpoint(value["protected_resource"], origin.endpoint):
            raise ClientSelectionUnavailable
        return origin, registration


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
    except Exception:
        raise ClientSelectionUnavailable from None
