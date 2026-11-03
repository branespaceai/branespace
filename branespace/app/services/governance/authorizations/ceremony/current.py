"""Fresh pre-effect sign-in facts followed by transport-free policy checks."""

from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_observed_runtime_sources,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

from .phase import source_selectors
from .sources import inspect_oauth_discovery_source
from .writer import discovery_effect_admission, require_discovery_parents


def check_discovery_current(attempt, *, dispatched):
    from .discovery import OAuthDiscoveryOutcomeUnknown, OAuthDiscoveryUnavailable

    attempt._require_presenter_current()

    def execute():
        if attempt._closed or attempt._uncertain or attempt._owner is None:
            raise OAuthDiscoveryUnavailable
        attempt._owner.require_current()
        _revalidate_exact_provider_runtime_route(
            runtime_snapshot=attempt._runtime, seal=attempt._route
        )
        selectors = source_selectors(attempt)
        if selectors is None:
            raise OAuthDiscoveryUnavailable
        if attempt._source_confirmation is None:
            attempt._source_confirmation = attempt._provider.oauth_source_confirmation_reader()
            attempt._resources.callback(attempt._source_confirmation.close)
        with _borrow_observed_runtime_sources(
            home=attempt._home, plugin_source_roots=attempt._roots,
            mounted_runtime=attempt._mounted, runtime=attempt._runtime,
        ) as borrowed:
            with attempt._provider.phase_session(readonly=True) as owner:
                owner.restrict_to_oauth_source_reads()
                loaded = owner.read_oauth_source_current(
                    operation_id=attempt.operation_id, plugin_ids=borrowed.plugin_ids,
                    runtime_cursor=borrowed.cursor, **selectors,
                )
            current, operation, approval = attempt._current_facts(loaded.current)
            facts = loaded.facts
            inputs = inspect_oauth_discovery_source(
                storage_session=None, home=attempt._home, plugin_source_roots=attempt._roots,
                runtime=attempt._mounted.loading_result_for_host(
                    app_home=attempt._home, source_roots=attempt._roots
                ),
                source_id=attempt._source_id, revision=attempt._revision,
                callback_uri=attempt._callback, connection_id=attempt._connection_id,
                consumer_class=attempt._consumer_class, _source_inputs=borrowed.source_inputs,
                _current_inputs=facts.inputs, _activation_facts=facts.activations,
                _observed_history=facts.observation.history,
            )

            def parents(record, approved, scope):
                if scope is not None:
                    raise OAuthDiscoveryUnavailable
                require_discovery_parents(attempt, record, approved, inputs)

            admission, _ = discovery_effect_admission(attempt, parents)
            admission.require_current(attempt._invocation, operation, approval, current.lease, None)
            matches = tuple(
                effect for effect in current.effects
                if effect.record.payload["effect_id"] == attempt._invocation.payload["effect_id"]
            )
            if len(matches) != 1 or matches[0] != attempt._effect or (
                dispatched and matches[0].state.stage != "dispatched"
            ):
                raise OAuthDiscoveryUnavailable
            borrowed.require_current()
            confirmed = attempt._source_confirmation.observe_phase(
                facts.confirmation, cursor=facts.observation.cursor
            )
            if not facts.same_dependencies(confirmed):
                raise OAuthDiscoveryUnavailable
            borrowed.require_current()
            attempt._owner.require_current()
            # Confirmation took time but grants no extension to the effect's
            # deadline or mounted route. These checks consume the same facts.
            admission.require_current(attempt._invocation, operation, approval, current.lease, None)

    try:
        return attempt._runtime_scope._run_while_active(execute)
    except TransactionOutcomeUnknownError:
        attempt._uncertain = True
        raise OAuthDiscoveryOutcomeUnknown(attempt.operation_id) from None
