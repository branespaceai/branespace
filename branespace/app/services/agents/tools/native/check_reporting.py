"""Classify optional compatibility checks and reconcile warnings from older hosts."""

import re

from branespace.app.services.operational_failures.fallback import (
    _capture_invocation,
    capability_failure_keys,
)
from branespace.app.services.operational_failures.storage import operational_storage
from branespace.kernel.domain.substrate.operational_failures import (
    OBSERVED,
    RESOLVED,
    FailureEvidence,
    FailureObservation,
    OperationalFailureConflict,
)
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.domain.tools.capabilities.native_tool_checks import (
    NATIVE_TOOL_CHECK_ACTOR_ID,
    NativeToolCheckUnavailable,
)
from branespace.kernel.services.status.operational import failure_from_event

# Some providers accept paths or free text. Display only identifier-shaped catalog metadata.
_DISPLAY_MODEL = re.compile(
    r"[A-Za-z0-9][\w.+@-]*(?:/[A-Za-z0-9][\w.+@-]*)*(?::[A-Za-z0-9][\w.+@-]*)?", re.ASCII
)
_PAGE_SIZE = 100
_CHECK_NAMES = {"image.generate": "Image generation", "web.search": "Web search"}
# Only a definite, typed rejection of this one-use synthetic request belongs in the editor.
CHECK_REJECTION_STATES = {
    "authentication_failed": "access_denied",
    "access_denied": "access_denied",
    "request_rejected": "not_confirmed",
    "resource_unavailable": "not_confirmed",
    "rate_or_quota_limited": "not_confirmed",
    "provider_unavailable": "not_confirmed",
}
UNCERTAIN_TRANSPORT_CODES = frozenset({"timeout", "transport_failed"})


def check_result_reporter(*, home, storage_provider, history, envelope, connection_type_id):
    report = _capture_invocation(
        home,
        envelope,
        connection_type_id,
        storage_provider=storage_provider,
        expected_history=history,
        invalid_response_is_unknown=True,
    )

    rejected = None

    def report_result(state, code):
        nonlocal rejected
        if state == "provider_failed" and code in CHECK_REJECTION_STATES:
            rejected = code
            return
        report("outcome_unknown" if code in UNCERTAIN_TRANSPORT_CODES else state, code)

    def report_unsettled_rejection(digest):
        if rejected is None:
            return
        # An acknowledgement can be lost after commit. Read the existing local receipt once.
        try:
            with storage_provider.session(readonly=True) as session, session.read_snapshot():
                session.history.require_current(history)
                receipt = session.native_tool_checks.get(envelope.invocation_id)
                if (
                    receipt is not None
                    and receipt["scope_digest"] == digest
                    and receipt["state"] == CHECK_REJECTION_STATES[rejected]
                ):
                    return
        except Exception:
            pass
        report("provider_failed", rejected)

    return report_result, report_unsettled_rejection


def _check_receipt(session, observation, *, rejection=False):
    """Bind the canonical receipt to the host's original invocation or exact-scope key."""
    if observation.operation not in _CHECK_NAMES or len(observation.evidence) != 1:
        return None
    evidence = observation.evidence[0]
    prefix = "capability-invocation:"
    if (
        evidence.target_type.value != "object"
        or evidence.revision != "1"
        or not evidence.target_id.startswith(prefix)
    ):
        return None
    if rejection and (
        observation.outcome != "failed"
        or observation.diagnostic_code not in CHECK_REJECTION_STATES
        or observation.actions
    ):
        return None
    try:
        operation_id = require_correlation_id(evidence.target_id[len(prefix) :])
        receipt = session.native_tool_checks.get(operation_id)
    except ValueError, NativeToolCheckUnavailable:
        return None
    if receipt is None:
        return None
    scope = receipt["scope"]
    if (scope["provider_plugin_id"], scope["capability_name"]) != (
        observation.plugin_id,
        observation.operation,
    ):
        return None
    connection_type_id = None
    if scope["connection_id"] is not None:
        connection = session.connections.get(scope["connection_id"])
        if connection is None or connection.declaring_plugin_id != observation.plugin_id:
            return None
        connection_type_id = connection.connection_type_id
    if rejection and receipt["state"] != CHECK_REJECTION_STATES[observation.diagnostic_code]:
        return None
    for identity in (operation_id, receipt["scope_digest"]):
        scope_id, problem_key = capability_failure_keys(
            NATIVE_TOOL_CHECK_ACTOR_ID,
            scope["provider_plugin_id"],
            scope["provider_id"],
            scope["capability_name"],
            connection_type_id,
            identity,
        )
        if observation.scope_id == scope_id and (
            not rejection or observation.problem_key == problem_key
        ):
            return receipt
    return None


def check_status_context(session, failure):
    try:
        receipt = _check_receipt(session, failure.observation)
    except Exception:
        # Optional context cannot hide the recorded issue.
        return None
    if receipt is None:
        return None
    model_id = receipt["scope"]["model_id"]
    model_label = f"Model {model_id}" if _DISPLAY_MODEL.fullmatch(model_id) else "Selected model"
    return _CHECK_NAMES[failure.operation], model_label


def _clearance_evidence(owner, failure):
    """Every observation in a legacy episode must describe a settled editor rejection."""
    if (
        failure.operation not in _CHECK_NAMES
        or failure.outcome != "failed"
        or failure.diagnostic_code not in CHECK_REJECTION_STATES
        or failure.revision != failure.observation_revision
    ):
        return ()
    after = 0
    replayed = receipt = None
    while True:
        page = owner.store.history(failure.failure_id, limit=_PAGE_SIZE, after=after)
        for event in page:
            if event.event_type != OBSERVED:
                return ()
            replayed = failure_from_event(event, replayed)
            receipt = _check_receipt(owner.session, replayed.observation, rejection=True)
            if receipt is None:
                return ()
            after = event.sequence
        if len(page) < _PAGE_SIZE:
            break
    if receipt is None or replayed != failure:
        return ()
    return (FailureEvidence("brane", receipt["operation_id"]),)


def reconcile_compatibility_check_warnings(*, storage_provider, expected_history):
    """Clear misclassified completed checks locally; preserve their original negative receipts."""
    with operational_storage(provider=storage_provider, expected_history=expected_history) as owner:
        after = ""
        while True:
            with owner.transactions.transaction() as scope:
                page = owner.store.list_active(limit=_PAGE_SIZE, after=after)
                for failure in page:
                    evidence = _clearance_evidence(owner, failure)
                    if not evidence:
                        continue
                    try:
                        owner.service.resolve_failure(
                            failure_id=failure.failure_id,
                            expected_revision=failure.revision,
                            evidence=evidence,
                            scope=scope,
                        )
                    except OperationalFailureConflict:
                        # A concurrent observation or recovery owns the newer revision.
                        continue
            if len(page) < _PAGE_SIZE:
                break
            after = page[-1].failure_id


def is_cleared_check_warning(session, event):
    if event.event_type != RESOLVED:
        return False
    try:
        observation = FailureObservation.from_payload(event.payload["observation"])
        receipt = _check_receipt(session, observation, rejection=True)
        # Older success-based resolutions link to a different check.
        return receipt is not None and event.payload["evidence"] == [
            {"target_type": "brane", "target_id": receipt["operation_id"], "revision": "1"}
        ]
    except Exception:
        return False
