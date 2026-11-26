"""Safe observations at existing host-owned plugin exception boundaries.

These adapters only consume normalized outcomes. They neither catch provider
execution themselves nor copy arguments, return data, or exception diagnostics.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from functools import wraps
from pathlib import Path
from typing import Any
from uuid import uuid4

from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    CAPABILITY_PROVIDER_FAILURE_CODES,
)
from branespace.kernel.domain.governance.commands import (
    INTERNAL_RELEVANCE_PROJECTION_MAINTENANCE_COMMAND_ORIGIN,
)
from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.domain.substrate.operational_failures import (
    FailureEvidence,
    FailureObservation,
    OperationalFailure,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission


def _key(kind: str, *parts: str) -> str:
    digest = hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()
    return f"{kind}:{digest}"


def capability_failure_keys(
    caller_plugin_id,
    provider_plugin_id,
    provider_id,
    capability_name,
    connection_type_id,
    operation_identity,
):
    scope = _key(
        "capability-scope-v2",
        caller_plugin_id,
        provider_plugin_id,
        provider_id,
        capability_name,
        connection_type_id or "none",
        operation_identity,
    )
    return scope, _key("capability-v2", scope)


def _unavailable(home: Path) -> None:
    # Reporting failure must preserve the original operation and its uncertainty.
    with suppress(Exception):
        from .commands import mark_reporting_unavailable

        mark_reporting_unavailable(home)


def _read(
    problem_key: str, *, storage_provider, expected_history=None
) -> OperationalFailure | None:
    try:
        from .commands import read_active_failure

        return read_active_failure(
            problem_key, storage_provider=storage_provider, expected_history=expected_history
        )
    except Exception:
        # Missing prior revision supplies no recovery proof and loses no new report.
        return None


def _observe(
    home: Path, observation: FailureObservation, *, storage_provider, expected_history=None
) -> None:
    try:
        from .commands import record_observation

        record_observation(
            home, observation, storage_provider=storage_provider, expected_history=expected_history
        )
    except Exception:
        _unavailable(home)


def _resolve(
    home: Path,
    prior: OperationalFailure | None,
    evidence: tuple[FailureEvidence, ...],
    *,
    storage_provider,
    expected_history=None,
) -> None:
    if prior is None or prior.observation.outcome == "outcome_unknown":
        return
    try:
        from .commands import resolve_observation

        resolve_observation(
            home,
            prior.failure_id,
            prior.revision,
            evidence,
            storage_provider=storage_provider,
            expected_history=expected_history,
        )
    except Exception:
        _unavailable(home)


def capture_bound_invocation(
    prepared: Any,
    *,
    connection_type_id: str | None = None,
    invalid_response_is_unknown: bool = False,
    operation_scope_digest: str | None = None,
    resolvable_diagnostics: frozenset[str] = frozenset(),
    storage_session=None,
) -> Callable[[str, str | None], None]:
    """Capture a revision before execution; only the typed owner reports its result."""
    home = None
    try:
        home = prepared.preparation.app_home
        return _capture_invocation(
            home,
            prepared.request_envelope,
            connection_type_id,
            invalid_response_is_unknown=invalid_response_is_unknown,
            storage_provider=prepared._storage_provider,
            runtime=prepared.runtime_loading_result,
            operation_scope_digest=operation_scope_digest,
            resolvable_diagnostics=resolvable_diagnostics,
            storage_session=storage_session,
        )
    except Exception as error:
        return _missing_reporter(home, error)


def _ignore_invocation(state: str, code: str | None = None) -> None:
    pass


def _missing_reporter(home, error):
    """A failed constructor is not a lost failure observation.

    Defer the negative reporting fence until the execution owner supplies an
    actual failure. A successful invocation needs no new failure observation;
    missing optional recovery proof simply leaves any older episode unresolved.
    """

    def report(state: str, code: str | None = None) -> None:
        if home is not None and state in {
            "provider_failed",
            "response_invalid",
            "outcome_unknown",
            "provider_outcome_unknown",
            "handler_missing",
        }:
            with suppress(Exception):
                from .commands import report_publication_failure

                report_publication_failure(home, error, stage="capture")

    return report


def _capture_invocation(
    home: Path | None,
    request: Any,
    connection_type_id: str | None = None,
    *,
    storage_provider,
    expected_history=None,
    runtime=None,
    invalid_response_is_unknown: bool = False,
    operation_scope_digest: str | None = None,
    resolvable_diagnostics: frozenset[str] = frozenset(),
    storage_session=None,
) -> Callable[[str, str | None], None]:
    if home is None or request.command_origin == (
        INTERNAL_RELEVANCE_PROJECTION_MAINTENANCE_COMMAND_ORIGIN
    ):
        return _ignore_invocation
    try:
        publication = getattr(runtime, "_publication_metadata", None)
        if expected_history is None and publication is not None:
            expected_history = publication.history
        fixed = (
            type(expected_history) is CoreHistoryAdmission
            and type(request) is CapabilityInvocationRequestEnvelope
            and all(
                type(value) is str
                for value in (
                    request.invocation_id,
                    request.caller_plugin_id,
                    request.selected_provider_plugin_id,
                    request.selected_provider_id,
                    request.selected_capability_name,
                )
            )
            and (connection_type_id is None or type(connection_type_id) is str)
        )
        if storage_session is not None and not fixed:
            raise ValueError("Owned failure capture requires an exact invocation.")
        if not fixed:
            with storage_provider.session(readonly=True) as session, session.read_snapshot():
                history = session.history.require_current(
                    session.admitted_history if expected_history is None else expected_history
                )
        if operation_scope_digest is not None and (
            type(operation_scope_digest) is not str
            or not operation_scope_digest.startswith("sha256:")
            or len(operation_scope_digest) != 71
            or any(character not in "0123456789abcdef" for character in operation_scope_digest[7:])
        ):
            raise ValueError("invalid admitted operation scope")
        if type(resolvable_diagnostics) is not frozenset or not resolvable_diagnostics <= (
            CAPABILITY_PROVIDER_FAILURE_CODES | {"response_invalid"}
        ):
            raise ValueError("invalid resolution diagnostics")
        # V1 omitted operation semantics. Never look up or resolve those broad
        # episodes from this narrower evidence; their IDs and history remain intact.
        scope, problem_key = capability_failure_keys(
            request.caller_plugin_id,
            request.selected_provider_plugin_id,
            request.selected_provider_id,
            request.selected_capability_name,
            connection_type_id,
            operation_scope_digest or request.invocation_id,
        )
        if storage_session is not None:
            history = storage_session.require_observed_history(expected_history)
            prior = None
            if operation_scope_digest is not None:
                try:
                    storage_session.operational_failures.require_ready()
                    prior = storage_session.operational_failures.get_active(problem_key)
                except Exception:
                    # Optional recovery evidence may be absent. Preserve the
                    # reporter for any new failure from the ensuing invocation.
                    pass
        elif fixed and operation_scope_digest is None:
            # An invocation-specific reporter has no earlier episode to resolve.
            # Its captured destination is data, not authority: any later failure
            # write admits this exact history in its own transaction.
            history, prior = expected_history, None
        elif fixed:
            history, prior = _capture_prior_in_history(
                storage_provider,
                expected_history,
                problem_key,
            )
        else:
            prior = (
                _read(problem_key, storage_provider=storage_provider, expected_history=history)
                if operation_scope_digest is not None
                else None
            )
    except Exception as error:
        return _missing_reporter(home, error)

    def report(state: str, code: str | None = None) -> None:
        try:
            evidence = (
                FailureEvidence(
                    RelationTargetType.OBJECT,
                    f"capability-invocation:{request.invocation_id}",
                ),
            )
            if state == "succeeded":
                if prior is not None and prior.diagnostic_code in resolvable_diagnostics:
                    _resolve(
                        home,
                        prior,
                        evidence,
                        storage_provider=storage_provider,
                        expected_history=history,
                    )
            elif state in (
                "provider_failed",
                "response_invalid",
                "outcome_unknown",
                "provider_outcome_unknown",
                "handler_missing",
            ):
                unknown = state in ("outcome_unknown", "provider_outcome_unknown") or (
                    state == "response_invalid" and invalid_response_is_unknown
                )
                if code not in CAPABILITY_PROVIDER_FAILURE_CODES:
                    code = {
                        "response_invalid": "response_invalid",
                        "handler_missing": "plugin_unavailable",
                    }.get(state, "operation_failed")
                _observe(
                    home,
                    FailureObservation(
                        problem_key=(
                            _key("capability-unknown", request.invocation_id)
                            if unknown
                            else (
                                problem_key
                                if operation_scope_digest is None or code in resolvable_diagnostics
                                else _key("capability-v2-unclassified", request.invocation_id)
                            )
                        ),
                        plugin_id=request.selected_provider_plugin_id,
                        operation=request.selected_capability_name,
                        scope_id=scope,
                        diagnostic_code=code,
                        evidence=evidence,
                        outcome="outcome_unknown" if unknown else "failed",
                    ),
                    storage_provider=storage_provider,
                    expected_history=history,
                )
        except Exception:
            _unavailable(home)

    return report


def _capture_prior_in_history(provider, expected_history, problem_key):
    """Capture optional recovery evidence with its already sealed history.

    Only exact inert invocation envelopes use this join. Generic callers keep
    their existing boundaries. A lost optional read cannot authorize recovery
    or prevent a later independent failure observation.
    """
    try:
        with (
            provider.phase_session(readonly=True, expected_history=expected_history) as owner,
            owner.admitted_read() as (session, _),
        ):
            history = session.require_observed_history(expected_history)
            prior = None
            if problem_key is not None:
                try:
                    session.operational_failures.require_ready()
                    prior = session.operational_failures.get_active(problem_key)
                except Exception:
                    pass
        return history, prior
    except Exception:
        # This captured destination grants no write or effect authority. A
        # missing optional prior read cannot lose a report that does not yet
        # exist. Any ensuing observation independently admits this history in
        # its writer, including rejecting a foreign/stale destination.
        return expected_history, None


def observe_provider_invocation(invoke: Callable[..., Any]) -> Callable[..., Any]:
    """Observe normalized generic results; typed owners observe after validation and settlement."""

    @wraps(invoke)
    def observed(*args: Any, **kwargs: Any) -> Any:
        request = kwargs["request_envelope"]
        # Host contract owners may consume the normalized result themselves.
        # This private hook supplies no plugin writer or authority to resolve.
        report = kwargs.pop("_operational_result_reporter", None)
        if report is not None and not callable(report):
            raise TypeError("invalid operational result reporter")
        if report is None and request.selected_capability_name in (
            "model.infer",
            "model.embed",
            "relevance.query",
        ):
            return invoke(*args, **kwargs)
        if report is None:
            try:
                report = _capture_invocation(
                    kwargs["preparation"].app_home,
                    request,
                    kwargs.get("bound_connection_type_id"),
                    storage_provider=kwargs.get("storage_provider"),
                    runtime=getattr(
                        getattr(kwargs["preparation"], "preflight", None),
                        "runtime_loading_result",
                        None,
                    ),
                    invalid_response_is_unknown=kwargs.get(
                        "provider_exception_is_outcome_unknown", False
                    ),
                )
            except Exception as error:
                report = _missing_reporter(kwargs["preparation"].app_home, error)
        result = invoke(*args, **kwargs)
        try:
            report(result.invocation_state, result.provider_error_reason)
        except Exception:
            _unavailable(kwargs["preparation"].app_home)
        return result

    return observed


def capture_runtime_failure(
    plugin_id: str, *, storage_provider, expected_history=None
) -> OperationalFailure | None:
    return _read(
        _key("runtime-load", plugin_id),
        storage_provider=storage_provider,
        expected_history=expected_history,
    )


def report_runtime_loading(
    home: Path,
    results: Iterable[Any],
    activated_plugins: Mapping[str, Any],
    previous: Mapping[str, OperationalFailure | None],
    *,
    storage_provider,
    expected_history=None,
) -> None:
    for result in results:
        if result.state not in (
            "loaded",
            "failed_import",
            "failed_entrypoint",
            "failed_provider_validation",
        ):
            continue
        try:
            activated = activated_plugins[result.plugin_id]
            prior = previous.get(result.plugin_id)
            release = activated.runtime_artifact_revision or activated.manifest_digest
            evidence = (
                FailureEvidence(
                    RelationTargetType.PLUGIN,
                    result.plugin_id,
                    release,
                ),
                FailureEvidence(RelationTargetType.OBJECT, f"runtime-load:{uuid4().hex}"),
            )
            if result.state == "loaded":
                _resolve(
                    home,
                    prior,
                    evidence,
                    expected_history=expected_history,
                    storage_provider=storage_provider,
                )
            else:
                # Inspection can load the same rejected release repeatedly.
                # Keep that observation idempotent while retaining a fresh
                # episode if this release fails again after a proved recovery.
                if prior is not None and prior.evidence[0] == evidence[0]:
                    evidence = prior.evidence
                _observe(
                    home,
                    FailureObservation(
                        problem_key=_key("runtime-load", result.plugin_id),
                        plugin_id=result.plugin_id,
                        operation="plugin.runtime.load",
                        scope_id=result.plugin_id,
                        diagnostic_code="plugin_unavailable",
                        evidence=evidence,
                    ),
                    expected_history=expected_history,
                    storage_provider=storage_provider,
                )
        except Exception:
            _unavailable(home)


def capture_lifecycle_failures(
    home: Path | None, descriptors: Iterable[Any], *, storage_provider, expected_history=None
) -> dict[str, OperationalFailure | None]:
    if home is None:
        return {}
    return {
        _lifecycle_key(descriptor): _read(
            _lifecycle_key(descriptor),
            storage_provider=storage_provider,
            expected_history=expected_history,
        )
        for descriptor in descriptors
    }


def report_lifecycle_delivery(
    home: Path | None,
    results: Iterable[Any],
    previous: Mapping[str, OperationalFailure | None],
    *,
    storage_provider,
    expected_history=None,
) -> None:
    if home is None:
        return
    delivery_id = uuid4().hex
    for result in results:
        try:
            if result.state == "skipped_no_handler":
                continue
            key = _lifecycle_key(result)
            evidence = (
                FailureEvidence(RelationTargetType.OBJECT, f"lifecycle-delivery:{delivery_id}"),
                FailureEvidence(RelationTargetType.PLUGIN, result.hook_plugin_id),
            )
            if result.state == "delivered":
                _resolve(
                    home,
                    previous.get(key),
                    evidence,
                    storage_provider=storage_provider,
                    expected_history=expected_history,
                )
            else:
                _observe(
                    home,
                    FailureObservation(
                        problem_key=key,
                        plugin_id=result.hook_plugin_id,
                        operation=result.signal_name,
                        scope_id=_key("lifecycle-scope", result.hook_id, result.signal_name),
                        diagnostic_code="plugin_unavailable",
                        evidence=evidence,
                    ),
                    storage_provider=storage_provider,
                    expected_history=expected_history,
                )
        except Exception:
            _unavailable(home)


def _lifecycle_key(hook: Any) -> str:
    return _key("lifecycle", hook.hook_plugin_id, hook.hook_id, hook.signal_name)
