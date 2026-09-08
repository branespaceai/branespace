"""Trusted local client registration joins, review and one canonical publication."""

from __future__ import annotations

import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from uuid import uuid4

from branespace.app.runtime.oauth_registration_terminal import review_oauth_client_registration
from branespace.app.services.authorizations.source_admission import (
    current_oauth_profile,
    validate_oauth_source_connection,
)
from branespace.app.services.connections.contract_resolution import (
    resolve_activated_connection_type,
)
from branespace.app.services.plugin_runtime import MountedPluginRuntime
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.authorizations.registrations import (
    SQLiteAuthorizationRegistrationStore,
)
from branespace.data_layer.sqlite.connections.remote_sources import SQLiteRemoteSourceStore
from branespace.data_layer.sqlite.connections.store import SQLiteConnectionStore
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
from branespace.kernel.domain.substrate.connections import connection_binding_digest
from branespace.kernel.ports.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_CLIENT_REGISTRATION_SCHEMA_ID,
    OAuthClientRegistration,
    oauth_resource_matches_endpoint,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._values import (
    bounded_value,
    identity,
    record,
    value_digest,
)

_COMMAND = "kernel.connection_authorization.oauth.client_registration.register"
_POLICY = CommandPolicy(descriptors=(CommandDescriptor(_COMMAND, (LOCAL_CLI_COMMAND_ORIGIN,)),))
OAUTH_CALLBACK_PATH = "/api/v1/oauth/callback"
_OPERATOR_FIELDS = frozenset(
    (
        "issuer",
        "protected_resource",
        "client_id",
        "client_class",
        "token_endpoint_auth_method",
        "default_scopes",
        "allowed_scopes",
        "client_secret_requirement",
    )
)


class ClientRegistrationUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("client_registration_unavailable")


class ClientRegistrationDeclined(RuntimeError):
    def __init__(self):
        super().__init__("client_registration_declined")


class ClientRegistrationOutcomeUnknown(RuntimeError):
    def __init__(self, registration_id):
        super().__init__("client_registration_outcome_unknown")
        self.registration_id = registration_id


def oauth_callback_uri(core_port):
    """The host supplies its configured listener port; callers cannot select a path or host."""
    if type(core_port) is not int or not 1 <= core_port <= 65535:
        raise ClientRegistrationUnavailable
    return f"http://127.0.0.1:{core_port}{OAUTH_CALLBACK_PATH}"


@dataclass(frozen=True, slots=True, repr=False)
class _RegistrationOrigin:
    source: object
    profile: object
    connection_id: str
    connection_revision: int
    connection_digest: str
    endpoint: str
    allowed_secret_names: frozenset


