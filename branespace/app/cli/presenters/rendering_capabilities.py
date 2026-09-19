from __future__ import annotations

from branespace.app.cli.presenters.rendering_values import yes_no, yes_no_unknown
from branespace.app.services.governance.capabilities.admissions import (
    CapabilityAdmissionInspectionResult,
)
from branespace.app.services.governance.capabilities.bindings import (
    CapabilityBindingInspectionResult,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    CapabilityInvocationPreflightInspectionResult,
)
from branespace.app.services.governance.capabilities.routes import CapabilityRouteInspectionResult


def print_capability_admission_inspection_result(
    result: CapabilityAdmissionInspectionResult,
) -> None:
    print(f"Branespace home: {result.app_home}")
    print(f"Capability admission: {result.admission_state}")
    if result.admission_reason is not None:
        print(f"reason: {result.admission_reason}")
    else:
        print(f"reason: {capability_admission_unavailable_reason(result)}")

    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"requested_provider_id: {result.requested_provider_id or 'none'}")
    print(f"route_state: {result.route_state or 'none'}")
    print(f"route_reason: {result.route_reason or 'none'}")
    print(f"provider_count: {result.provider_count}")
    print(f"provider_omitted_count: {result.provider_omitted_count}")
    print(f"selected_provider_id: {result.selected_provider_id or 'none'}")
    print(f"selected_provider_plugin_id: {result.selected_provider_plugin_id or 'none'}")
    print(f"selected_capability: {result.selected_capability_name or 'none'}")
    print(f"selected_risk_class: {result.selected_risk_class or 'none'}")
    permission_allowed = (
        "none" if result.permission_allowed is None else yes_no(result.permission_allowed)
    )
    print(f"permission_allowed: {permission_allowed}")
    print(f"permission_reason: {result.permission_reason or 'none'}")
    print(f"caller_active: {yes_no(result.caller_active)}")
    print(f"caller_declares_capability: {yes_no(result.caller_declares_capability)}")
    if result.providers:
        print("providers:")
        for provider in result.providers:
            print(f"  id: {provider.provider_id}")
            print(f"    plugin_id: {provider.provider_plugin_id}")
            print(f"    capability: {provider.capability_name}")
            print(f"    risk_class: {provider.risk_class}")
    else:
        print("providers: none")
    print(f"source_error_count: {result.source_error_count}")
    print(f"source_conflict_count: {result.source_conflict_count}")
    print(f"runtime_lifecycle_error: {result.runtime_lifecycle_error or 'none'}")
    print(f"runtime_activation_error: {result.runtime_activation_error or 'none'}")
    print(f"runtime_failed_import_count: {result.runtime_failed_import_count}")
    print(f"runtime_failed_entrypoint_count: {result.runtime_failed_entrypoint_count}")
    print(
        "runtime_failed_provider_validation_count: "
        f"{result.runtime_failed_provider_validation_count}"
    )
    print(f"grant_read_error: {result.grant_read_error or 'none'}")


def print_capability_binding_inspection_result(
    result: CapabilityBindingInspectionResult,
) -> None:
    print(f"Branespace home: {result.app_home}")
    if not result.binding_available:
        print("Capability binding plan: unavailable")
        print(f"reason: {capability_binding_unavailable_reason(result)}")
    else:
        print(f"Capability binding plan: {result.plan_state}")
        print(f"reason: {result.reason}")

    print(f"binding_count: {result.binding_count}")
    if result.bindings:
        print("bindings:")
        for binding in result.bindings:
            print(f"  capability: {binding.capability_name}")
            print(f"    required: {yes_no(binding.required)}")
            print(f"    requested_provider_id: {binding.requested_provider_id or 'none'}")
            print(f"    binding_state: {binding.binding_state}")
            print(f"    reason: {binding.reason}")
            print(f"    provider_count: {binding.provider_count}")
            print(f"    provider_omitted_count: {binding.provider_omitted_count}")
            print(f"    selected_provider_id: {binding.selected_provider_id or 'none'}")
            print(
                f"    selected_provider_plugin_id: {binding.selected_provider_plugin_id or 'none'}"
            )
            print(f"    selected_capability: {binding.selected_capability_name or 'none'}")
            print(f"    selected_risk_class: {binding.selected_risk_class or 'none'}")
            if binding.providers:
                print("    providers:")
                for provider in binding.providers:
                    print(f"      id: {provider.provider_id}")
                    print(f"        plugin_id: {provider.provider_plugin_id}")
                    print(f"        capability: {provider.capability_name}")
                    print(f"        risk_class: {provider.risk_class}")
            else:
                print("    providers: none")
    else:
        print("bindings: none")
    print(f"source_error_count: {result.source_error_count}")
    print(f"source_conflict_count: {result.source_conflict_count}")
    print(f"runtime_lifecycle_error: {result.runtime_lifecycle_error or 'none'}")
    print(f"runtime_activation_error: {result.runtime_activation_error or 'none'}")
    print(f"runtime_failed_import_count: {result.runtime_failed_import_count}")
    print(f"runtime_failed_entrypoint_count: {result.runtime_failed_entrypoint_count}")
    print(
        "runtime_failed_provider_validation_count: "
        f"{result.runtime_failed_provider_validation_count}"
    )


