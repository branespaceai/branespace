"""One explicitly consented synthetic effect; no Agent grant or automatic retry."""

from __future__ import annotations

from uuid import UUID

from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _require_mounted_runtime_current,
)
from branespace.app.services.governance.capabilities.invocation_envelopes.dtos import (
    CapabilityInvocationEnvelopePreparationResult,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_provider_handler_membrane,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN, CommandRequest
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    ImageGenerationResponse,
    validate_image_generate_response_for_request,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WebSearchResponse,
    validate_web_search_response_for_request,
)
from branespace.kernel.services.permissions.native_tool_checks import (
    NATIVE_TOOL_CHECK_COMMAND,
    NativeToolCheckPolicy,
    NativeToolCheckReservation,
)

from .check_reporting import (
    CHECK_REJECTION_STATES,
    UNCERTAIN_TRANSPORT_CODES,
    check_result_reporter,
)
from .check_scope import (
    native_tool_check_route,
    native_tool_check_scope,
    require_captured_connection,
    synthetic_request,
)
from .discovery import account_models
from .provider_options import read_agent_tool_candidates, select_agent_tool_provider_route


def check_native_tool_compatibility(
    *,
    storage_provider,
    app_home,
    source_roots,
    mounted_runtime,
    operation_id,
    capability_name,
    provider_id,
    provider_plugin_id,
    model_id,
    expected_scope_digest,
    allow_billable_check,
    contract_id=None,
    vault=None,
):
    """Return a closed state, never provider output, raw diagnostics or credentials."""
    consumed = False
    try:
        if (capability_name == "model.infer") != (contract_id is not None):
            return "unavailable"
        if type(operation_id) is not str or str(UUID(operation_id)) != operation_id:
            raise ValueError
        if allow_billable_check is not True:
            return "access_denied"
        runtime = mounted_runtime.loading_result_for_host(
            app_home=app_home, source_roots=source_roots
        )
        publication = None if runtime is None else runtime._publication_metadata
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(
                None if publication is None else publication.history
            )
            previous = session.native_tool_checks.get(operation_id)
        if previous is not None:
            if (
                (contract_id is not None and previous["scope"]["contract_id"] != contract_id)
                or previous["scope_digest"] != expected_scope_digest
                or any(
                    previous["scope"][key] != value
                    for key, value in (
                        ("capability_name", capability_name),
                        ("provider_id", provider_id),
                        ("provider_plugin_id", provider_plugin_id),
                        ("model_id", model_id),
                    )
                )
            ):
                return "unavailable"
            return previous["state"]
        if (
            runtime is None
            or runtime._publication_metadata is None
            or runtime._publication_metadata.history != history
        ):
            raise ValueError
        if capability_name == "model.infer":
            from .model_checks import model_check_route

            route = model_check_route(
                runtime, provider_id, contract_id, provider_plugin_id=provider_plugin_id
            )
        else:
            route = select_agent_tool_provider_route(
                app_home=app_home,
                source_roots=source_roots,
                runtime=runtime,
                capability_name=capability_name,
                provider_id=provider_id,
                provider_plugin_id=provider_plugin_id,
                vault=vault,
            )
        before = native_tool_check_route(
            storage_provider=storage_provider,
            app_home=app_home,
            plugin_source_roots=source_roots,
            resolved=route,
        )
        scope = native_tool_check_scope(before, model_id)
        digest = scoped_authority_scope_digest(scope)
        if digest != expected_scope_digest:
            raise ValueError
        seal = _seal_exact_provider_runtime_route(
            runtime_snapshot=runtime,
            provider_id=provider_id,
            provider_plugin_id=provider_plugin_id,
            capability_name=capability_name,
            risk_class=RiskClass.HIGH,
            contract_steward_plugin_id=route.contract.steward_plugin_id,
            contract_id=route.contract.contract_id,
            contract_digest=route.contract.contract_digest,
            require_context=True,
        )
        if capability_name != "model.infer":
            candidates = account_models(
                app_home=app_home,
                source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                runtime=runtime,
                route=route,
                vault=vault,
                expected_route=before,
            )
            if model_id not in candidates:
                raise ValueError
            options = read_agent_tool_candidates(
                storage_provider=storage_provider,
                app_home=app_home,
                source_roots=source_roots,
                route=route,
                model_ids=(model_id,),
            )
            if len(options) != 1 or options[0].availability not in ("available", "unverified"):
                raise ValueError
        command = CommandRequest(
            command_name=NATIVE_TOOL_CHECK_COMMAND,
            origin=LOCAL_HTTP_COMMAND_ORIGIN,
            actor_id="local.node.operator",
        )

        def require_current():
            current = _require_mounted_runtime_current(
                home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                selected_plugin_ids=(provider_plugin_id,),
            )
            _revalidate_exact_provider_runtime_route(runtime_snapshot=current, seal=seal)
            if (
                native_tool_check_route(
                    storage_provider=storage_provider,
                    app_home=app_home,
                    plugin_source_roots=source_roots,
                    resolved=route,
                )
                != before
            ):
                raise ValueError("native tool check changed")

        require_current()
        with storage_provider.session() as session, session.transaction() as transaction_scope:
            session.history.require_current(history, scope=transaction_scope)
            # A lost commit acknowledgement cannot prove that this identity is reusable.
            consumed = True
            reserved, record = session.native_tool_checks.reserve(
                operation_id, scope, transaction_scope=transaction_scope
            )
        consumed = reserved
        if not consumed:
            return record["state"]
        reservation = NativeToolCheckReservation(operation_id, digest, consumed=True)

        def authorized():
            try:
                require_current()
                with storage_provider.session(readonly=True) as session, session.read_snapshot():
                    session.history.require_current(history)
                    if session.native_tool_checks.get(operation_id) != record:
                        return False
                NativeToolCheckPolicy.require_allowed(
                    command=command,
                    active_capabilities=runtime.active_capabilities,
                    provider=route.provider,
                    operation_id=operation_id,
                    scope=scope,
                    scope_digest=digest,
                    allow_billable_check=allow_billable_check,
                    reservation=reservation,
                )
                return True
            except Exception:
                return False

        request = synthetic_request(capability_name, model_id, contract_id)
        envelope = CapabilityInvocationRequestEnvelope(
            invocation_id=operation_id,
            command_name=NATIVE_TOOL_CHECK_COMMAND,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            # Technical attribution only. The direct-operator policy above grants no plugin authority.
            caller_plugin_id="local.node.operator",
            capability_name=capability_name,
            requested_provider_id=provider_id,
            selected_provider_id=provider_id,
            selected_provider_plugin_id=provider_plugin_id,
            selected_capability_name=capability_name,
            selected_risk_class=RiskClass.HIGH.value,
            payload=request.payload,
        )
        preparation = CapabilityInvocationEnvelopePreparationResult(
            app_home=app_home,
            command_name=NATIVE_TOOL_CHECK_COMMAND,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            command_allowed=True,
            command_reason="explicit one-use native tool check",
            caller_plugin_id="local.node.operator",
            capability_name=capability_name,
            requested_provider_id=provider_id,
            preparation_state="ready",
            preparation_reason="consumed exact native tool check",
            payload_error=None,
            preflight=None,
            request_envelope=envelope,
        )

        model_confirmed = False

        def validate(payload):
            nonlocal model_confirmed
            if capability_name == "model.infer":
                from branespace.kernel.domain.tools.capabilities.model_compatibility_check import (
                    confirms_model_check,
                )

                model_confirmed = confirms_model_check(contract_id, payload)
                return
            if capability_name == "image.generate":
                response = ImageGenerationResponse.from_payload(payload)
                validate_image_generate_response_for_request(request, response)
            else:
                response = WebSearchResponse.from_payload(payload)
                validate_web_search_response_for_request(request, response)
            trace = response.payload["provider_trace"]
            if (trace["provider_id"], trace["provider_plugin_id"]) != (
                provider_id,
                provider_plugin_id,
            ):
                raise ValueError("native tool check response invalid")

        report_failure, report_unsettled_rejection = check_result_reporter(
            home=app_home,
            storage_provider=storage_provider,
            history=history,
            envelope=envelope,
            connection_type_id=route.authority.connection_type_id,
        )
        native = None
        if capability_name == "model.infer":
            from .model_checks import prepare_model_check

            try:
                native = prepare_model_check(
                    route=route,
                    envelope=envelope,
                    app_home=app_home,
                    roots=source_roots,
                    storage_provider=storage_provider,
                    authorized=authorized,
                    validate_connection=require_captured_connection(before),
                    vault=vault,
                )
            except Exception:
                # Preparation can perform a provider metadata/count request. Consume the
                # reservation even when its response is lost; never dispatch this check again.
                native = None
        if capability_name == "model.infer" and native is None:
            state = "outcome_unknown"
        else:
            result = _invoke_provider_handler_membrane(
                _operational_result_reporter=report_failure,
                storage_provider=storage_provider,
                preparation=preparation,
                request_envelope=envelope,
                handler_ref=route.handler,
                plugin_source_roots=source_roots,
                vault=vault,
                enforce_bound_connection_type=True,
                bound_connection_type_id=route.authority.connection_type_id,
                provider_exception_is_outcome_unknown=True,
                pre_handler_check=lambda: None if authorized() else "authority_denied",
                operation_authority_guard=authorized,
                connection_record_validator=require_captured_connection(before),
                response_validator=validate,
                native_model_request=native,
            )
            state = _check_state(result)
            if capability_name == "model.infer" and state == "supported" and not model_confirmed:
                state = "not_confirmed"
        # Successful response bytes are never returned or persisted by this operation.
        if state == "supported" and not authorized():
            state = "not_confirmed"
        try:
            with storage_provider.session() as session, session.transaction() as transaction_scope:
                session.history.require_current(history, scope=transaction_scope)
                receipt = session.native_tool_checks.settle(
                    operation_id, digest, state, transaction_scope=transaction_scope
                )
            return receipt["state"]
        except Exception:
            report_unsettled_rejection(digest)
            raise
    except Exception:
        # Once reservation commits, lack of a terminal receipt must never invite replay.
        return "outcome_unknown" if consumed else "unavailable"


def _check_state(result):
    if result.invocation_state == "succeeded":
        return "supported"
    if (
        result.invocation_state in ("outcome_unknown", "response_invalid")
        or result.provider_error_reason in UNCERTAIN_TRANSPORT_CODES
    ):
        return "outcome_unknown"
    if result.invocation_state == "authority_denied":
        return "access_denied"
    return CHECK_REJECTION_STATES.get(result.provider_error_reason, "not_confirmed")
