"""Compose optional, exact host services for a plugin-defined tool.

The generic tool runtime neither interprets service payloads nor discovers
adapters. This application boundary supplies the finite admitted service owners.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.app.services.extensions.domain_records.tool_service import (
    prepare_domain_record_service,
)
from branespace.kernel.domain.tools.agent.declarations.policy import EFFECT_ORDER, RISK_ORDER


@dataclass(frozen=True, slots=True)
class PreparedToolServices:
    services: tuple[tuple[str, Any], ...]

    @property
    def bindings(self) -> tuple[Mapping[str, str], ...]:
        return tuple(
            {"service_id": identity, "binding_fingerprint": service.fingerprint}
            for identity, service in self.services
        )

    @property
    def dependencies(self) -> frozenset[tuple[str, str]]:
        return frozenset(
            dependency for _, service in self.services for dependency in service.dependencies
        )

    def require_current(self) -> None:
        for _, service in self.services:
            service.require_current()


def prepare_tool_services(
    *, home, plugin_source_roots, mounted_runtime, resolved, binding=None, vault=None
) -> PreparedToolServices:
    """Read selected service coordinates; never grant, dispatch or select a source."""
    descriptor = resolved.family.execution_context
    if descriptor is None:
        raise ValueError("tool_execution_context_unavailable")
    if (
        not resolved.handler.accepts_context
        or resolved.effective_policy["network_policy_class"] != "none"
        or resolved.effective_policy["data_egress_floor"] not in {"none", "external_provider"}
    ):
        raise ValueError("tool_execution_context_unavailable")
    prepared = []
    for requirement in descriptor["host_services"]:
        identity = requirement["service_id"]
        if identity != "domain.records.service.v1":
            raise ValueError("tool_host_service_unavailable")
        try:
            service = prepare_domain_record_service(
                home=home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
                provider_plugin_id=resolved.provider.provider_plugin_id,
                scope=requirement["scope"],
                vault=vault,
            )
        except Exception:
            raise ValueError("tool_host_service_unavailable") from None
        if EFFECT_ORDER.index(resolved.effective_policy["effect_floor"]) < EFFECT_ORDER.index(
            service.effect_floor
        ) or RISK_ORDER.index(resolved.effective_policy["risk_floor"]) < RISK_ORDER.index(
            service.risk_floor
        ):
            raise ValueError("tool_host_service_policy_unavailable")
        if service.data_egress_class != "none" and (
            resolved.effective_policy["data_egress_floor"] != "external_provider"
        ):
            raise ValueError("tool_host_service_egress_unavailable")
        prepared.append((identity, service))
    result = PreparedToolServices(tuple(prepared))
    if not result.services and resolved.effective_policy["data_egress_floor"] != "none":
        raise ValueError("tool_execution_context_unavailable")
    if binding is not None:
        resolved.require_saved_binding(binding)
        if (
            binding.payload["schema_version"] != 2
            or tuple(binding.payload["host_service_bindings"]) != result.bindings
        ):
            raise ValueError("tool_host_service_binding_changed")
    return result


def require_profile_tool_services(profile, *, selected=None) -> None:
    """Revalidate mutable service authority even when Profile metadata is cached."""
    projections = {item.projection.payload["projection_id"]: item for item in profile.projections}
    for binding in profile.record.document.function_tool_bindings.bindings:
        if binding.payload["schema_version"] != 2 or (
            selected is not None and binding.digest not in selected
        ):
            continue
        prepare_tool_services(
            home=profile.home,
            plugin_source_roots=profile.source_roots,
            mounted_runtime=profile.mounted_runtime,
            resolved=projections[binding.payload["projection_id"]],
            binding=binding,
        ).require_current()
