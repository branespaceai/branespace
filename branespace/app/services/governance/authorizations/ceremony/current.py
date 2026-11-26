"""Fresh sign-in facts and fixed transport-free preparation and policy checks."""

import time

from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_observed_runtime_sources,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.issuer_candidates import (
    OAuthIssuerSelectionProof,
)

from .phase import source_selectors
from .sources import inspect_oauth_discovery_source
from .writer import discovery_effect_admission, require_discovery_parents

_FIXED_VALIDATORS = (
    inspect_oauth_discovery_source,
    discovery_effect_admission,
    require_discovery_parents,
)


def _fixed_currentness(attempt):
    from .discovery import _CURRENTNESS_FACT_METHODS, _DiscoveryAttempt

    return (
        type(attempt) is _DiscoveryAttempt
        and (inspect_oauth_discovery_source, discovery_effect_admission, require_discovery_parents)
        == _FIXED_VALIDATORS
        and (_read_result, _callback_current, require_callback_window) == _FIXED_READ_VALIDATORS
        and all(
            getattr(getattr(attempt, name), "__func__", None) is original
            and getattr(getattr(attempt, name), "__self__", None) is attempt
            for name, original in _CURRENTNESS_FACT_METHODS
        )
    )


def check_discovery_current(attempt, *, dispatched):
    _read_fixed_current(attempt, purpose="effect", dispatched=dispatched)


def prepare_issuer_proof(attempt, document):
    return _read_fixed_current(attempt, purpose="issuer", document=document)


def read_browser_preparation(attempt):
    return _read_fixed_current(attempt, purpose="browser")


def read_callback_current(attempt, *, expected=None):
    return _read_fixed_current(attempt, purpose="callback", expected=expected)


def _read_fixed_current(attempt, *, purpose, dispatched=False, document=None, expected=None):
    """Four fixed host reads; native cleanup precedes all local validation.

    No application callable receives a storage session. The generic journal
    reader retains its independent confirmation when the consumer needs one.
    These reads still reacquire at each effect, callback and vault boundary.
    """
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
        with _borrow_observed_runtime_sources(
            home=attempt._home,
            plugin_source_roots=attempt._roots,
            mounted_runtime=attempt._mounted,
            runtime=attempt._runtime,
        ) as borrowed:
            with attempt._provider.phase_session(readonly=True) as owner:
                owner.restrict_to_oauth_source_reads()
                loaded = owner.read_oauth_source_current(
                    operation_id=attempt.operation_id,
                    plugin_ids=borrowed.plugin_ids,
                    runtime_cursor=borrowed.cursor,
                    **selectors,
                )
            current, operation, approval = attempt._current_facts(loaded.current)
            facts = loaded.facts
            inputs = inspect_oauth_discovery_source(
                storage_session=None,
                home=attempt._home,
                plugin_source_roots=attempt._roots,
                runtime=attempt._mounted.loading_result_for_host(
                    app_home=attempt._home, source_roots=attempt._roots
                ),
                source_id=attempt._source_id,
                revision=attempt._revision,
                callback_uri=attempt._callback,
                connection_id=attempt._connection_id,
                consumer_class=attempt._consumer_class,
                _source_inputs=borrowed.source_inputs,
                _current_inputs=facts.inputs,
                _activation_facts=facts.activations,
                _observed_history=facts.observation.history,
            )

            def parents(record, approved, scope):
                if scope is not None:
                    raise OAuthDiscoveryUnavailable
                require_discovery_parents(attempt, record, approved, inputs)

            admission = None
            if purpose in ("effect", "issuer"):
                admission, _ = discovery_effect_admission(attempt, parents)
                admission.require_current(
                    attempt._invocation, operation, approval, current.lease, None
                )
                matches = tuple(
                    effect
                    for effect in current.effects
                    if effect.record.payload["effect_id"]
                    == attempt._invocation.payload["effect_id"]
                )
                if (
                    len(matches) != 1
                    or matches[0] != attempt._effect
                    or (dispatched and matches[0].state.stage != "dispatched")
                ):
                    raise OAuthDiscoveryUnavailable
            else:
                if purpose == "callback":
                    loaded.require_live(operation, approval)
                parents(operation.record, approval, None)
            result = _read_result(
                attempt, purpose, current, operation, approval, document, expected
            )
            borrowed.require_current()
            if not _fixed_currentness(attempt):
                # Supplied callbacks retain independent confirmation. The fixed
                # host validators consume the one cleaned-up snapshot above.
                if attempt._source_confirmation is None:
                    attempt._source_confirmation = (
                        attempt._provider.oauth_source_confirmation_reader()
                    )
                    attempt._resources.callback(attempt._source_confirmation.close)
                confirmed = attempt._source_confirmation.observe_phase(
                    facts.confirmation, cursor=facts.observation.cursor
                )
                if not facts.same_dependencies(confirmed):
                    raise OAuthDiscoveryUnavailable
            borrowed.require_current()
            attempt._owner.require_current()
            # Local validation and any confirmation grant no extension to the
            # deadline or mounted route. These checks consume the same facts.
            if admission is not None:
                admission.require_current(
                    attempt._invocation, operation, approval, current.lease, None
                )
            else:
                parents(operation.record, approval, None)
                if purpose == "callback":
                    loaded.require_live(operation, approval)
                    _callback_current(attempt, current, operation, approval, expected)
            return result

    try:
        return attempt._runtime_scope._run_while_active(execute)
    except TransactionOutcomeUnknownError:
        attempt._uncertain = True
        raise OAuthDiscoveryOutcomeUnknown(attempt.operation_id) from None


def _read_result(attempt, purpose, current, operation, approval, document, expected):
    from .discovery import OAuthDiscoveryUnavailable

    if purpose == "effect":
        return None
    if purpose == "browser":
        attempt._ceremony_review.require_records(operation.record, approval)
        return operation, approval
    if purpose == "callback":
        _callback_current(attempt, current, operation, approval, expected)
        return operation, approval
    if purpose != "issuer" or attempt._effect.state.stage != "traced":
        raise OAuthDiscoveryUnavailable
    return OAuthIssuerSelectionProof.from_parents(
        operation=operation,
        approval=approval,
        registration=attempt._review.options.inputs.registration,
        candidates=attempt._effect.candidates,
        server_effect=attempt._effect.record,
        trace=attempt._effect.trace,
        document=document,
        issued_at_epoch_ms=time.time_ns() // 1_000_000,
    )


def _callback_current(attempt, current, operation, approval, expected):
    from .discovery import OAuthDiscoveryUnavailable

    require_callback_window(attempt)
    if (
        operation.state.stage != "pending_callback"
        or expected is not None
        and (operation, approval) != expected
        or not any(
            item.record["operation_id"] == attempt.operation_id
            and item.record["bundle_kind"] == "pending"
            and item.state.status == "written"
            for item in current.custody
        )
    ):
        raise OAuthDiscoveryUnavailable


def require_callback_window(attempt):
    """Reject an expired local attempt before entering vault custody at all."""
    from .discovery import OAuthDiscoveryUnavailable

    if (
        attempt._pending is None
        or time.monotonic() >= attempt._pending_monotonic_end
        or not attempt._pending.payload["issued_at_epoch_ms"]
        <= time.time_ns() // 1_000_000
        < (attempt._pending.payload["deadline_epoch_ms"])
    ):
        raise OAuthDiscoveryUnavailable


_FIXED_READ_VALIDATORS = (_read_result, _callback_current, require_callback_window)
