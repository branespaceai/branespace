"""Retain external history admission around each personal selected-storage port.

Adapters receive only the exact typed history; the host retains anchor filesystem
custody. Backup enrollment/capture uses separate exclusive ownership and is never
wrapped as ordinary runtime admission.
"""

from dataclasses import dataclass, field, replace
from functools import partial

from branespace.app.runtime.storage.managed_history import HistoryBoundStorage
from branespace.bootstrap.storage.history import CoreHistoryBinding, admitted_history
from branespace.plugin_api.infrastructure.core_storage_v1 import CoreStorageServices


def _call(binding, operation, *args, **kwargs):
    with admitted_history(binding):
        return operation(*args, **kwargs)


@dataclass(frozen=True, slots=True)
class _HistoryCalls:
    binding: CoreHistoryBinding
    native: object = field(repr=False)

    def _call(self, name, *args, **kwargs):
        return _call(self.binding, getattr(self.native, name), *args, **kwargs)


class HistoryBoundBootstrap(_HistoryCalls):
    def initialize(self, identity):
        return self._call("initialize", identity)

    def require_ready(self, identity):
        return self._call("require_ready", identity)


class HistoryBoundStatistics(_HistoryCalls):
    def record(self, observation):
        return self._call("record", observation)

    def read_agent_runs(self, scopes):
        return self._call("read_agent_runs", scopes)

    def read_daily(self, *, start, end, metric_ids, attempt_sources):
        return self._call(
            "read_daily",
            start=start,
            end=end,
            metric_ids=metric_ids,
            attempt_sources=attempt_sources,
        )


class HistoryBoundBrowserBindings(_HistoryCalls):
    def get(self, binding_id):
        return self._call("get", binding_id)

    def get_by_registration_request(self, registration_request_id):
        return self._call("get_by_registration_request", registration_request_id)

    def is_active(self, binding_id, *, installation_id, shell_origin):
        return self._call(
            "is_active", binding_id, installation_id=installation_id, shell_origin=shell_origin
        )

    def list_for_installation(self, installation_id, *, limit=16):
        return self._call("list_for_installation", installation_id, limit=limit)

    def register(self, registration, *, active_binding_limit):
        return self._call("register", registration, active_binding_limit=active_binding_limit)

    def revoke(self, revocation):
        return self._call("revoke", revocation)

    def record_last_used(self, *, binding_id):
        return self._call("record_last_used", binding_id=binding_id)

    def rebuild_projection(self):
        return self._call("rebuild_projection")


class HistoryBoundRecordPreparation(_HistoryCalls):
    def inspect_preparation_inputs(self, plugin_id):
        return self._call("inspect_preparation_inputs", plugin_id)

    def prepare(self, request, *, expected_inputs=None):
        return self._call("prepare", request, expected_inputs=expected_inputs)


class HistoryBoundMessageVectors(_HistoryCalls):
    def configure_message_space(self, space):
        configure = getattr(self.native, "configure_message_space", None)
        if configure is not None:
            return _call(self.binding, configure, space)

    def prepare_message_layout(self, request):
        return self._call("prepare_message_layout", request)

    def build_message_index(self, request):
        return self._call("build_message_index", request)

    def retire_message_binding(self, request, *, reconcile_only=False):
        return self._call("retire_message_binding", request, reconcile_only=reconcile_only)

    def inspect_message_retirement(self, request):
        return self._call("inspect_message_retirement", request)

    def list_pending_message_retirements(self, *, after_job_id="", limit=100):
        return self._call(
            "list_pending_message_retirements", after_job_id=after_job_id, limit=limit
        )


class HistoryBoundMemoryVectors(_HistoryCalls):
    def prepare_initial_layout(self, request):
        return self._call("prepare_initial_layout", request)

    def prepare_rebuild_layout(self, request):
        return self._call("prepare_rebuild_layout", request)

    def build_rebuild_index(self, request):
        return self._call("build_rebuild_index", request)


def bind_personal_history(
    services: CoreStorageServices, binding: CoreHistoryBinding | None
) -> CoreStorageServices:
    if binding is None:
        return services
    replacements = {
        "bootstrap": HistoryBoundBootstrap(binding, services.bootstrap),
        "conversations": HistoryBoundStorage(binding, services.conversations),
        "configuration": HistoryBoundStorage(binding, services.configuration),
        "statistics": HistoryBoundStatistics(binding, services.statistics),
        "browser_bindings": HistoryBoundBrowserBindings(binding, services.browser_bindings),
    }
    for name in (
        "probe_initialization",
        "require_revision",
        "migration_digest",
        "require_maintenance_target",
        "maintain",
        "inspect_maintenance",
    ):
        if (operation := getattr(services, name)) is not None:
            replacements[name] = partial(_call, binding, operation)
    for name, wrapper in (
        ("record_schemas", HistoryBoundRecordPreparation),
        ("native_vector_layouts", HistoryBoundMessageVectors),
        ("memory_native_vector_layouts", HistoryBoundMemoryVectors),
    ):
        if (native := getattr(services, name)) is not None:
            replacements[name] = wrapper(binding, native)
    return replace(services, **replacements)
