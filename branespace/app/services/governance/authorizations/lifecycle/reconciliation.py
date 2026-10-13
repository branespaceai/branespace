"""Local completion of an already validated publication; never repeat token exchange."""

from contextlib import closing

from branespace.app.runtime.oauth.writer_owner import OAuthWriterBusy, OAuthWriterOwner
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.governance.authorizations.ceremony.callback import (
    _inspection_only,
    resume_saved_attempt,
    saved_source,
)
from branespace.app.services.governance.authorizations.ceremony.discovery import (
    OAuthDiscoveryOutcomeUnknown,
    OAuthDiscoveryUnavailable,
)
from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialCustodyUnavailable,
    OAuthCredentialVault,
)
from branespace.app.services.governance.authorizations.lifecycle.disconnect import (
    OAuthDisconnectOutcomeUnknown,
)
from branespace.app.services.governance.authorizations.lifecycle.refresh import (
    OAuthRefreshOutcomeUnknown,
    resume_refresh_attempt,
)
from branespace.app.services.governance.connections.lifecycle.storage import connection_storage
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    OAuthCredentialBundleMetadata,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.custody_events import (
    custody_intent_digest,
)


class OAuthReconciliationOutcomeUnknown(OAuthDiscoveryOutcomeUnknown):
    def __init__(self, operation_id):
        RuntimeError.__init__(self, "oauth_reconciliation_outcome_unknown")
        self.operation_id = operation_id


