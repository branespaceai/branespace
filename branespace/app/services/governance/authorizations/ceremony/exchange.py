"""One authorization-code exchange followed by complete-bundle publication."""

import time

from branespace.app.runtime.oauth.metadata_http import (
    OAuthPublicDnsResolver,
    OAuthTokenHttpTransport,
)
from branespace.app.services.governance.authorizations.ceremony.token_diagnostics import (
    report_token_failure,
)
from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialSecrets,
    OAuthCredentialVault,
)
from branespace.app.services.governance.authorizations.custody.token import OAuthTokenCustody
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.substrate.secrets import SecretRef
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthCodeExchangeResponse,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.ceremony_approvals import (
    ceremony_allows_granted_scopes,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    BUNDLE_METADATA_SCHEMA_ID,
    OAuthCredentialBundleMetadata,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    trace_record,
)


class OAuthTokenAttemptUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("oauth_token_attempt_unavailable")


def _client_secret(attempt, approval):
    requirement = approval.payload["parents"]["registration_record"]["client_secret_requirement"]
    if requirement is None:
        return None
    attempt._check_current()

    def selected(store, effects, admission, scope, resolve):
        inputs = resolve()
        if (
            requirement not in inputs.origin.allowed_secret_names
            or inputs.registration.payload != approval.payload["parents"]["registration_record"]
        ):
            raise OAuthTokenAttemptUnavailable
        connection = store.require_current_connection(attempt._operation)
        return SecretRef.parse(connection.secret_refs[requirement])

    ref = attempt._reader(selected)
    value = default_secret_vault_registry().read_secret(ref)
    attempt._check_current()
    return value.reveal()


def _candidate_item(attempt, snapshot):
    entries = tuple(
        c
        for c in snapshot.custody
        if c.record["operation_id"] == attempt.operation_id
        and c.record["bundle_kind"] == "credential"
    )
    if len(entries) != 1:
        raise OAuthTokenAttemptUnavailable
    return entries[0]


def _candidate_entry(attempt, *, inspect):
    def current(store, effects, admission, scope, resolve):
        snapshot, _, _ = attempt._current(store)
        return _candidate_item(attempt, snapshot)

    return inspect(current, live=False)


def _candidate_material(attempt, observation, issued_at_epoch_ms):
    if observation["response_kind"] != "candidate":
        raise OAuthTokenAttemptUnavailable
    p = attempt._pending.payload
    metadata = OAuthCredentialBundleMetadata(
        {
            "schema_id": BUNDLE_METADATA_SCHEMA_ID,
            "schema_version": 1,
            **{
                k: p[k]
                for k in (
                    "authorization_id",
                    "operation_id",
                    "generation",
                    "bundle_revision",
                    "resource_indicator_digest",
                )
            },
            "granted_scopes": observation["scopes"],
            "refresh_available": observation["refresh_token"] is not None,
            "issued_at_epoch_ms": issued_at_epoch_ms,
            "expires_at_epoch_ms": issued_at_epoch_ms + observation["expires_in"] * 1000,
        }
    )
    return OAuthCredentialSecrets(metadata=metadata, observation=observation)


def _settle_failure(attempt, *, material, diagnostic_code, protocol_error_code=None):
    candidate = None if material is None else material.metadata

    def proof(value, scope):
        if (
            value["candidate_metadata"] != (None if candidate is None else candidate.payload)
            or value["diagnostic_code"] != diagnostic_code
            or value["protocol_error_code"] != protocol_error_code
        ):
            raise OAuthTokenAttemptUnavailable

    def record_failure(store, effects, admission, scope, resolve):
        _, operation, _ = attempt._current(store)
        return store.record_exchange_failure(
            scope=scope,
            expected_operation=operation,
            candidate=candidate,
            diagnostic_code=diagnostic_code,
            protocol_error_code=protocol_error_code,
            require_evidence=proof,
        )

    # A known rejection still requires current parents, just as the journal's
    # settlement rule does. Uncertain outcomes only preserve local custody and
    # must remain recordable after permission or runtime retirement.
    result = attempt._writer(
        record_failure,
        live=diagnostic_code not in ("exchange_outcome_unknown", "refresh_outcome_unknown"),
    )
    attempt._closed = True
    return result


