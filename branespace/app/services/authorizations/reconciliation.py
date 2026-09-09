"""Local completion of an already validated publication; never repeat token exchange."""

from contextlib import closing

from branespace.app.runtime.oauth_writer_owner import OAuthWriterBusy, OAuthWriterOwner
from branespace.app.services.authorizations.callback_attempt import (
    _inspection_only,
    resume_saved_attempt,
    saved_source,
)
from branespace.app.services.authorizations.credential_custody import (
    OAuthCredentialCustodyUnavailable,
    OAuthCredentialVault,
)
from branespace.app.services.authorizations.discovery_attempt import OAuthDiscoveryUnavailable
from branespace.app.services.authorizations.refresh_attempt import resume_refresh_attempt
from branespace.app.services.plugin_runtime import MountedPluginRuntime
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.authorizations.ceremonies import SQLiteAuthorizationCeremonyStore
from branespace.data_layer.sqlite.authorizations.custody import (
    custody_intent_digest,
    observe_custody,
)
from branespace.data_layer.sqlite.authorizations.refresh import cancel_refresh
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._credential_publications import (
    OAuthCredentialBundleMetadata,
)


def reconcile_oauth_operation(
    *, home, plugin_source_roots, mounted_runtime, core_port, operation_id
):
    """A settled observation is read-only. An interrupted eligible writer may finish locally."""
    if type(mounted_runtime) is not MountedPluginRuntime:
        raise OAuthDiscoveryUnavailable
    attempt = material = None
    with mounted_runtime.open_operation_scope() as runtime_scope:
        try:

            def locate():
                with closing(connect_existing_database(database_path(resolve_home(home)))) as db:
                    transactions = SQLiteUnitOfWork(db)
                    store = SQLiteAuthorizationCeremonyStore(
                        db,
                        transactions=transactions,
                        require_parents_current=_inspection_only,
                        require_presenter_decision=_inspection_only,
                        require_coordinator_start=_inspection_only,
                    )
                    operation = store.get_operation(operation_id)
                    if operation is None:
                        raise OAuthDiscoveryUnavailable
                    snapshot = store.get_authorization(operation.record.payload["authorization_id"])
                    if snapshot.pointer is not None and any(
                        v.payload["operation_id"] == operation_id
                        and v.digest == snapshot.pointer["validation_fact_digest"]
                        for v in snapshot.validations
                    ):
                        return snapshot, None
                    if (
                        operation.state.stage not in ("exchanging", "refreshing")
                        or snapshot.lease.unresolved
                    ):
                        return snapshot, None
                    validation = next(
                        (
                            v
                            for v in snapshot.validations
                            if v.payload["operation_id"] == operation_id
                        ),
                        None,
                    )
                    if validation is None:
                        return snapshot, None
                    effect = next(
                        e
                        for e in snapshot.effects
                        if e.record.digest == validation.payload["invocation_digest"]
                    )
                    approval = next(
                        a
                        for a in snapshot.approvals
                        if a.digest == validation.payload["approval_record_digest"]
                    )
                    return snapshot, (
                        validation,
                        effect.pending,
                        approval,
                        saved_source(db, transactions, approval),
                    )

            snapshot, eligible = runtime_scope._run_while_active(locate)
            if eligible is None:
                return _close_local_operation(home, snapshot, operation_id)
            validation, pending, approval, source = eligible
            context = dict(
                home=home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
                runtime_scope=runtime_scope,
                snapshot=snapshot,
            )
            if pending is None:
                attempt = resume_refresh_attempt(**context, validation=validation)
            else:
                attempt = resume_saved_attempt(
                    **context,
                    core_port=core_port,
                    pending=pending,
                    approval=approval,
                    source=source,
                )

            def current():
                def check(store, effects, admission, scope, resolve):
                    actual, operation, observed_approval = attempt._current(store)
                    if validation not in actual.validations or actual.pointer != snapshot.pointer:
                        raise OAuthDiscoveryUnavailable
                    store._require_current_parents(scope, operation.record, observed_approval)

                attempt._writer(check)

            def complete():
                if pending is not None:
                    attempt._cleanup_pending()

                def settle(store, effects, admission, scope, resolve):
                    _, operation, _ = attempt._current(store)
                    return store.settle_published(scope=scope, expected_operation=operation)

                result = attempt._writer(settle, live=False)
                attempt._closed = True
                return result

            if (
                snapshot.pointer is not None
                and snapshot.pointer["validation_fact_digest"] == validation.digest
            ):
                return complete()
            vault = OAuthCredentialVault()
            material = vault.read_candidate(
                connection_id=attempt._operation.payload["connection_id"],
                metadata=OAuthCredentialBundleMetadata(validation.payload["candidate_metadata"]),
                require_current=current,
            )
            if (
                snapshot.pointer is None
                or snapshot.pointer["validation_fact_digest"] != validation.digest
            ):

                def proof(proposed, scope):
                    if (
                        proposed != validation
                        or proposed.payload["candidate_metadata_digest"] != material.metadata.digest
                    ):
                        raise OAuthDiscoveryUnavailable

                attempt._writer(
                    lambda store, effects, admission, scope, resolve: store.recover_candidate(
                        scope=scope,
                        validation=validation,
                        require_evidence=proof,
                        require_recovery=lambda *args: attempt._owner.require_current(),
                    )
                )
            return complete()
        except Exception:
            raise OAuthDiscoveryUnavailable from None
        finally:
            if material is not None:
                material.close()
            if attempt is not None:
                attempt.close()


