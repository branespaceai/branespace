"""Claim and settle one bound embedding with its parent-owned input facts."""

from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.governance.capabilities.invocations.prepared_checks import (
    _ProviderEntryObservation,
)
from branespace.kernel.domain.capabilities.provider_failures import provider_failure_code_or_default
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
)

from . import invocation_events
from .bindings import _ProfileScopedModelEmbeddingBindingCurrentness
from .bound_storage import embedding_storage_binding
from .bound_types import (
    _CLEAN_PARENT_REFUSAL,
    _NO_ENTRY_SEAL,
    _EmbeddingNoEntryProof,
    _terminal_metadata,
)


class _EmbeddingPreparationRequired(Exception):
    """A closed, untouched claim needs the ordinary callback-bearing preparation."""


@dataclass(frozen=True, slots=True, repr=False)
class _EmbeddingOperationInputs:
    """Inert host metadata and in-session validation, never plugin authority.

    ``inspect_parent`` validates the complete parent and exact child grant set.
    No callback here may run provider code or acquire another database session.
    The local callback checks the current provider-context lifetime only.
    An explicit parent phase binds its inspector only inside that fresh phase;
    the inert outer inputs cannot supply a permission decision on their own.
    """

    home: Path
    roots: tuple[Path, ...]
    runtime: PluginRuntimeLoadingResult
    binding_seal: _ProfileScopedModelEmbeddingBindingCurrentness
    inspect_parent: Callable[[object, object], str | None] | None
    inspect_local: Callable[[], str | None] | None = None
    parent_phase: Callable | None = None
    inspect_claim: Callable[[object, object], None] | None = None

    def inspect(self, session, scope):
        if self.inspect_local is not None:
            state = self.inspect_local()
            if state is not None:
                return state
        if not callable(self.inspect_parent):
            return "unavailable"
        state = self.inspect_parent(session, scope)
        if state is not None:
            return state
        # The same transaction validates provider metadata; a parent's sealed
        # binding alone never authorizes a changed publication or settings head.
        route = self.binding_seal._route
        observation = route._metadata_observation
        changes = session.preparation_changes.read(cursor=observation.cursor, scope=scope)
        observation.require_observed_current(changes, route)
        return None if self.inspect_local is None else self.inspect_local()


def parent_operation_inputs(*, home, roots, child, current, parent, mounted):
    """Adopt an explicit host parent phase after ordinary child resolution."""
    from .bound_storage import _EmbeddingParentRead

    if (
        mounted is None
        or type(parent) is not _EmbeddingParentRead
        or parent.before_read is not None
        or not callable(parent.acquire_writer)
        or type(current._binding_seal) is not _ProfileScopedModelEmbeddingBindingCurrentness
    ):
        return None
    if current._child is not child:
        return None
    return _sealed_parent_operation_inputs(
        home=home,
        roots=roots,
        child=child,
        runtime=current.runtime,
        binding_seal=current._binding_seal,
        parent=parent,
        mounted=mounted,
    )