def print_capability_invocation_preflight_result(
    result: CapabilityInvocationPreflightInspectionResult,
) -> None:
    print(f"Branespace home: {result.app_home or 'none'}")
    print(f"Capability invocation preflight: {result.preflight_state}")
    print(f"reason: {capability_invocation_preflight_reason(result)}")
    print(f"command_name: {result.command_name}")
    print(f"command_origin: {result.command_origin}")
    print(f"command_allowed: {yes_no(result.command_allowed)}")
    print(f"command_reason: {result.command_reason}")
    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"requested_provider_id: {result.requested_provider_id or 'none'}")
    print(f"admission_state: {result.admission_state or 'none'}")
    print(f"admission_reason: {result.admission_reason or 'none'}")
    print(f"route_state: {result.route_state or 'none'}")
    print(f"route_reason: {result.route_reason or 'none'}")
    print(f"provider_count: {result.provider_count}")
    print(f"provider_omitted_count: {result.provider_omitted_count}")
    print(f"selected_provider_id: {result.selected_provider_id or 'none'}")
    print(f"selected_provider_plugin_id: {result.selected_provider_plugin_id or 'none'}")
    print(f"selected_capability: {result.selected_capability_name or 'none'}")
    print(f"selected_risk_class: {result.selected_risk_class or 'none'}")
    permission_allowed = (
        "none" if result.permission_allowed is None else yes_no(result.permission_allowed)
    )
    print(f"permission_allowed: {permission_allowed}")
    print(f"permission_reason: {result.permission_reason or 'none'}")
    print(f"handler_ready: {yes_no_unknown(result.handler_ready)}")
    print(
        "selected_provider_handler_registered: "
        f"{yes_no_unknown(result.selected_provider_handler_registered)}"
    )
    print(f"provider_handler_count: {result.provider_handler_count}")
    print(f"caller_active: {yes_no(result.caller_active)}")
    print(f"caller_declares_capability: {yes_no(result.caller_declares_capability)}")
    if result.providers:
        print("providers:")
        for provider in result.providers:
            print(f"  id: {provider.provider_id}")
            print(f"    plugin_id: {provider.provider_plugin_id}")
            print(f"    capability: {provider.capability_name}")
            print(f"    risk_class: {provider.risk_class}")
            print(f"    handler_registered: {yes_no(provider.handler_registered)}")
    else:
        print("providers: none")
    print(f"source_error_count: {result.source_error_count}")
    print(f"source_conflict_count: {result.source_conflict_count}")
    print(f"runtime_lifecycle_error: {result.runtime_lifecycle_error or 'none'}")
    print(f"runtime_activation_error: {result.runtime_activation_error or 'none'}")
    print(f"runtime_failed_import_count: {result.runtime_failed_import_count}")
    print(f"runtime_failed_entrypoint_count: {result.runtime_failed_entrypoint_count}")
    print(
        "runtime_failed_provider_validation_count: "
        f"{result.runtime_failed_provider_validation_count}"
    )
    print(f"grant_read_error: {result.grant_read_error or 'none'}")


def capability_invocation_preflight_reason(
    result: CapabilityInvocationPreflightInspectionResult,
) -> str:
    if result.preflight_state == "command_denied":
        return result.preflight_reason
    if result.database_error is not None:
        return f"database unavailable ({result.database_error})"
    if result.source_error_count > 0 or result.source_conflict_count > 0:
        return (
            "source discovery unavailable "
            f"(source_error_count={result.source_error_count}, "
            f"source_conflict_count={result.source_conflict_count})"
        )
    if result.runtime_lifecycle_error is not None:
        return f"runtime lifecycle unavailable ({result.runtime_lifecycle_error})"
    if result.runtime_activation_error is not None:
        return f"runtime activation unavailable ({result.runtime_activation_error})"
    if (
        result.runtime_failed_import_count
        + result.runtime_failed_entrypoint_count
        + result.runtime_failed_provider_validation_count
    ) > 0:
        return (
            "runtime loading unavailable "
            f"(failed_import_count={result.runtime_failed_import_count}, "
            f"failed_entrypoint_count={result.runtime_failed_entrypoint_count}, "
            "failed_provider_validation_count="
            f"{result.runtime_failed_provider_validation_count})"
        )
    if result.grant_read_error is not None:
        return f"permission grants unavailable ({result.grant_read_error})"
    return result.preflight_reason


