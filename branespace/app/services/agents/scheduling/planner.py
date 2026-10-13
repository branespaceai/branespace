"""Invoke one exact registered pure calendar contract under Core admission."""

from branespace.app.services.extensions.runtime.loading.queries import (
    _ExactProviderRuntimeRouteUnavailable,
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.governance.capabilities.invocation_preflights.queries import (
    decide_capability_invocation_command,
)
from branespace.app.services.governance.permissions.storage import runtime_authority_snapshot
from branespace.kernel.domain.agents.scheduling.contract import (
    CAPABILITY,
    CONTRACT_DIGEST,
    CONTRACT_ID,
    STEWARD,
    ScheduleNextRequest,
    next_result,
)
from branespace.kernel.domain.capabilities.capability_routing import CapabilityRouteRequest
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.capabilities.routing import CapabilityRoutePolicy


class CalendarPlanner:
    def __init__(self, *, home, roots, mounted, storage_provider):
        self.home, self.roots, self.mounted = home, tuple(roots), mounted
        self.storage_provider = storage_provider

    def _runtime(self):
        runtime = self.mounted.loading_result_for_host(app_home=self.home, source_roots=self.roots)
        if runtime is None:
            raise ValueError("Scheduling runtime is unavailable.")
        return runtime

    def _route(self, runtime, provider_id):
        decision = CapabilityRoutePolicy(runtime.active_capabilities).decide(
            CapabilityRouteRequest(capability_name=CAPABILITY, provider_id=provider_id)
        )
        provider = decision.selected_provider
        # Calendar admission is a closed Core policy: local computation only,
        # actual registered risk, and no prompt/credential/effect callback.
        if (
            provider is None
            or not decide_capability_invocation_command(command_origin="local.http").allowed
        ):
            raise ValueError("Scheduling provider is unavailable.")
        return _seal_exact_provider_runtime_route(
            runtime_snapshot=runtime,
            provider_id=provider.provider_id,
            provider_plugin_id=provider.provider_plugin_id,
            capability_name=CAPABILITY,
            risk_class=RiskClass.LOW,
            contract_steward_plugin_id=STEWARD,
            contract_id=CONTRACT_ID,
            contract_digest=CONTRACT_DIGEST,
            require_context=False,
        )

    def providers(self):
        runtime = self._runtime()
        values = []
        for descriptor in runtime.active_capabilities.descriptors_for(CAPABILITY):
            try:
                self._route(runtime, descriptor.provider_id)
            except ValueError, _ExactProviderRuntimeRouteUnavailable:
                continue
            with runtime_authority_snapshot(
                home=self.home,
                runtime_loading_result=runtime,
                storage_provider=self.storage_provider,
            ) as session:
                settings = session.settings.get(plugin_id=descriptor.provider_plugin_id)
            mode = "new" if settings is None else settings.settings.get("conversation_mode", "new")
            values.append(
                dict(
                    provider_id=descriptor.provider_id,
                    plugin_id=descriptor.provider_plugin_id,
                    conversation_mode=mode if mode in {"new", "reuse"} else "new",
                )
            )
        return values

    def next(self, provider_id, rule, after):
        request = ScheduleNextRequest(rule, after)
        runtime = self._runtime()
        route = self._route(runtime, provider_id)
        with runtime_authority_snapshot(
            home=self.home, runtime_loading_result=runtime, storage_provider=self.storage_provider
        ):
            pass
        with self.mounted.open_operation_scope() as scope:
            _revalidate_exact_provider_runtime_route(runtime_snapshot=runtime, seal=route)
            raw = scope._run_while_active(lambda: route._handler_callable(request))
            _revalidate_exact_provider_runtime_route(runtime_snapshot=runtime, seal=route)
            with runtime_authority_snapshot(
                home=self.home,
                runtime_loading_result=runtime,
                storage_provider=self.storage_provider,
            ):
                return next_result(raw, request)
