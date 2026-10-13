"""One selected storage session owns every journal and source participant in a writer."""

import time

from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OAuthOperationSnapshot,
)

from .browser_admission import OAuthCeremonyEffectAdmission
from .metadata_admission import OAuthMetadataEffectAdmission
from .review import require_saved_ceremony_inputs
from .sources import resolve_oauth_discovery_source


def write_discovery_attempt(self, work, *, live=True):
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
        with self._provider.session() as storage:

            def resolve():
                return resolve_oauth_discovery_source(
                    storage_session=storage,
                    scope=scope,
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
                )

            def parents(operation, approval, participant_scope):
                storage.require_active(participant_scope)
                if participant_scope is not scope:
                    raise OAuthDiscoveryUnavailable
                if self._saved_approval is not None:
                    if operation != self._operation or approval != self._saved_approval:
                        raise OAuthDiscoveryUnavailable
                    require_saved_ceremony_inputs(
                        inputs=resolve(),
                        operation=operation,
                        approval=approval,
                        pending=self._pending,
                    )
                    return
                if self._review is None:
                    raise OAuthDiscoveryUnavailable
                review = (
                    self._review
                    if approval.payload["phase"] == "metadata_discovery"
                    else self._ceremony_review
                )
                if review is None:
                    raise OAuthDiscoveryUnavailable
                review.require_records(operation, approval)
                if resolve() != self._review.options.inputs:
                    raise OAuthDiscoveryUnavailable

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

            def effect_current(invocation, operation, approval, lease, participant_scope):
                parents(operation.record, approval, participant_scope)
                self._require_discovery_budget()
                if invocation != self._invocation or lease.operation_id != self.operation_id:
                    raise OAuthDiscoveryUnavailable
                if invocation.payload["authority_scope"]["metadata_role"] == "authorization_server":
                    self._require_resource_document()
                    if self._candidates is None:
                        raise OAuthDiscoveryUnavailable
                    self._candidates.require_invocation(invocation)

            def result(invocation, trace, participant_scope):
                storage.require_active(participant_scope)
                if self._validated_result != (
                    invocation.digest,
                    trace["private_result_commitment_digest"],
                ):
                    raise OAuthDiscoveryUnavailable

            def ceremony_current(
                invocation, operation, approval, pending, lease, participant_scope
            ):
                parents(operation.record, approval, participant_scope)
                if (
                    pending != self._pending
                    or invocation != self._invocation
                    or lease.operation_id != self.operation_id
                    or self._effect_monotonic_end is None
                    or time.monotonic() >= self._effect_monotonic_end
                ):
                    raise OAuthDiscoveryUnavailable

            store = storage.authorization_ceremony_store(
                require_parents_current=parents,
                require_presenter_decision=decision,
                require_coordinator_start=start,
            )
            admission = None
            if live:
                admission = (
                    OAuthMetadataEffectAdmission(
                        self._runtime, require_parents_current=effect_current
                    )
                    if self._pending is None
                    else OAuthCeremonyEffectAdmission(
                        self._runtime,
                        kind=self._effect_kind,
                        pending=self._pending,
                        require_parents_current=ceremony_current,
                    )
                )
            effects = store.metadata_effects(
                require_effect_current=admission.require_current if live else effect_current,
                require_result=result,
            )
            with storage.transaction() as scope, store.coherent_reads(scope):
                return work(store, effects, admission, scope, resolve)

    try:
        return self._runtime_scope._run_while_active(execute) if live else execute()
    except TransactionOutcomeUnknownError:
        self._uncertain = True
        raise OAuthDiscoveryOutcomeUnknown(self.operation_id) from None