def reconcile_oauth_operation(
    *, home, plugin_source_roots, mounted_runtime, core_port, operation_id, storage_provider
):
    """A settled observation is read-only. An interrupted eligible writer may finish locally."""
    if type(mounted_runtime) is not MountedPluginRuntime:
        raise OAuthDiscoveryUnavailable
    provider = connection_storage(storage_provider)
    attempt = material = None
    with mounted_runtime.open_operation_scope() as runtime_scope:
        try:

            def locate():
                with provider.session(readonly=True) as storage, storage.read_snapshot():
                    store = storage.authorization_ceremony_store(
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
                        saved_source(
                            storage.registration_selection_store(
                                require_choice_current=_inspection_only
                            ),
                            approval,
                        ),
                    )

            snapshot, eligible = runtime_scope._run_while_active(locate)
            if eligible is None:
                return _close_local_operation(home, snapshot, operation_id, provider)
            validation, pending, approval, source = eligible
            context = dict(
                home=home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
                runtime_scope=runtime_scope,
                snapshot=snapshot,
                storage_provider=provider,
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
                    store.require_current_parents(
                        scope=scope, expected_operation=operation, approval=observed_approval
                    )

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
        except (
            TransactionOutcomeUnknownError,
            OAuthDisconnectOutcomeUnknown,
            OAuthRefreshOutcomeUnknown,
            OAuthDiscoveryOutcomeUnknown,
        ):
            raise OAuthReconciliationOutcomeUnknown(operation_id) from None
        except Exception:
            if attempt is not None and attempt._uncertain:
                raise OAuthReconciliationOutcomeUnknown(operation_id) from None
            raise OAuthDiscoveryUnavailable from None
        finally:
            if material is not None:
                material.close()
            if attempt is not None:
                attempt.close()


def _close_local_operation(home, snapshot, operation_id, provider):
    """Close an abandoned local owner from dispatch evidence, never from elapsed time."""
    operation = next(
        o for o in snapshot.operations if o.record.payload["operation_id"] == operation_id
    )
    if snapshot.lease.operation_id != operation_id or operation.state.stage == "settled":
        return snapshot
    if snapshot.disconnect_requested:
        from branespace.app.services.governance.authorizations.lifecycle.disconnect import (
            disconnect_oauth_authorization,
        )

        return disconnect_oauth_authorization(
            home=home,
            connection_id=operation.record.payload["connection_id"],
            storage_provider=provider,
        )
    try:
        owner = OAuthWriterOwner(
            home=resolve_home(home), authorization_id=snapshot.authorization_id
        )
    except OAuthWriterBusy:
        return snapshot

    def write(work):
        owner.require_current()
        with provider.session() as storage:
            store = storage.authorization_ceremony_store(
                require_parents_current=_inspection_only,
                require_presenter_decision=_inspection_only,
                require_coordinator_start=_inspection_only,
            )
            with storage.transaction() as scope, store.coherent_reads(scope):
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

    uncertain = False

    def writer(work):
        nonlocal uncertain
        if uncertain:
            raise OAuthReconciliationOutcomeUnknown(operation_id)
        try:
            return write(work)
        except TransactionOutcomeUnknownError:
            # A vault callback may redact this exception. Retain the stop fence
            # so its caller cannot continue through an ordinary custody failure.
            uncertain = True
            raise OAuthReconciliationOutcomeUnknown(operation_id) from None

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

                    return store.observe_custody(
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
                lambda store, scope, current: store.cancel_refresh(
                    scope=scope, expected_operation=operation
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


class OAuthToolCustodyRecoveryOutcomeUnknown(RuntimeError):
    """A closure publication/readback is unconfirmed; inspect without repeating work."""

    def __init__(self, invocation_id):
        super().__init__("oauth_tool_custody_recovery_outcome_unknown")
        self.invocation_id = invocation_id


def reconcile_stopped_tool_credential_use(
    *,
    home,
    invocation_id,
    owner_pid,
    core_port,
    node_will_remain_stopped,
    wait_seconds=180,
    owner_captured=None,
    storage_provider,
):
    """Close only proved local use, through one captured provider and history.

    The supported macOS witness captures a live recorded owner which holds the
    existing home runtime guard. The guard must predate the dispatch. Termination
    evidence and exclusive home custody then intersect the selected closure write;
    they never settle or retry the remote effect.
    """
    from branespace.app.runtime.oauth.writer_owner import _StoppedToolOwnerWitness
    from branespace.bootstrap.storage.runtime import (
        personal_storage_maintenance,
        personal_storage_runtime,
        require_storage_maintenance,
    )
    from branespace.kernel.domain.tools.agent.values.primitives import (
        require_correlation_id,
        tool_timestamp,
    )

    require_correlation_id(invocation_id)
    if node_will_remain_stopped is not True:
        raise OAuthDiscoveryUnavailable
    home = resolve_home(home)
    provider = connection_storage(storage_provider)
    # The read/capture path participates in normal runtime custody. Release it
    # before waiting so recovery cannot itself prevent exclusive maintenance.
    with personal_storage_runtime(home, require_existing=True):
        with provider.session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.current()
            existing = storage.tool_invocations.inspect_credential_custody_closure(
                invocation_id, required=False
            )
            if existing is not None:
                return _closed_tool_use(invocation_id, already_closed=True)
            before = _tool_recovery_inputs(storage, invocation_id)
        record, authorization, binding = before
        witness = _StoppedToolOwnerWitness(
            home=home,
            owner_pid=owner_pid,
            core_port=core_port,
            runtime_generation=binding["host_generation_id"],
            dispatched_at=record.dispatch["dispatched_at"],
        )
        birth_micros = witness.birth[2] * 1_000_000 + witness.birth[3]
        if birth_micros > int(
            tool_timestamp(record.dispatch["dispatched_at"]).timestamp() * 1_000_000
        ):
            raise OAuthDiscoveryUnavailable
        if owner_captured is not None:
            owner_captured()
    witness.wait_until_stopped(wait_seconds)
    with (
        personal_storage_maintenance(home, require_existing=True) as custody,
        closing(
            OAuthWriterOwner(home=home, authorization_id=authorization.authorization_id)
        ) as owner,
        provider.session() as storage,
    ):

        def proof(actual):
            if actual != record:
                raise OAuthDiscoveryUnavailable
            require_storage_maintenance(custody, home)
            owner.require_current()
            witness.require_stopped()

        try:
            with storage.transaction() as scope:
                storage.require_participants(scope)
                storage.history.require_current(history, scope=scope)
                if _tool_recovery_inputs(storage, invocation_id) != before:
                    raise OAuthDiscoveryUnavailable
                proof(record)
                receipt = storage.tool_invocations.close_credential_custody(
                    scope=scope,
                    expected=record,
                    closure_method="owner_reconciled",
                    require_evidence=proof,
                )
                proof(record)
                storage.require_participants(scope)
                storage.history.require_current(history, scope=scope)
        except TransactionOutcomeUnknownError:
            raise OAuthToolCustodyRecoveryOutcomeUnknown(invocation_id) from None
        try:
            with storage.read_snapshot():
                storage.history.require_current(history)
                if (
                    storage.tool_invocations.inspect_credential_custody_closure(invocation_id)
                    != receipt
                ):
                    raise OAuthDiscoveryUnavailable
        except Exception:
            raise OAuthToolCustodyRecoveryOutcomeUnknown(invocation_id) from None
    return _closed_tool_use(invocation_id, already_closed=False)


def _closed_tool_use(invocation_id, *, already_closed):
    return {
        "invocation_id": invocation_id,
        "credential_use_closed": True,
        "already_closed": already_closed,
        "remote_outcome": "outcome_unknown",
    }


def _tool_recovery_inputs(storage, invocation_id):
    storage.require_coherent_read()
    record = storage.tool_invocations.get(invocation_id)
    if record is None or record.dispatch is None or record.settlement is not None:
        raise OAuthDiscoveryUnavailable
    approval = record.reservation.payload["approved_record"]
    turn_rows = storage.function_tool_turns.for_run(
        job_id=approval["job_id"], run_id=approval["run_id"]
    )
    if turn_rows is not None and (
        turn_rows.turn.reason_code == "credential_reflection_blocked"
        or any(
            event.payload.get("reason_code") == "credential_reflection_blocked"
            for event in turn_rows.lifecycle
        )
    ):
        # A host guard may have failed to publish its recipient invalidation.
        # Ordinary owner recovery cannot discard that separately known fence.
        raise OAuthDiscoveryUnavailable
    if (
        approval["source_class"] != "remote_mcp"
        or approval["authentication_class"] != "oauth_bearer"
    ):
        raise OAuthDiscoveryUnavailable
    binding = _tool_job_binding(storage, approval)
    store = storage.authorization_ceremony_store(
        require_parents_current=_inspection_only,
        require_presenter_decision=_inspection_only,
        require_coordinator_start=_inspection_only,
    )
    authorization = store.get_for_binding_digest(approval["authorization_binding_digest"])
    if (
        authorization is None
        or authorization.pointer is None
        or authorization.disconnect_requested
        or authorization.lease.operation_id is not None
        or authorization.lease.unresolved
        or authorization.pointer["bundle_revision"]
        != record.reservation.payload["oauth_fences"]["credential_revision"]
    ):
        raise OAuthDiscoveryUnavailable
    return record, authorization, binding


def _tool_job_binding(storage, approval):
    from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
        validate_recorded_sequential_agent_run_job_metadata,
    )
    from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
        SEQUENTIAL_AGENT_RUN_JOB_TYPE,
    )
    from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
    from branespace.kernel.domain.extensions.runtime import (
        JOB_CREATED_EVENT_TYPE,
        RUN_CREATED_EVENT_TYPE,
        RUNTIME_EVENT_SOURCE,
    )

    runtime = storage.runtime
    job, run = runtime.get_job(approval["job_id"]), runtime.get_run(approval["run_id"])
    if (
        job is None
        or run is None
        or job.job_type != SEQUENTIAL_AGENT_RUN_JOB_TYPE
        or run.job_id != job.id
    ):
        raise OAuthDiscoveryUnavailable
    metadata = validate_recorded_sequential_agent_run_job_metadata(job.payload)
    if metadata["execution_profile"] != approval["execution_profile"]:
        raise OAuthDiscoveryUnavailable
    history = storage.events.list_events_for_job_or_run(job_id=job.id, run_id=run.id)
    expected = {
        JOB_CREATED_EVENT_TYPE: {
            "job_id": job.id,
            "job_type": job.job_type,
            "state": "queued",
            "payload": metadata,
        },
        RUN_CREATED_EVENT_TYPE: {"job_id": job.id, "run_id": run.id, "state": "queued"},
    }
    roots = tuple(event for event in history if event.event_type in expected)
    if len(roots) != 2 or tuple(event.event_type for event in roots) != tuple(expected):
        raise OAuthDiscoveryUnavailable
    actors = {
        JOB_CREATED_EVENT_TYPE: metadata["initiator"]["actor_id"],
        RUN_CREATED_EVENT_TYPE: metadata["agent_provider_plugin_id"],
    }
    for event in roots:
        if (
            event.source != RUNTIME_EVENT_SOURCE
            or event.actor_id != actors[event.event_type]
            or canonical_json_bytes(event.payload)
            != canonical_json_bytes(expected[event.event_type])
        ):
            raise OAuthDiscoveryUnavailable
    return metadata["binding"]
