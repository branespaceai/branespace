"""Claim and settle one bound embedding with its parent-owned input facts."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.kernel.domain.capabilities.provider_failures import provider_failure_code_or_default
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
)

from . import invocation_events
from .bindings import _ProfileScopedModelEmbeddingBindingCurrentness
from .bound_storage import embedding_storage_binding
from .bound_types import _terminal_metadata


@dataclass(frozen=True, slots=True, repr=False)
class _EmbeddingOperationInputs:
    """Inert host metadata and in-session validation, never plugin authority.

    ``inspect_parent`` validates the complete parent and exact child grant set.
    No callback here may run provider code or acquire another database session.
    The local callback checks the current provider-context lifetime only.
    """

    home: Path
    roots: tuple[Path, ...]
    runtime: PluginRuntimeLoadingResult
    binding_seal: _ProfileScopedModelEmbeddingBindingCurrentness
    inspect_parent: Callable[[object, object], str | None]
    inspect_local: Callable[[], str | None] | None = None

    def inspect(self, session, scope):
        if self.inspect_local is not None:
            state = self.inspect_local()
            if state is not None:
                return state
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


class _BoundEmbeddingOperation:
    def __init__(self, *, inputs, prepared, event_context, purpose):
        self.inputs, self.prepared = inputs, prepared
        self.context, self.purpose = event_context, purpose
        self.provider, self.history = embedding_storage_binding(inputs.home, inputs.runtime)
        self.state, self.failure, self.report = "prepared", None, None

    def claim(self):
        """The sole dispatch admission, after any host dispatch preparation."""
        if self.state != "prepared":
            return "unavailable"
        self.state = "claiming"
        try:
            with (
                self.inputs.binding_seal._route._publication._currentness_read_scope(),
                self.provider.phase_session(expected_history=self.history) as owner,
                owner.admitted_transaction() as (session, scope, _),
            ):
                checkpoint = session.transactions.phase_checkpoint(scope)
                state = self.inputs.inspect(session, scope)
                session.transactions.require_phase_unchanged(scope, checkpoint)
                if state is not None:
                    self.state, self.failure = "rejected", state
                    return state
                report = invocation_events.capture_operational_failure(
                    self.prepared, self.purpose, storage_session=session,
                )
                session.transactions.require_phase_unchanged(scope, checkpoint)
                invocation_events.record_model_embedding_started_event(
                    app_home=self.inputs.home, context=self.context,
                    runtime_snapshot=self.inputs.runtime,
                    storage_session=session, transaction_scope=scope,
                )
            _require_clean(session)
            self.report, self.state = report, "claimed"
            return None
        except (TransactionOutcomeUnknownError, TransactionCommittedCleanupError):
            self.state, self.failure = "failed", "outcome_unknown"
        except Exception as error:
            from .bound_invocations import _report_preflight_failure

            _report_preflight_failure("owned_embedding_claim", error=error)
            self.state, self.failure = "failed", "unavailable"
        return "unavailable"

    def current_for_callback(self):
        """A later credential/effect callback is a new authority boundary."""
        if self.state != "claimed":
            return False
        try:
            with (
                self.inputs.binding_seal._route._publication._currentness_read_scope(),
                self.provider.phase_session(readonly=True, expected_history=self.history) as owner,
                owner.admitted_read() as (session, _),
            ):
                state = self.inputs.inspect(session, None)
            _require_clean(session)
            return state is None
        except Exception:
            return False

    def settle(self, *, state, trace_state, provider_failure_code):
        from .bound_invocations import _attempt_generic_trace

        if self.state != "claimed":
            raise ValueError("Embedding claim is unavailable.")
        self.state = "settling"
        with (
            self.inputs.binding_seal._route._publication._currentness_read_scope(),
            self.provider.phase_session(expected_history=self.history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            # Revocation withholds vectors, but does not erase an already
            # dispatched effect's actual outcome or authorize another attempt.
            checkpoint = session.transactions.phase_checkpoint(scope)
            try:
                release_state = self.inputs.inspect(session, scope)
            except Exception:
                release_state = "unavailable"
            session.transactions.require_phase_unchanged(scope, checkpoint)
            invocation_events.record_model_embedding_terminal_event(
                app_home=self.inputs.home, context=self.context,
                runtime_snapshot=self.inputs.runtime,
                storage_session=session, transaction_scope=scope,
                **_terminal_metadata(state),
            )
            _attempt_generic_trace(
                prepared=self.prepared, state=trace_state,
                provider_failure_code=provider_failure_code,
                storage_session=session, transaction_scope=scope,
            )
        _require_clean(session)
        self.state = "settled"
        return release_state


def _require_clean(session):
    receipt = getattr(session, "_fact_cleanup_receipt", None)
    if receipt is None or receipt.confirmed is not True:
        raise TransactionOutcomeUnknownError("Embedding storage cleanup is unconfirmed.")


def invoke_owned_embedding(*, inputs, home, roots, child, text_inputs, material_inputs,
                           command_origin, vault, before_provider_dispatch, mounted_runtime):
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
        if (type(inputs) is not _EmbeddingOperationInputs or inputs.home != home
                or inputs.roots != roots
                or type(inputs.binding_seal) is not _ProfileScopedModelEmbeddingBindingCurrentness
                or inputs.binding_seal.binding != child.binding
                or mounted_runtime is None
                or mounted_runtime.loading_result_for_host(app_home=home, source_roots=roots)
                is not inputs.runtime):
            raise ValueError("Embedding parent inputs changed.")
    except Exception as error:
        _report_preflight_failure("owned_embedding_inputs", error=error)
        return _bound_result("unavailable")
    try:
        request = _host_authored_request(
            child=child, text_inputs=text_inputs, material_inputs=material_inputs,
        )
    except Exception:
        return _bound_result("request_invalid")
    try:
        prepared = _prepared_child_invocation(
            app_home=home, plugin_source_roots=roots, runtime=inputs.runtime,
            child=child, request=request, command_origin=command_origin, vault=vault,
        )
        operation = _BoundEmbeddingOperation(
            inputs=inputs, prepared=prepared, purpose=request.purpose,
            event_context=_event_context(request_envelope=prepared.request_envelope, child=child),
        )
    except Exception as error:
        _report_preflight_failure("owned_embedding_preparation", error=error)
        return _bound_result("unavailable")
    try:
        result = _invoke_typed_model_embedding_provider(
            prepared, expected_command_origin=command_origin,
            operation_authority_guard=operation.current_for_callback,
            before_provider_dispatch=before_provider_dispatch,
            claim_dispatch=operation.claim,
        )
        if operation.state != "claimed":
            return _bound_result(operation.failure or "unavailable")
        state, response, trace_state = _validated_provider_response(
            result=result, request=request, child=child,
        )
        code = (provider_failure_code_or_default(result.provider_error_reason)
                if state in {"provider_failed", "provider_outcome_unknown"} else None)
    except Exception:
        if operation.state != "claimed":
            return _bound_result(operation.failure or "unavailable")
        state, response, trace_state, code = "outcome_unknown", None, "outcome_unknown", None
    try:
        release = operation.settle(state=state, trace_state=trace_state, provider_failure_code=code)
    except Exception as error:
        _report_preflight_failure("owned_embedding_settlement", error=error)
        operation.report("outcome_unknown", code)
        return _bound_result("outcome_unknown")
    operation.report(state, code)
    if release is not None and state != "outcome_unknown":
        return _bound_result(release if release == "authority_denied" else "unavailable")
    return _bound_result(state, response=response)