class OAuthClientRegistrationCommands:
    def __init__(self, *, home, plugin_source_roots, mounted_runtime, core_port):
        from pathlib import Path

        self._home = resolve_home(home)
        self._roots = tuple(Path(root).resolve() for root in plugin_source_roots)
        if type(mounted_runtime) is not MountedPluginRuntime:
            raise ClientRegistrationUnavailable
        self._mounted = mounted_runtime
        self._callback = oauth_callback_uri(core_port)

    def register_from_controlling_terminal(self, *, source_id, expected_source_revision, fields):
        """No consent parameter or registration input from a remote provider or HTTP presenter."""
        with _boundary():
            _POLICY.require_allowed(
                CommandRequest(_COMMAND, LOCAL_CLI_COMMAND_ORIGIN, "local.node.operator")
            )
            identity(source_id)
            if (
                type(expected_source_revision) is not int
                or not 1 <= expected_source_revision < 2**63
            ):
                raise ClientRegistrationUnavailable
            fields = record(bounded_value(fields, maximum_bytes=16384), _OPERATOR_FIELDS)
            with self._mounted.open_operation_scope() as runtime_scope:
                prepared, expected_slot, origin = runtime_scope._run_while_active(
                    lambda: self._prepare(source_id, expected_source_revision, fields)
                )
                expires_at, monotonic_end = time.time() + 120, time.monotonic() + 120
                approved = review_oauth_client_registration(
                    registration=prepared,
                    expected_slot=expected_slot,
                    connection_id=origin.connection_id,
                    connection_revision=origin.connection_revision,
                    endpoint=origin.endpoint,
                )
                if approved is not True:
                    raise ClientRegistrationDeclined

                def publish():
                    with closing(connect_existing_database(database_path(self._home))) as database:
                        transactions = SQLiteUnitOfWork(database)

                        def admitted(registration, scope):
                            transactions.require_active_for_connection(scope, connection=database)
                            if (
                                time.time() >= expires_at
                                or time.monotonic() >= monotonic_end
                                or registration != prepared
                                or self._origin(database, source_id, expected_source_revision)
                                != origin
                            ):
                                raise ClientRegistrationUnavailable
                            if time.time() >= expires_at or time.monotonic() >= monotonic_end:
                                raise ClientRegistrationUnavailable

                        store = SQLiteAuthorizationRegistrationStore(
                            database, transactions=transactions, require_origin_current=admitted
                        )
                        with transactions.transaction() as scope:
                            return store.publish(
                                scope=scope,
                                expected=expected_slot,
                                registration=prepared,
                                actor_id="local.node.operator",
                            )

                try:
                    result = runtime_scope._run_while_active(publish)
                except TransactionOutcomeUnknownError:
                    raise ClientRegistrationOutcomeUnknown(
                        prepared.payload["registration_id"]
                    ) from None
                try:
                    if (
                        inspect_oauth_client_registration(
                            home=self._home, registration_id=prepared.payload["registration_id"]
                        )
                        != result
                    ):
                        raise ClientRegistrationOutcomeUnknown(prepared.payload["registration_id"])
                    return result
                except Exception:
                    raise ClientRegistrationOutcomeUnknown(
                        prepared.payload["registration_id"]
                    ) from None

    def _prepare(self, source_id, revision, fields):
        with closing(connect_existing_database(database_path(self._home))) as database:
            transactions = SQLiteUnitOfWork(database)
            with transactions.transaction():
                origin = self._origin(database, source_id, revision)
                value = origin.source.content.payload
                profile = origin.profile.profile.payload
                source_origin = {
                    "origin_class": "local_operator",
                    "remote_source_brane_id": source_id,
                    "source_revision": revision,
                    "source_content_digest": origin.source.content.digest,
                    "source_relation_digest": origin.source.relation_digest,
                    "command_operation_id": str(uuid4()),
                }
                registration = OAuthClientRegistration(
                    {
                        "schema_id": OAUTH_CLIENT_REGISTRATION_SCHEMA_ID,
                        "schema_version": 1,
                        "registration_id": str(uuid4()),
                        "origin": source_origin,
                        "slot_digest": value_digest(
                            "connection.authorization.oauth.client_registration.slot.v1",
                            {"origin_class": "local_operator", "remote_source_brane_id": source_id},
                        ),
                        "connection_type_id": value["connection_type_id"],
                        "connection_type_declaration_digest": value[
                            "connection_type_declaration_digest"
                        ],
                        "authorization_profile_id": value["authorization_profile_id"],
                        "authorization_profile_digest": value["authorization_profile_digest"],
                        "endpoint_setting_field": value["endpoint_setting_field"],
                        "callback_uri": self._callback,
                        **{
                            name: profile[name]
                            for name in (
                                "scope_derivation_policy",
                                "audience_mechanism",
                                "issuer_response_validation",
                            )
                        },
                        **fields,
                    }
                )
                requirement = registration.payload["client_secret_requirement"]
                if origin.allowed_secret_names != (
                    frozenset() if requirement is None else frozenset((requirement,))
                ) or not oauth_resource_matches_endpoint(
                    registration.payload["protected_resource"], origin.endpoint
                ):
                    raise ClientRegistrationUnavailable
                store = SQLiteAuthorizationRegistrationStore(
                    database, transactions=transactions, require_origin_current=_inspection_only
                )
                return registration, store.get_slot(registration.payload["slot_digest"]), origin

    def _origin(self, database, source_id, revision):
        source = SQLiteRemoteSourceStore(database, transactions=SQLiteUnitOfWork(database)).get(
            source_id
        )
        if source is None or source.state != "active" or source.revision != revision:
            raise ClientRegistrationUnavailable
        connection, connection_revision = SQLiteConnectionStore(
            database
        ).get_active_with_event_revision(source.connection_id)
        declaration = resolve_activated_connection_type(
            self._home, self._roots, connection.connection_type_id
        )
        profile = current_oauth_profile(
            runtime=self._mounted.loading_result_for_host(
                app_home=self._home, source_roots=self._roots
            ),
            home=self._home,
            plugin_source_roots=self._roots,
        )
        projection = validate_oauth_source_connection(
            source=source, connection=connection, declaration=declaration, profile=profile
        )
        return _RegistrationOrigin(
            source,
            profile,
            connection.connection_id,
            connection_revision,
            connection_binding_digest(connection),
            projection.payload["endpoint"],
            declaration.allowed_secret_names,
        )


def _inspection_only(*_args):
    raise ClientRegistrationUnavailable


def inspect_oauth_client_registration(*, home, registration_id):
    with (
        _boundary(),
        closing(connect_readonly_database(database_path(resolve_home(home)))) as database,
    ):
        return SQLiteAuthorizationRegistrationStore(
            database,
            transactions=SQLiteUnitOfWork(database),
            require_origin_current=_inspection_only,
        ).get_registration(registration_id)


@contextmanager
def _boundary():
    try:
        yield
    except (
        ClientRegistrationUnavailable,
        ClientRegistrationDeclined,
        ClientRegistrationOutcomeUnknown,
    ):
        raise
    except Exception:
        raise ClientRegistrationUnavailable from None