def exchange_authorization_code(attempt, validated):
    """The caller holds the mounted scope and the callback's consumed durable writer."""
    attempt._effect_kind = "code_exchange"
    custody = private = material = None
    vault = OAuthCredentialVault()
    started, phase = time.monotonic(), "reservation"
    try:

        def reserve(store, effects, admission, scope, resolve):
            current, operation, approval = attempt._current(store)
            if (
                validated.admission not in current.callbacks
                or validated.admission.payload["response_kind"] != "code"
            ):
                raise OAuthTokenAttemptUnavailable
            attempt._invocation = admission.prepare(operation=operation, approval=approval)
            attempt._effect_monotonic_end = (
                time.monotonic()
                + max(
                    0,
                    attempt._invocation.payload["deadline_epoch_ms"] - time.time_ns() // 1_000_000,
                )
                / 1000
            )
            return (
                effects.reserve(
                    scope=scope, invocation=attempt._invocation, pending=attempt._pending
                ),
                approval,
                admission.route,
            )

        attempt._effect, approval, route = attempt._writer(reserve)
        request = attempt._invocation.request

        def mark(commitment):
            if commitment != request.digest:
                raise OAuthTokenAttemptUnavailable
            attempt._effect = attempt._writer(
                lambda store, effects, admission, scope, resolve: effects.dispatch(
                    scope=scope, expected=attempt._effect
                )
            )

        def parameters():
            pending_secrets = attempt._vault.read_pending(
                connection_id=attempt._operation.payload["connection_id"],
                pending=attempt._pending,
                require_current=attempt._check_current,
            )
            try:
                return validated.token_parameters(
                    request=request,
                    material=pending_secrets,
                    pending=attempt._pending,
                    approval=approval,
                    client_secret=_client_secret(attempt, approval),
                )
            finally:
                pending_secrets.close()

        endpoint = approval.payload["parents"]["network_binding"]["endpoints"]["token_endpoint"][
            "uri"
        ]

        def dispatched(proposed, uri):
            if proposed != request or uri != endpoint:
                raise OAuthTokenAttemptUnavailable
            attempt._check_current(dispatched=True)

        transport = OAuthTokenHttpTransport(
            request=request,
            source_uri=endpoint,
            resolver=OAuthPublicDnsResolver(),
            require_authorized_dispatch=dispatched,
        )
        custody = OAuthTokenCustody(
            request=request,
            require_current=lambda: attempt._require_custody_active(route),
            mark_dispatch=mark,
            load_parameters=parameters,
            post_once=transport.post_once,
        )
        phase = "provider_call"
        response = route._handler_callable(request, custody.context)
        phase = "response_validation"
        commitment, private = custody.finish(
            OAuthCodeExchangeResponse(getattr(response, "payload", response))
        )
        attempt._validated_result = (attempt._invocation.digest, commitment)

        def traced(store, effects, admission, scope, resolve):
            effect = effects.trace(
                scope=scope,
                expected=attempt._effect,
                trace=trace_record(attempt._effect, result_commitment_digest=commitment),
            )
            snapshot, _, _ = attempt._current(store)
            return effect, _candidate_item(attempt, snapshot)

        # Only the acknowledged trace releases this inventory expectation.
        # Vault entry/exit reacquire authority and the later custody CAS is fresh.
        phase = "effect_trace"
        attempt._effect, entry = attempt._writer(traced)
        observation = private.consume_for(request)
        if observation["response_kind"] == "error":
            return _settle_failure(
                attempt,
                material=None,
                diagnostic_code="token_rejected",
                protocol_error_code=observation["diagnostic_code"],
            )
        material = _candidate_material(attempt, observation, custody.dispatched_at_epoch_ms)
        phase = "candidate_write"
        evidence = vault.write_candidate(
            connection_id=attempt._operation.payload["connection_id"],
            material=material,
            require_current=attempt._check_current,
        )
        phase = "candidate_custody"
        attempt._record_vault(entry, "written", evidence)
        if not ceremony_allows_granted_scopes(
            approval=approval, granted_scopes=material.metadata.payload["granted_scopes"]
        ):
            return _settle_failure(attempt, material=material, diagnostic_code="scope_changed")

        def candidate_proved(validation, scope):
            if (
                validation.payload["candidate_metadata"] != material.metadata.payload
                or evidence is None
            ):
                raise OAuthTokenAttemptUnavailable

        def validate(store, effects, admission, scope, resolve):
            _, operation, _ = attempt._current(store)
            return store.validate_candidate(
                scope=scope,
                expected_operation=operation,
                candidate=material.metadata,
                require_evidence=candidate_proved,
            )

        phase = "candidate_validation"
        validation = attempt._writer(validate)
        phase = "publication"
        published = attempt._writer(
            lambda store, effects, admission, scope, resolve: store.publish_candidate(
                scope=scope, validation=validation, require_evidence=candidate_proved
            )
        )
        phase = "pending_cleanup"
        attempt._cleanup_pending(published=published)

        def settle(store, effects, admission, scope, resolve):
            _, operation, _ = attempt._current(store)
            return store.settle_published(scope=scope, expected_operation=operation)

        phase = "settlement"
        result = attempt._writer(settle, live=False)
        attempt._closed = True
        return result
    except Exception as error:
        report_token_failure(
            kind="exchange",
            operation=attempt._operation,
            phase=phase,
            started=started,
            deadline=attempt._effect_monotonic_end,
            error=error,
        )
        # Keep complete returned material even after a parent/currentness failure.
        # Quarantine writes require the same held writer, never renewed effect authority.
        if custody is not None and custody.dispatched_at_epoch_ms is not None:
            try:
                if material is None:
                    captured = custody.quarantine_observation()
                    if captured is not None:
                        observed = captured.consume_for(request)
                        if observed["response_kind"] == "candidate":
                            material = _candidate_material(
                                attempt, observed, custody.dispatched_at_epoch_ms
                            )
                entry = _candidate_entry(attempt, inspect=attempt._reader)
                if material is not None and entry.state.status == "reserved":

                    def held():
                        if _candidate_entry(attempt, inspect=attempt._reader) != entry:
                            raise OAuthTokenAttemptUnavailable

                    try:
                        evidence = vault.write_candidate(
                            connection_id=attempt._operation.payload["connection_id"],
                            material=material,
                            require_current=held,
                        )
                        attempt._record_vault(entry, "written", evidence)
                    except Exception:
                        pass  # Reservation remains: existence and cleanup are unproven.
                return _settle_failure(
                    attempt, material=material, diagnostic_code="exchange_outcome_unknown"
                )
            except Exception:
                pass  # Retain the original writer/inventory when local settlement is uncertain.
        if attempt._uncertain:
            from .discovery import OAuthDiscoveryOutcomeUnknown

            raise OAuthDiscoveryOutcomeUnknown(attempt.operation_id) from None
        raise OAuthTokenAttemptUnavailable from None
    finally:
        validated.close()
        for value in (material, private, custody):
            if value is not None:
                value.close()
        attempt._validated_result = None
