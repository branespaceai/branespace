"""OAuth connection entry and bounded, credential-free operation inspection."""

from contextlib import closing

from branespace.app.services.governance.authorizations.ceremony.discovery import (
    open_oauth_metadata_discovery,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
    SQLiteAuthorizationCeremonyStore,
)
from branespace.data_layer.sqlite.governance.authorizations.refresh import (
    AuthorizationCeremonyConflict,
    require_refresh_grant,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.connections import validate_connection_id
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
    maintenance_scope,
)


def connect_from_controlling_terminal(
    *,
    home,
    plugin_source_roots,
    mounted_runtime,
    core_port,
    source_id,
    expected_source_revision,
    allow_refresh=False,
    replace_existing=False,
    connection_id=None,
    consumer_class="remote_mcp",
):
    with open_oauth_metadata_discovery(
        home=home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        core_port=core_port,
        source_id=source_id,
        expected_source_revision=expected_source_revision,
        replace_existing=replace_existing,
        connection_id=connection_id,
        consumer_class=consumer_class,
    ) as attempt:
        attempt.read("protected_resource")
        attempt.read("authorization_server")
        attempt.approve_ceremony(allow_refresh=allow_refresh)
        attempt.start_browser()
        return attempt.operation_id


def _operation_diagnostic(snapshot, operation_id):
    return next(
        (
            q["diagnostic_code"]
            for q in reversed(snapshot.quarantines)
            if q["operation_id"] == operation_id
        ),
        None,
    )


def operation_status(snapshot, operation_id):
    operation = next(
        o for o in snapshot.operations if o.record.payload["operation_id"] == operation_id
    )
    return {
        "operation_id": operation_id,
        "authorization_id": snapshot.authorization_id,
        "connection_id": operation.record.payload["connection_id"],
        "lifecycle_state": snapshot.lifecycle.state,
        "operation_stage": operation.state.stage,
        "outcome": operation.state.outcome,
        "diagnostic_code": _operation_diagnostic(snapshot, operation_id),
        "credential_revision": None
        if snapshot.pointer is None
        else snapshot.pointer["bundle_revision"],
    }


def inspect_oauth_operation(*, home, operation_id):
    def unavailable(*_):
        raise RuntimeError("oauth_inspection_cannot_authorize")

    with closing(connect_readonly_database(database_path(resolve_home(home)))) as db:
        store = SQLiteAuthorizationCeremonyStore(
            db,
            transactions=SQLiteUnitOfWork(db),
            require_parents_current=unavailable,
            require_presenter_decision=unavailable,
            require_coordinator_start=unavailable,
        )
        operation = store.get_operation(operation_id)
        if operation is None:
            return None
        snapshot = store.get_authorization(operation.record.payload["authorization_id"])
        return operation_status(snapshot, operation_id)


def inspect_oauth_authorization(*, home, connection_id):
    """Saved authorization metadata only; this read neither refreshes nor grants resource use."""
    validate_connection_id(connection_id)

    def unavailable(*_):
        raise RuntimeError("oauth_inspection_cannot_authorize")

    with closing(connect_readonly_database(database_path(resolve_home(home)))) as db:
        store = SQLiteAuthorizationCeremonyStore(
            db,
            transactions=SQLiteUnitOfWork(db),
            require_parents_current=unavailable,
            require_presenter_decision=unavailable,
            require_coordinator_start=unavailable,
        )
        snapshot = store.get_for_connection(connection_id, OAUTH_AUTHORIZATION_PROFILE_ID)
        refresh_authorized = False
        if snapshot is not None and snapshot.binding is not None:
            try:
                approval = next(
                    a
                    for a in snapshot.approvals
                    if a.digest == snapshot.binding["ceremony_approval_digest"]
                )
                require_refresh_grant(
                    db, authority=maintenance_scope(binding=snapshot.binding, approval=approval)
                )
            except StopIteration, ValueError, AuthorizationCeremonyConflict:
                pass
            else:
                refresh_authorized = True
        return authorization_status(snapshot, connection_id, refresh_authorized=refresh_authorized)


def authorization_status(snapshot, connection_id, *, refresh_authorized=False):
    operation = None if snapshot is None or not snapshot.operations else snapshot.operations[-1]
    pending = (
        None if snapshot is None or not snapshot.disconnect_requested else snapshot.disconnects[-1]
    )
    metadata = (
        None
        if snapshot is None or snapshot.pointer is None
        else next(
            v.payload["candidate_metadata"]
            for v in snapshot.validations
            if v.digest == snapshot.pointer["validation_fact_digest"]
        )
    )
    return {
        "schema_version": 1,
        "connection_id": connection_id,
        "authorization_id": None if snapshot is None else snapshot.authorization_id,
        "lifecycle_state": "absent" if snapshot is None else snapshot.lifecycle.state,
        "authorization_revision": 0 if snapshot is None else snapshot.lifecycle.revision,
        "lease_generation": 0 if snapshot is None else snapshot.lease.generation,
        "operation_id": pending.request["operation_id"]
        if pending is not None
        else (None if operation is None else operation.record.payload["operation_id"]),
        "operation_deadline_epoch_ms": pending.request["requested_at_epoch_ms"] + 30000
        if pending is not None and pending.retirement is None
        else (None if operation is None else operation.record.payload["deadline_epoch_ms"]),
        "operation_stage": "awaiting_writer"
        if pending is not None and pending.retirement is None
        else (None if operation is None else operation.state.stage),
        "outcome": None if operation is None or pending is not None else operation.state.outcome,
        "diagnostic_code": None
        if operation is None or pending is not None or operation.state.stage != "settled"
        else _operation_diagnostic(snapshot, operation.record.payload["operation_id"]),
        "disconnect_pending": pending is not None,
        "generation": None
        if snapshot is None or snapshot.binding is None
        else snapshot.binding["generation"],
        "credential_revision": None
        if snapshot is None or snapshot.pointer is None
        else snapshot.pointer["bundle_revision"],
        "expires_at_epoch_ms": None if metadata is None else metadata["expires_at_epoch_ms"],
        "refresh_available": bool(
            metadata is not None and metadata["refresh_available"] and refresh_authorized
        ),
    }
