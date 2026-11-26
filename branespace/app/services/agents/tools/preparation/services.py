"""Compose optional, exact host services for a plugin-defined tool.

The generic tool runtime neither interprets service payloads nor discovers
adapters. This application boundary supplies the finite admitted service owners.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import FunctionType
from typing import Any

from branespace.app.services.extensions.domain_records.tool_service import (
    prepare_domain_record_service,
)
from branespace.kernel.domain.tools.agent.declarations.policy import EFFECT_ORDER, RISK_ORDER
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider

from .storage import runtime_storage_provider


class ToolHostServiceBindingChanged(ValueError):
    """A current, fully prepared service differs from the Profile's saved binding."""


@dataclass(frozen=True, slots=True)
class PreparedToolServices:
    services: tuple[tuple[str, Any], ...]
    _owner: tuple = field(repr=False)
    _saved_bindings: tuple[Mapping[str, str], ...] | None = field(default=None, repr=False)

    @property
    def bindings(self) -> tuple[Mapping[str, str], ...]:
        if self._saved_bindings is not None:
            return self._saved_bindings
        return tuple(
            {"service_id": identity, "binding_fingerprint": service.fingerprint}
            for identity, service in self.services
        )

    @property
    def dependencies(self) -> frozenset[tuple[str, str]]:
        return frozenset(
            dependency for _, service in self.services for dependency in service.dependencies
        )

    def require_current(self, *, storage_session=None, transaction_scope=None) -> None:
        for _, service in self.services:
            service.require_current(
                storage_session=storage_session,
                transaction_scope=transaction_scope,
            )


def prepare_tool_services(
    *,
    home,
    plugin_source_roots,
    mounted_runtime,
    resolved,
    storage_provider: ConversationStorageProvider,
    binding=None,
    vault=None,
    storage_session=None,
) -> PreparedToolServices:
    """Read selected service coordinates; never grant, dispatch or select a source."""
    if storage_provider is None:
        raise TypeError("tool service preparation requires a storage provider")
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
                storage_provider=storage_provider,
                vault=vault,
                **({} if storage_session is None else {"storage_session": storage_session}),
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
    result = PreparedToolServices(
        tuple(prepared),
        (
            Path(home),
            tuple(plugin_source_roots),
            mounted_runtime,
            resolved.provider.provider_plugin_id,
            storage_provider,
        ),
    )
    if not result.services and resolved.effective_policy["data_egress_floor"] != "none":
        raise ValueError("tool_execution_context_unavailable")
    if binding is not None:
        resolved.require_saved_binding(binding)
        saved = tuple(binding.payload.get("host_service_bindings", ()))
        if binding.payload["schema_version"] != 2 or len(saved) != len(result.services):
            raise ToolHostServiceBindingChanged("tool_host_service_binding_changed")
        for expected, (identity, service) in zip(saved, result.services, strict=True):
            if expected["service_id"] != identity or not service.accepts_binding_fingerprint(
                expected["binding_fingerprint"],
                **({} if storage_session is None else {"storage_session": storage_session}),
            ):
                raise ToolHostServiceBindingChanged("tool_host_service_binding_changed")
        # Approval/Run coordinates still refer to the exact saved binding. The
        # owner proved equivalence; live currentness uses the canonical descriptor.
        result = replace(result, _saved_bindings=saved)
    return result


def prepare_profile_tool_services(profile, *, storage_session=None) -> tuple:
    """Retain each exact service once for this prepared Profile, never an invocation."""
    projections = {item.projection.payload["projection_id"]: item for item in profile.projections}
    return tuple(
        (
            binding.digest,
            prepare_tool_services(
                home=profile.home,
                plugin_source_roots=profile.source_roots,
                mounted_runtime=profile.mounted_runtime,
                resolved=projections[binding.payload["projection_id"]],
                binding=binding,
                storage_provider=runtime_storage_provider(profile.home, profile.agent.generation),
                **({} if storage_session is None else {"storage_session": storage_session}),
            ),
        )
        for binding in profile.record.document.function_tool_bindings.bindings
        if binding.payload["schema_version"] == 2
    )