def _sealed_parent_operation_inputs(
    *, home, roots, child, runtime, binding_seal, parent, mounted, inspect_claim=None
):
    """Adopt exact metadata already captured by this host parent, never its verdict."""
    from branespace.app.services.extensions.runtime.mounted.observations import (
        observe_runtime_publications,
    )

    from .bindings import _revalidate_profile_scoped_model_embedding_operation_binding
    from .bound_storage import _EmbeddingParentRead, _exact_grant_state
    from .bound_types import _CurrentEmbeddingChildState

    if (
        mounted is None
        or type(parent) is not _EmbeddingParentRead
        or parent.before_read is not None
        or not callable(parent.acquire_writer)
        or type(binding_seal) is not _ProfileScopedModelEmbeddingBindingCurrentness
        or binding_seal.binding != child.binding
    ):
        return None

    @contextmanager
    def phase(*, readonly):
        with parent.acquire() if readonly else parent.acquire_writer() as acquired:
            if readonly:
                session, state = acquired
                scope, inspect_parent = None, lambda: state
            else:
                session, scope, inspect_parent = acquired
            if not callable(inspect_parent):
                raise ValueError("Embedding parent phase has no inspector.")

            def inspect(selected, selected_scope):
                if selected is not session or selected_scope is not scope:
                    raise ValueError("Embedding parent phase changed its selected owner.")
                if (
                    binding_seal.binding != child.binding
                    or mounted.loading_result_for_host(app_home=home, source_roots=roots)
                    is not runtime
                ):
                    raise ValueError("Embedding input owner changed.")
                with observe_runtime_publications(
                    (binding_seal._route._publication,),
                    storage_session=session,
                    transaction_scope=scope,
                ) as observed:
                    _revalidate_profile_scoped_model_embedding_operation_binding(
                        plugin_source_roots=roots,
                        runtime_snapshot=runtime,
                        seal=binding_seal,
                        runtime_observation=observed,
                    )
                state = inspect_parent()
                if state is not None:
                    return state
                grant = _exact_grant_state(
                    app_home=home,
                    child=child,
                    runtime_snapshot=runtime,
                    _session=session,
                )
                return (
                    None
                    if grant is _CurrentEmbeddingChildState.READY
                    else "authority_denied"
                    if grant is _CurrentEmbeddingChildState.DENIED
                    else "unavailable"
                )

            yield session, scope, inspect

    return _EmbeddingOperationInputs(
        home,
        roots,
        runtime,
        binding_seal,
        None,
        parent_phase=phase,
        inspect_claim=inspect_claim,
    )