def _close_local_operation(home, snapshot, operation_id):
    """Close an abandoned local owner from dispatch evidence, never from elapsed time."""
    operation = next(
        o for o in snapshot.operations if o.record.payload["operation_id"] == operation_id
    )
    if snapshot.lease.operation_id != operation_id or operation.state.stage == "settled":
        return snapshot
    if snapshot.disconnect_requested:
        from branespace.app.services.authorizations.disconnect_attempt import (
            disconnect_oauth_authorization,
        )

        return disconnect_oauth_authorization(
            home=home, connection_id=operation.record.payload["connection_id"]
        )
    try:
        owner = OAuthWriterOwner(
            home=resolve_home(home), authorization_id=snapshot.authorization_id
        )
    except OAuthWriterBusy:
        return snapshot

    def writer(work):
        owner.require_current()
        with closing(connect_existing_database(database_path(resolve_home(home)))) as db:
            transactions = SQLiteUnitOfWork(db)
            store = SQLiteAuthorizationCeremonyStore(
                db,
                transactions=transactions,
                require_parents_current=_inspection_only,
                require_presenter_decision=_inspection_only,
                require_coordinator_start=_inspection_only,
            )
            with transactions.transaction() as scope, store.coherent_reads(scope):
                current = store.get_authorization(snapshot.authorization_id)
                if (
                    current.lease.operation_id != operation_id
                    or current.lease.unresolved
                    or operation not in current.operations
                    or current.disconnect_requested
                    or current.pointer != snapshot.pointer
                    or current.binding != snapshot.binding
                    or tuple(
                        e
                        for e in current.effects
                        if e.record.payload["operation_id"] == operation_id
                    )
                    != tuple(
                        e
                        for e in snapshot.effects
                        if e.record.payload["operation_id"] == operation_id
                    )
                    or tuple(
                        v for v in current.validations if v.payload["operation_id"] == operation_id
                    )
                    != tuple(
                        v for v in snapshot.validations if v.payload["operation_id"] == operation_id
                    )
                ):
                    raise OAuthDiscoveryUnavailable
                owner.require_current()
                return work(store, scope, current)

    try:
        token = next(
            (
                e
                for e in snapshot.effects
                if e.record.payload["operation_id"] == operation_id
                and e.record.payload["capability_name"]
                in (
                    "connection.authorization.oauth.code.exchange",
                    "connection.authorization.oauth.token.refresh",
                )
            ),
            None,
        )
        published = snapshot.pointer is not None and any(
            v.payload["operation_id"] == operation_id
            and v.digest == snapshot.pointer["validation_fact_digest"]
            for v in snapshot.validations
        )
        if token is not None and token.state.dispatched and not published:
            return writer(
                lambda store, scope, current: store.record_exchange_failure(
                    scope=scope,
                    expected_operation=operation,
                    candidate=None,
                    diagnostic_code="refresh_outcome_unknown"
                    if operation.state.kind == "refresh"
                    else "exchange_outcome_unknown",
                    require_evidence=lambda *args: owner.require_current(),
                )
            )
        vault = OAuthCredentialVault()
        connection_id = operation.record.payload["connection_id"]
        for saved in snapshot.custody:
            if saved.record["operation_id"] != operation_id or saved.state.status in (
                "current",
                "proven_deleted",
            ):
                continue

            def current_entry(saved=saved):
                def check(store, scope, current):
                    found = next((c for c in current.custody if c.record == saved.record), None)
                    if found is None or found.state.status not in (
                        "reserved",
                        "written",
                        "deletion_pending",
                    ):
                        raise OAuthDiscoveryUnavailable
                    return found

                return writer(check)

            def require_current():
                current_entry()

            if saved.record["bundle_kind"] == "credential":
                # An unexpected existing candidate is never erased to manufacture no-effect evidence.
                vault.prove_absence(
                    connection_id=connection_id,
                    record=saved.record,
                    require_current=require_current,
                )

            def observe(successor, proof, saved=saved):
                def save(store, scope, current):
                    expected = next(c for c in current.custody if c.record == saved.record)

                    def evidence(candidate, status, digest, participant):
                        if (
                            candidate != expected
                            or status != successor
                            or digest != proof
                            or participant is not scope
                        ):
                            raise OAuthDiscoveryUnavailable

                    return observe_custody(
                        store,
                        scope=scope,
                        expected=expected,
                        successor=successor,
                        operation_id=operation_id,
                        evidence_digest=proof,
                        require_evidence=evidence,
                    )

                return writer(save)

            if current_entry().state.status != "deletion_pending":
                observe("deletion_pending", custody_intent_digest(saved.record, "deletion_pending"))
            proof = (
                vault.prove_absence(
                    connection_id=connection_id,
                    record=saved.record,
                    require_current=require_current,
                )
                if saved.record["bundle_kind"] == "credential"
                else vault.delete_inventory_coordinate(
                    connection_id=connection_id,
                    record=saved.record,
                    require_current=require_current,
                )
            )
            observe("proven_deleted", proof)

        if published:
            return writer(
                lambda store, scope, current: store.settle_published(
                    scope=scope, expected_operation=operation
                )
            )
        if operation.state.kind == "refresh":
            return writer(
                lambda store, scope, current: cancel_refresh(
                    store, scope=scope, expected_operation=operation
                )
            )
        return writer(
            lambda store, scope, current: store.cancel_before_exchange(
                scope=scope,
                expected_operation=operation,
                diagnostic_code="interrupted_before_exchange",
            )
        )
    except OAuthCredentialCustodyUnavailable:
        return writer(lambda store, scope, current: current)
    finally:
        owner.close()
