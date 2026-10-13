"""Explicit local disconnect, with no provider, network, or remote revocation claim."""

import secrets
import time
from uuid import uuid4

from branespace.app.runtime.oauth.writer_owner import OAuthWriterBusy, OAuthWriterOwner
from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialCustodyUnavailable,
    OAuthCredentialVault,
)
from branespace.app.services.governance.connections.lifecycle.storage import connection_storage
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.custody_events import (
    custody_intent_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.operations import (
    OAuthAuthorizationOperation,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)


class OAuthDisconnectUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("oauth_disconnect_unavailable")


class OAuthDisconnectOutcomeUnknown(OAuthDisconnectUnavailable):
    """An unacknowledged journal commit never authorizes another cleanup step."""

    def __init__(self):
        RuntimeError.__init__(self, "oauth_disconnect_outcome_unknown")


def disconnect_oauth_authorization(
    *, home, connection_id, expected_authorization=None, storage_provider
):
    owner = None
    requested_operation_id = None
    home = resolve_home(home)

    def prohibited(*_):
        raise OAuthDisconnectUnavailable

    def writer(work):
        with provider.session() as storage:
            store = storage.authorization_ceremony_store(
                require_parents_current=prohibited,
                require_presenter_decision=prohibited,
                require_coordinator_start=prohibited,
            )
            with storage.transaction() as scope, store.coherent_reads(scope):
                snapshot = store.get_for_connection(connection_id, OAUTH_AUTHORIZATION_PROFILE_ID)
                if requested_operation_id is not None and (
                    snapshot is None
                    or not snapshot.disconnects
                    or snapshot.disconnects[-1].request["operation_id"] != requested_operation_id
                ):
                    raise OAuthDisconnectUnavailable
                return work(store, scope, snapshot)

    def request(store, scope, current):
        actual = (
            (None, 0, 0)
            if current is None
            else (current.authorization_id, current.lifecycle.revision, current.lease.generation)
        )
        if expected_authorization is not None and (
            type(expected_authorization) is not tuple
            or len(expected_authorization) != 3
            or any(type(value) is not int for value in expected_authorization[1:])
            or expected_authorization != actual
        ):
            raise OAuthDisconnectUnavailable
        if current is None:
            return None
        return store.request_disconnect(
            scope=scope,
            expected=current,
            operation_id=str(uuid4()),
            requested_at_epoch_ms=time.time_ns() // 1_000_000,
            require_operator=lambda *args: None,
        )

    def require_owner(*_):
        if owner is None:
            raise OAuthDisconnectUnavailable
        owner.require_current()

    def reserve(store, scope, current):
        require_owner()
        if not current.disconnect_requested:
            return current
        if current.lease.operation_id is not None:
            active = next(
                o
                for o in current.operations
                if o.record.payload["operation_id"] == current.lease.operation_id
            )
            if active.state.kind == "disconnect" or not current.lease.unresolved:
                return current
        intent = current.disconnects[-1]
        operation = OAuthAuthorizationOperation(
            {
                **current.operations[0].record.payload,
                "operation_id": intent.request["operation_id"],
                "operation_kind": "disconnect",
                "predecessor_state": current.lifecycle.state,
                "expected_authorization_revision": current.lifecycle.revision,
                "lease_generation": current.lease.generation + 1,
                "owner_digest": value_digest(
                    "connection.authorization.oauth.disconnect_owner.v1", secrets.token_hex(32)
                ),
                "request_commitment_digest": intent.digest,
                "deadline_epoch_ms": time.time_ns() // 1_000_000 + 30000,
            }
        )
        return store.reserve_disconnect(
            scope=scope, expected=current, operation=operation, require_owner=require_owner
        )

    def delete_entries(snapshot, entries):
        operation_id = snapshot.lease.operation_id
        for item in entries:
            if item.state.status == "proven_deleted":
                continue
            if item.state.status != "deletion_pending":

                def mark(store, scope, current, item=item):
                    require_owner()
                    commitment = custody_intent_digest(item.record, "deletion_pending")

                    def evidence(expected, successor, observed, participant):
                        if (
                            expected != item
                            or successor != "deletion_pending"
                            or observed != commitment
                            or participant is not scope
                        ):
                            raise OAuthDisconnectUnavailable

                    return store.observe_custody(
                        scope=scope,
                        expected=item,
                        successor="deletion_pending",
                        operation_id=operation_id,
                        evidence_digest=commitment,
                        require_evidence=evidence,
                    )

                item = writer(mark)

            def require_current(item=item):
                def check(store, scope, current):
                    require_owner()
                    if (
                        time.monotonic() >= end
                        or current.lease.operation_id != operation_id
                        or current.lease.unresolved
                        or not current.disconnect_requested
                        or item not in current.custody
                        or item.state.status != "deletion_pending"
                    ):
                        raise OAuthDisconnectUnavailable

                writer(check)

            proof = vault.delete_inventory_coordinate(
                connection_id=connection_id,
                record=item.record,
                require_current=require_current,
            )

            def observed(store, scope, current, item=item, proof=proof):
                require_owner()

                def evidence(expected, successor, digest, participant):
                    if (
                        expected != item
                        or successor != "proven_deleted"
                        or digest != proof
                        or participant is not scope
                    ):
                        raise OAuthDisconnectUnavailable

                store.observe_custody(
                    scope=scope,
                    expected=item,
                    successor="proven_deleted",
                    operation_id=operation_id,
                    evidence_digest=proof,
                    require_evidence=evidence,
                )

            writer(observed)

    def close_previous(snapshot):
        if snapshot.lease.operation_id is None or snapshot.lease.unresolved:
            return
        active = next(
            o
            for o in snapshot.operations
            if o.record.payload["operation_id"] == snapshot.lease.operation_id
        )
        if active.state.kind == "disconnect":
            return
        published = snapshot.pointer is not None and any(
            v.payload["operation_id"] == snapshot.lease.operation_id
            and v.digest == snapshot.pointer["validation_fact_digest"]
            for v in snapshot.validations
        )
        token = next(
            (
                e
                for e in snapshot.effects
                if e.record.payload["operation_id"] == snapshot.lease.operation_id
                and e.record.payload["capability_name"]
                in (
                    "connection.authorization.oauth.code.exchange",
                    "connection.authorization.oauth.token.refresh",
                )
            ),
            None,
        )
        if token is not None and token.state.dispatched and not published:

            def quarantine(store, scope, current):
                require_owner()
                return store.record_exchange_failure(
                    scope=scope,
                    expected_operation=active,
                    candidate=None,
                    diagnostic_code="refresh_outcome_unknown"
                    if active.state.kind == "refresh"
                    else "exchange_outcome_unknown",
                    require_evidence=lambda *args: require_owner(),
                )

            writer(quarantine)
            return
        delete_entries(
            snapshot,
            tuple(
                c
                for c in snapshot.custody
                if c.record["operation_id"] == snapshot.lease.operation_id
                and c.state.status != "current"
            ),
        )

        def settle(store, scope, current):
            require_owner()
            if published:
                return store.settle_published(scope=scope, expected_operation=active)
            if active.state.kind == "refresh":
                return store.cancel_refresh(scope=scope, expected_operation=active)
            return store.cancel_before_exchange(
                scope=scope,
                expected_operation=active,
                diagnostic_code="interrupted_before_exchange",
            )

        writer(settle)

    try:
        provider = connection_storage(storage_provider)
        snapshot = writer(request)
        if snapshot is None or not snapshot.disconnect_requested:
            return snapshot
        requested_operation_id = snapshot.disconnects[-1].request["operation_id"]
        try:
            owner = OAuthWriterOwner(home=home, authorization_id=snapshot.authorization_id)
        except OAuthWriterBusy:
            return snapshot
        snapshot = writer(lambda store, scope, current: current)
        if not snapshot.disconnect_requested:
            return snapshot
        vault, end = OAuthCredentialVault(), time.monotonic() + 30
        try:
            close_previous(snapshot)
            snapshot = writer(reserve)
        except (
            AuthorizationCeremonyConflict,
            AuthorizationCeremonyUnavailable,
            OAuthCredentialCustodyUnavailable,
        ):
            return writer(lambda store, scope, current: current)
        if snapshot.disconnects[-1].retirement is None:
            return snapshot
        try:
            delete_entries(snapshot, snapshot.custody)
        except OAuthCredentialCustodyUnavailable:
            return writer(lambda store, scope, current: current)
        return writer(
            lambda store, scope, current: store.settle_disconnect(
                scope=scope,
                expected=current,
                require_owner=require_owner,
            )
        )
    except TransactionOutcomeUnknownError:
        raise OAuthDisconnectOutcomeUnknown from None
    except Exception:
        raise OAuthDisconnectUnavailable from None
    finally:
        if owner is not None:
            owner.close()