class _BoundEmbeddingOperation:
    def __init__(self, *, inputs, prepared, event_context, purpose):
        self.inputs, self.prepared = inputs, prepared
        self.context, self.purpose = event_context, purpose
        self.provider, self.history = embedding_storage_binding(inputs.home, inputs.runtime)
        self.state, self.failure, self.report = "prepared", None, None
        self.source_refusal_clean = self.dispatch_acknowledged = False
        self.entry = _ProviderEntryObservation(
            event_context.invocation_id, prepared.operation_binding_context
        )

    @contextmanager
    def _phase(self, *, readonly=False):
        if self.inputs.parent_phase is None:
            with (
                self.provider.phase_session(
                    readonly=readonly, expected_history=self.history
                ) as owner,
                owner.admitted_read() if readonly else owner.admitted_transaction() as result,
            ):
                yield result[0], None if readonly else result[1], self.inputs
            return
        with self.inputs.parent_phase(readonly=readonly) as (session, scope, inspect_parent):
            session.require_observed_history(self.history)
            if readonly:
                if scope is not None:
                    raise ValueError("Embedding parent read acquired a writer.")
                session.require_coherent_read()
            else:
                session.require_participants(scope)
            if not callable(inspect_parent):
                raise ValueError("Embedding parent phase has no inspector.")
            yield (
                session,
                scope,
                replace(
                    self.inputs,
                    inspect_parent=inspect_parent,
                    parent_phase=None,
                ),
            )

    def claim(self):
        """Acknowledge current admission and started before dispatch bookkeeping."""
        if self.state != "prepared":
            return "unavailable"
        self.state = "claiming"
        try:
            preparation_required = False
            with self._phase() as (session, scope, inputs):
                checkpoint = session.transactions.phase_checkpoint(scope)
                if inputs.inspect_claim is not None:
                    try:
                        inputs.inspect_claim(session, scope)
                    except _EmbeddingPreparationRequired:
                        session.transactions.require_phase_unchanged(scope, checkpoint)
                        preparation_required = True
                if not preparation_required:
                    state = inputs.inspect(session, scope)
                    session.transactions.require_phase_unchanged(scope, checkpoint)
                    if state is not None:
                        state = "unavailable" if state is _CLEAN_PARENT_REFUSAL else state
                        self.state, self.failure = "rejected", state
                        return state
                    report = invocation_events.capture_operational_failure(
                        self.prepared,
                        self.purpose,
                        storage_session=session,
                    )
                    session.transactions.require_phase_unchanged(scope, checkpoint)
                    invocation_events.record_model_embedding_started_event(
                        app_home=self.inputs.home,
                        context=self.context,
                        runtime_snapshot=self.inputs.runtime,
                        storage_session=session,
                        transaction_scope=scope,
                    )
            _require_clean(session)
            if preparation_required:
                self.state = "unprepared"
                return "unavailable"
            self.report, self.state = report, "claimed"
            return None
        except TransactionOutcomeUnknownError, TransactionCommittedCleanupError:
            self.state, self.failure = "failed", "outcome_unknown"
        except Exception as error:
            from .bound_invocations import _report_preflight_failure

            _report_preflight_failure("owned_embedding_claim", error=error)
            self.state, self.failure = "failed", "unavailable"
        return "unavailable"

    def current_for_callback(self):
        """A later credential/effect callback is a new authority boundary."""
        self.source_refusal_clean = False
        if self.state != "claimed":
            return False
        try:
            with self._phase(readonly=True) as (session, _, inputs):
                state = inputs.inspect(session, None)
            _require_clean(session)
            self.source_refusal_clean = state is _CLEAN_PARENT_REFUSAL
            return state is None
        except Exception:
            return False

    def settle(self, *, state, trace_state, provider_failure_code):
        from .bound_invocations import _attempt_generic_trace

        if self.state != "claimed":
            raise ValueError("Embedding claim is unavailable.")
        self.state = "settling"
        with self._settlement_phase() as (session, scope, inputs):
            # Revocation withholds vectors, but does not erase an already
            # dispatched effect's actual outcome or authorize another attempt.
            checkpoint = session.transactions.phase_checkpoint(scope)
            try:
                release_state = inputs.inspect(session, scope)
            except Exception:
                release_state = "unavailable"
            session.transactions.require_phase_unchanged(scope, checkpoint)
            invocation_events.record_model_embedding_terminal_event(
                app_home=self.inputs.home,
                context=self.context,
                runtime_snapshot=self.inputs.runtime,
                storage_session=session,
                transaction_scope=scope,
                **_terminal_metadata(state),
            )
            _attempt_generic_trace(
                prepared=self.prepared,
                state=trace_state,
                provider_failure_code=provider_failure_code,
                storage_session=session,
                transaction_scope=scope,
            )
        _require_clean(session)
        self.state = "settled"
        return release_state

    @contextmanager
    def _settlement_phase(self):
        # A proved admission refusal made no local write and did not enter this
        # body. Retry only this terminal writer once, retaining the same model
        # result; provider execution is outside this scope and is never replayed.
        # A fresh phase rechecks release authority. Body, commit and cleanup
        # failures cannot take this path, even if they carry the busy marker.
        for attempt in range(2):
            entered = False
            try:
                with self._phase() as values:
                    entered = True
                    yield values
                return
            except TransactionAdmissionBusy as error:
                if entered or type(error) is not TransactionAdmissionBusy or attempt:
                    raise


def _require_clean(session):
    receipt = getattr(session, "_fact_cleanup_receipt", None)
    if receipt is None or receipt.confirmed is not True:
        raise TransactionOutcomeUnknownError("Embedding storage cleanup is unconfirmed.")