def require_profile_tool_services(
    profile,
    *,
    selected=None,
    storage_session=None,
    transaction_scope=None,
) -> None:
    """Recheck live service authority without rebuilding immutable record schemas."""
    expected = {
        binding.digest
        for binding in profile.record.document.function_tool_bindings.bindings
        if binding.payload["schema_version"] == 2
    }
    retained = profile._host_tool_services
    services = dict(retained)
    if type(retained) is not tuple or len(services) != len(retained) or set(services) != expected:
        raise ValueError("tool_host_service_binding_changed")
    for binding in profile.record.document.function_tool_bindings.bindings:
        if binding.payload["schema_version"] != 2 or (
            selected is not None and binding.digest not in selected
        ):
            continue
        prepared = services[binding.digest]
        if (
            type(prepared) is not PreparedToolServices
            or prepared._owner
            != (
                profile.home,
                profile.source_roots,
                profile.mounted_runtime,
                binding.payload["provider_plugin_id"],
                runtime_storage_provider(profile.home, profile.agent.generation),
            )
            or prepared.bindings != tuple(binding.payload["host_service_bindings"])
        ):
            raise ValueError("tool_host_service_binding_changed")
        prepared.require_current(
            storage_session=storage_session,
            transaction_scope=transaction_scope,
        )


def _require_typed_authorizations(
    profile,
    *,
    selected=None,
    storage_session=None,
    transaction_scope=None,
    provider_read=None,
):
    from branespace.app.services.governance.authorizations.lifecycle.readiness import (
        resolve_oauth_typed_binding_authorization,
    )

    require_profile_tool_services(
        profile,
        selected=selected,
        storage_session=storage_session,
        transaction_scope=transaction_scope,
    )
    for binding in profile.record.document.function_tool_bindings.bindings:
        if (
            binding.payload["source_class"] == "typed_capability"
            and binding.payload["authentication_class"] == "oauth_bearer"
            and (selected is None or binding.digest in selected)
        ):
            requested = provider_read is not None and provider_read.binding is binding
            authorization = resolve_oauth_typed_binding_authorization(
                home=profile.home,
                plugin_source_roots=profile.source_roots,
                mounted_runtime=profile.mounted_runtime,
                binding=binding,
                maintenance=not requested,
                storage_provider=runtime_storage_provider(profile.home, profile.agent.generation),
                storage_session=storage_session,
                transaction_scope=transaction_scope,
            )
            if requested:
                provider_read.capture(authorization, storage_session, transaction_scope)


def original_service_preparation():
    from branespace.app.services.extensions.domain_records import tool_service

    return (
        all(globals().get(name) is value for name, value in _PREPARATION_READERS)
        and all(
            vars(tool_service).get(name) is value
            for name, value in tool_service._PREPARATION_READERS
        )
        and all(
            kind.__dict__.get(name) is value
            for kind, dispatch in tool_service._PREPARATION_DISPATCH
            for name, value in dispatch
        )
    )


def original_profile_services(profile, provider):
    """Closed local service metadata; never grant or execute a tool here."""
    from branespace.app.services.agents.tools.authority.binding_observation import (
        _original_dispatch,
        _plain_fields,
    )
    from branespace.app.services.extensions.domain_records.authority import CoreLocalRecordStorage
    from branespace.app.services.extensions.domain_records.tool_service import (
        _PREPARATION_DISPATCH,
        PreparedDomainRecordService,
        _Source,
    )

    if not original_service_preparation() or type(profile._host_tool_services) is not tuple:
        return False
    dispatch = dict(_PREPARATION_DISPATCH)
    for _, prepared in profile._host_tool_services:
        if (
            not _original_dispatch(prepared, PreparedToolServices, _SERVICE_DISPATCH)
            or not _plain_fields(prepared, ("services", "_owner", "_saved_bindings"))
            or type(prepared.services) is not tuple
        ):
            return False
        for identity, service in prepared.services:
            if (
                identity != "domain.records.service.v1"
                or not _original_dispatch(
                    service, PreparedDomainRecordService, dispatch[PreparedDomainRecordService]
                )
                or not _plain_fields(
                    service, ("_storage", "_runtime", "_source", "_home", "_roots")
                )
                or service._runtime is not profile.mounted_runtime
                or service._home != profile.home
                or service._roots != profile.source_roots
                or type(service._source) is not _Source
                or not service._source.selected.is_core_local
                or not _original_dispatch(
                    service._storage, CoreLocalRecordStorage, dispatch[CoreLocalRecordStorage]
                )
                or service._storage.provider is not provider
                or service._storage.history
                != profile.agent.generation._publication_metadata.history
            ):
                return False
    return True


_SERVICE_DISPATCH = tuple(
    (name, value)
    for name, value in vars(PreparedToolServices).items()
    if isinstance(value, (FunctionType, staticmethod, classmethod, property))
)
_PREPARATION_READERS = tuple(
    (name, globals()[name])
    for name in (
        "prepare_domain_record_service",
        "prepare_tool_services",
        "prepare_profile_tool_services",
        "require_profile_tool_services",
        "_require_typed_authorizations",
    )
)
