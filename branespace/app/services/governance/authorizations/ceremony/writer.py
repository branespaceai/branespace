"""One selected storage session owns every journal and source participant in a writer."""

import time
from contextlib import nullcontext

from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OAuthOperationSnapshot,
)

from .browser_admission import OAuthCeremonyEffectAdmission
from .metadata_admission import OAuthMetadataEffectAdmission
from .phase import discovery_storage, source_selectors
from .review import require_saved_ceremony_inputs
from .sources import inspect_oauth_discovery_source


def require_discovery_parents(attempt, operation, approval, inputs):
    from .discovery import OAuthDiscoveryUnavailable

    if attempt._saved_approval is not None:
        if operation != attempt._operation or approval != attempt._saved_approval:
            raise OAuthDiscoveryUnavailable
        require_saved_ceremony_inputs(
            inputs=inputs, operation=operation, approval=approval, pending=attempt._pending
        )
        return
    if attempt._review is None:
        raise OAuthDiscoveryUnavailable
    review = (
        attempt._review
        if approval.payload["phase"] == "metadata_discovery"
        else attempt._ceremony_review
    )
    if review is None:
        raise OAuthDiscoveryUnavailable
    review.require_records(operation, approval)
    if inputs != attempt._review.options.inputs:
        raise OAuthDiscoveryUnavailable


def discovery_effect_admission(attempt, parents, *, live=True):
    from .discovery import OAuthDiscoveryUnavailable

    def effect_current(invocation, operation, approval, lease, scope):
        parents(operation.record, approval, scope)
        attempt._require_discovery_budget()
        if invocation != attempt._invocation or lease.operation_id != attempt.operation_id:
            raise OAuthDiscoveryUnavailable
        if invocation.payload["authority_scope"]["metadata_role"] == "authorization_server":
            attempt._require_resource_document()
            if attempt._candidates is None:
                raise OAuthDiscoveryUnavailable
            attempt._candidates.require_invocation(invocation)

    def ceremony_current(invocation, operation, approval, pending, lease, scope):
        parents(operation.record, approval, scope)
        if (
            pending != attempt._pending
            or invocation != attempt._invocation
            or lease.operation_id != attempt.operation_id
            or attempt._effect_monotonic_end is None
            or time.monotonic() >= attempt._effect_monotonic_end
        ):
            raise OAuthDiscoveryUnavailable

    admission = None
    if live:
        admission = (
            OAuthMetadataEffectAdmission(attempt._runtime, require_parents_current=effect_current)
            if attempt._pending is None
            else OAuthCeremonyEffectAdmission(
                attempt._runtime,
                kind=attempt._effect_kind,
                pending=attempt._pending,
                require_parents_current=ceremony_current,
            )
        )
    return admission, effect_current


def write_discovery_attempt(self, work, *, live=True):
    return _run_discovery_attempt(self, work, live=live, readonly=False)


def read_discovery_attempt(self, work, *, live=True):
    """Fresh pre-effect checks have no writer scope and cannot mutate the journal."""
    return _run_discovery_attempt(self, work, live=live, readonly=True)


def _run_discovery_attempt(self, work, *, live, readonly):
    from .discovery import OAuthDiscoveryOutcomeUnknown, OAuthDiscoveryUnavailable

    if live and self._decision is None:
        # Resolve the presenter before the runtime/storage gates. The proof
        # verifier holds its own lock only during the exact decision CAS.
        self._require_presenter_current()

    def execute():
        if self._operation is not None:
            if self._owner is None:
                raise OAuthDiscoveryUnavailable
            self._owner.require_current()
        if live:
            if self._closed or self._uncertain:
                raise OAuthDiscoveryUnavailable
            _revalidate_exact_provider_runtime_route(
                runtime_snapshot=self._runtime, seal=self._route
            )
        with discovery_storage(self, readonly=readonly, live=live) as (
            storage,
            scope,
            source_facts,
            source_inputs,
        ):

            def require_participant(participant_scope):
                if participant_scope is not scope:
                    raise OAuthDiscoveryUnavailable
                if readonly:
                    storage.require_coherent_read()
                else:
                    storage.require_active(participant_scope)

            def resolve():
                require_participant(scope)
                current_inputs = None
                if source_facts is not None:
                    current_inputs = source_facts.inputs
                elif (selectors := source_selectors(self)) is not None:
                    current_inputs = store.get_current_source_inputs(**selectors)
                return inspect_oauth_discovery_source(
                    storage_session=storage,
                    home=self._home,
                    plugin_source_roots=self._roots,
                    runtime=self._mounted.loading_result_for_host(
                        app_home=self._home, source_roots=self._roots
                    ),
                    source_id=self._source_id,
                    revision=self._revision,
                    callback_uri=self._callback,
                    connection_id=self._connection_id,
                    consumer_class=self._consumer_class,
                    _source_inputs=source_inputs,
                    _current_inputs=current_inputs,
                    _activation_facts=None if source_facts is None else source_facts.activations,
                )

            def parents(operation, approval, participant_scope):
                require_participant(participant_scope)
                require_discovery_parents(self, operation, approval, resolve())

            def decision(before, after, participant_scope):
                storage.require_active(participant_scope)
                if self._decision != (before, after):
                    raise OAuthDiscoveryUnavailable

            def start(operation, approval, participant_scope):
                storage.require_active(participant_scope)
                if self._consume_expected != approval or operation != self._operation:
                    raise OAuthDiscoveryUnavailable
                if approval.payload["phase"] == "browser_ceremony":
                    current, active, _ = self._current(store)
                    next_operation = OAuthOperationSnapshot(
                        active.record,
                        active.state.advance(expected=active.state, successor="pending_callback"),
                    )
                    admission.require_current(
                        self._invocation,
                        next_operation,
                        approval.transition(expected=approval, successor="consumed"),
                        current.lease,
                        participant_scope,
                    )

            def result(invocation, trace, participant_scope):
                storage.require_active(participant_scope)
                if self._validated_result != (
                    invocation.digest,
                    trace["private_result_commitment_digest"],
                ):
                    raise OAuthDiscoveryUnavailable

            store = storage.authorization_ceremony_store(
                require_parents_current=parents,
                require_presenter_decision=decision,
                require_coordinator_start=start,
            )
            admission, effect_current = discovery_effect_admission(self, parents, live=live)
            effects = store.metadata_effects(
                require_effect_current=admission.require_current if live else effect_current,
                require_result=result,
            )
            with (
                store.observe_source_facts(source_facts)
                if source_facts is not None
                else nullcontext(),
                nullcontext() if readonly else store.coherent_reads(scope),
            ):
                return work(store, effects, admission, scope, resolve)

    try:
        return self._runtime_scope._run_while_active(execute) if live else execute()
    except TransactionOutcomeUnknownError:
        self._uncertain = True
        raise OAuthDiscoveryOutcomeUnknown(self.operation_id) from None