def invoke_owned_embedding(
    *,
    inputs,
    home,
    roots,
    child,
    text_inputs,
    material_inputs,
    command_origin,
    vault,
    before_provider_dispatch,
    mounted_runtime,
):
    from branespace.app.services.governance.capabilities.invocations.queries import (
        _invoke_typed_model_embedding_provider,
    )

    from .bound_invocations import (
        _bound_result,
        _event_context,
        _host_authored_request,
        _prepared_child_invocation,
        _report_preflight_failure,
        _validated_provider_response,
    )

    try:
        if (
            type(inputs) is not _EmbeddingOperationInputs
            or inputs.home != home
            or inputs.roots != roots
            or type(inputs.binding_seal) is not _ProfileScopedModelEmbeddingBindingCurrentness
            or inputs.binding_seal.binding != child.binding
            or mounted_runtime is None
            or mounted_runtime.loading_result_for_host(app_home=home, source_roots=roots)
            is not inputs.runtime
        ):
            raise ValueError("Embedding parent inputs changed.")
    except Exception as error:
        _report_preflight_failure("owned_embedding_inputs", error=error)
        return _bound_result("unavailable")
    try:
        request = _host_authored_request(
            child=child,
            text_inputs=text_inputs,
            material_inputs=material_inputs,
        )
    except Exception:
        return _bound_result("request_invalid")
    try:
        prepared = _prepared_child_invocation(
            app_home=home,
            plugin_source_roots=roots,
            runtime=inputs.runtime,
            child=child,
            request=request,
            command_origin=command_origin,
            vault=vault,
        )
        operation = _BoundEmbeddingOperation(
            inputs=inputs,
            prepared=prepared,
            purpose=request.purpose,
            event_context=_event_context(request_envelope=prepared.request_envelope, child=child),
        )
    except Exception as error:
        _report_preflight_failure("owned_embedding_preparation", error=error)
        return _bound_result("unavailable")

    def claim_dispatch():
        state = operation.claim()
        if state is not None or before_provider_dispatch is None:
            return state
        state = before_provider_dispatch()
        if state is not None:
            return state
        operation.dispatch_acknowledged = True
        return None if operation.current_for_callback() else "authority_denied"

    try:
        result = _invoke_typed_model_embedding_provider(
            prepared,
            expected_command_origin=command_origin,
            operation_authority_guard=operation.current_for_callback,
            claim_dispatch=claim_dispatch,
            _entry_observation=operation.entry,
        )
        if operation.state == "unprepared":
            return NotImplemented
        if operation.state != "claimed":
            return _bound_result(operation.failure or "unavailable")
        state, response, trace_state = _validated_provider_response(
            result=result,
            request=request,
            child=child,
        )
        code = (
            provider_failure_code_or_default(result.provider_error_reason)
            if state in {"provider_failed", "outcome_unknown"}
            else None
        )
    except Exception:
        if operation.state != "claimed":
            return _bound_result(operation.failure or "unavailable")
        state, response, trace_state, code = "outcome_unknown", None, "outcome_unknown", None
    proven_no_entry = not operation.entry.entered and (
        operation.entry.refused or operation.entry.failed
    )
    if proven_no_entry and state == "provider_failed":
        state, trace_state, code = "unavailable", "unavailable", None
    try:
        release = operation.settle(state=state, trace_state=trace_state, provider_failure_code=code)
    except (TransactionOutcomeUnknownError, TransactionCommittedCleanupError) as error:
        _report_preflight_failure("owned_embedding_settlement", error=error)
        operation.report("outcome_unknown", code)
        return _bound_result("outcome_unknown")
    except Exception as error:
        _report_preflight_failure("owned_embedding_settlement", error=error)
        failed_state = (
            "unavailable" if (state == "unavailable" or proven_no_entry) else "outcome_unknown"
        )
        failed_code = None if failed_state == "unavailable" else code
        operation.report(failed_state, failed_code)
        return _bound_result(failed_state)
    operation.report(state, code)
    if (
        state == "unavailable"
        and operation.dispatch_acknowledged
        and operation.source_refusal_clean
        and operation.entry.confirmed_no_entry
        and operation.state == "settled"
    ):
        return _bound_result(
            "unavailable",
            no_entry=_EmbeddingNoEntryProof(
                operation.context.invocation_id,
                child.binding.digest,
                operation.history,
                _NO_ENTRY_SEAL,
            ),
        )
    if release is not None and state != "outcome_unknown":
        return _bound_result(release if release == "authority_denied" else "unavailable")
    return _bound_result(state, response=response)