def capability_admission_unavailable_reason(
    result: CapabilityAdmissionInspectionResult,
) -> str:
    if result.database_error is not None:
        return f"database unavailable ({result.database_error})"
    if result.source_error_count > 0 or result.source_conflict_count > 0:
        return (
            "source discovery unavailable "
            f"(source_error_count={result.source_error_count}, "
            f"source_conflict_count={result.source_conflict_count})"
        )
    if result.runtime_lifecycle_error is not None:
        return f"runtime lifecycle unavailable ({result.runtime_lifecycle_error})"
    if result.runtime_activation_error is not None:
        return f"runtime activation unavailable ({result.runtime_activation_error})"
    if (
        result.runtime_failed_import_count
        + result.runtime_failed_entrypoint_count
        + result.runtime_failed_provider_validation_count
    ) > 0:
        return (
            "runtime loading unavailable "
            f"(failed_import_count={result.runtime_failed_import_count}, "
            f"failed_entrypoint_count={result.runtime_failed_entrypoint_count}, "
            "failed_provider_validation_count="
            f"{result.runtime_failed_provider_validation_count})"
        )
    if result.grant_read_error is not None:
        return f"permission grants unavailable ({result.grant_read_error})"
    return "admission unavailable"


def capability_binding_unavailable_reason(
    result: CapabilityBindingInspectionResult,
) -> str:
    if result.database_error is not None:
        return f"database unavailable ({result.database_error})"
    if result.source_error_count > 0 or result.source_conflict_count > 0:
        return (
            "source discovery unavailable "
            f"(source_error_count={result.source_error_count}, "
            f"source_conflict_count={result.source_conflict_count})"
        )
    if result.runtime_lifecycle_error is not None:
        return f"runtime lifecycle unavailable ({result.runtime_lifecycle_error})"
    if result.runtime_activation_error is not None:
        return f"runtime activation unavailable ({result.runtime_activation_error})"
    if (
        result.runtime_failed_import_count
        + result.runtime_failed_entrypoint_count
        + result.runtime_failed_provider_validation_count
    ) > 0:
        return (
            "runtime loading unavailable "
            f"(failed_import_count={result.runtime_failed_import_count}, "
            f"failed_entrypoint_count={result.runtime_failed_entrypoint_count}, "
            "failed_provider_validation_count="
            f"{result.runtime_failed_provider_validation_count})"
        )
    return "binding unavailable"


def print_capability_route_inspection_result(
    result: CapabilityRouteInspectionResult,
) -> None:
    print(f"Branespace home: {result.app_home}")
    if not result.route_available:
        print("Capability route: unavailable")
        print(f"reason: {capability_route_unavailable_reason(result)}")
    else:
        print(f"Capability route: {result.route_state}")
        print(f"reason: {result.reason}")

    print(f"capability: {result.capability_name}")
    print(f"requested_provider_id: {result.requested_provider_id or 'none'}")
    print(f"provider_count: {result.provider_count}")
    print(f"provider_omitted_count: {result.provider_omitted_count}")
    print(f"selected_provider_id: {result.selected_provider_id or 'none'}")
    print(f"selected_provider_plugin_id: {result.selected_provider_plugin_id or 'none'}")
    print(f"selected_capability: {result.selected_capability_name or 'none'}")
    print(f"selected_risk_class: {result.selected_risk_class or 'none'}")
    if result.providers:
        print("providers:")
        for provider in result.providers:
            print(f"  id: {provider.provider_id}")
            print(f"    plugin_id: {provider.provider_plugin_id}")
            print(f"    capability: {provider.capability_name}")
            print(f"    risk_class: {provider.risk_class}")
    else:
        print("providers: none")
    print(f"source_error_count: {result.source_error_count}")
    print(f"source_conflict_count: {result.source_conflict_count}")
    print(f"runtime_lifecycle_error: {result.runtime_lifecycle_error or 'none'}")
    print(f"runtime_activation_error: {result.runtime_activation_error or 'none'}")
    print(f"runtime_failed_import_count: {result.runtime_failed_import_count}")
    print(f"runtime_failed_entrypoint_count: {result.runtime_failed_entrypoint_count}")
    print(
        "runtime_failed_provider_validation_count: "
        f"{result.runtime_failed_provider_validation_count}"
    )


def capability_route_unavailable_reason(
    result: CapabilityRouteInspectionResult,
) -> str:
    if result.database_error is not None:
        return f"database unavailable ({result.database_error})"
    if result.source_error_count > 0 or result.source_conflict_count > 0:
        return (
            "source discovery unavailable "
            f"(source_error_count={result.source_error_count}, "
            f"source_conflict_count={result.source_conflict_count})"
        )
    if result.runtime_lifecycle_error is not None:
        return f"runtime lifecycle unavailable ({result.runtime_lifecycle_error})"
    if result.runtime_activation_error is not None:
        return f"runtime activation unavailable ({result.runtime_activation_error})"
    if (
        result.runtime_failed_import_count
        + result.runtime_failed_entrypoint_count
        + result.runtime_failed_provider_validation_count
    ) > 0:
        return (
            "runtime loading unavailable "
            f"(failed_import_count={result.runtime_failed_import_count}, "
            f"failed_entrypoint_count={result.runtime_failed_entrypoint_count}, "
            "failed_provider_validation_count="
            f"{result.runtime_failed_provider_validation_count})"
        )
    return "route unavailable"
