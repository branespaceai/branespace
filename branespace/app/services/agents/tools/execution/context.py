"""Revocable finite typed-tool service access and invocation-bound acknowledgements."""

from collections.abc import Callable, Mapping
from threading import get_ident

from branespace.kernel.domain.tools.agent.execution.worker_values import ToolObservation
from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value

_RECEIPT_FIELDS = {"settlement", "effect_certainty", "failure_kind", "recovery", "diagnostic_code"}


class ToolExecutionContextUnavailable(RuntimeError):
    pass


class _ProviderContext:
    __slots__ = ("__owner",)

    def __init__(self, owner):
        self.__owner = owner

    def invoke(self, service_id, payload, /):
        return self.__owner.invoke(service_id, payload)

    def complete(self, receipt, /):
        self.__owner.complete(receipt)

    def __repr__(self):
        return "<private typed-tool invocation context>"

    def __reduce__(self):
        raise TypeError("tool_execution_context_is_nonserializable")

    def __copy__(self):
        raise TypeError("tool_execution_context_is_identity_only")

    def __deepcopy__(self, memo):
        raise TypeError("tool_execution_context_is_identity_only")


class TypedToolExecutionContext:
    """Host-owned state; only provider_context crosses the provider callback."""

    def __init__(self, *, service_ids: tuple[str, ...], require_current: Callable[[], None]):
        if (
            type(service_ids) is not tuple
            or len(service_ids) > 8
            or len(set(service_ids)) != len(service_ids)
            or not callable(require_current)
        ):
            raise ValueError("tool_execution_context_invalid")
        self._service_ids, self._require_current = service_ids, require_current
        self._services, self._receipt = None, None
        self._effect, self._calls = "no_effect", 0
        self._thread, self._busy, self._closed, self._invalid = get_ident(), False, False, False
        self.provider_context = _ProviderContext(self)

    def bind_services(self, services: Mapping):
        if self._services is not None or self._closed or tuple(services) != self._service_ids:
            raise ValueError("tool_execution_services_invalid")
        if any(
            not callable(getattr(item, "invoke", None))
            or not callable(getattr(item, "close", None))
            for item in services.values()
        ):
            raise ValueError("tool_execution_services_invalid")
        self._services = dict(services)

    def _require_open(self):
        if (
            self._closed
            or self._busy
            or self._invalid
            or self._receipt is not None
            or self._services is None
            or get_ident() != self._thread
        ):
            raise ToolExecutionContextUnavailable("tool_execution_context_unavailable")

    def require_bound_services(self, service_ids):
        self._require_open()
        if tuple(service_ids) != self._service_ids:
            raise ToolExecutionContextUnavailable("tool_execution_services_invalid")

    def invoke(self, service_id, payload, /):
        self._require_open()
        if service_id not in self._services or self._calls >= 64:
            raise ToolExecutionContextUnavailable("tool_execution_service_unavailable")
        payload = bounded_json_value(payload, maximum_bytes=65536)
        if not isinstance(payload, Mapping):
            raise ToolExecutionContextUnavailable("tool_execution_request_invalid")
        self._require_current()
        self._calls += 1
        self._busy = True
        try:
            return bounded_json_value(
                self._services[service_id].invoke(payload), maximum_bytes=65536
            )
        finally:
            self._busy = False

    def complete(self, receipt, /):
        if self._closed or get_ident() != self._thread:
            raise ToolExecutionContextUnavailable("tool_execution_context_unavailable")
        if self._receipt is not None:
            self._invalid = True
        self._require_open()
        try:
            receipt = bounded_json_value(receipt, maximum_bytes=4096)
            if not isinstance(receipt, Mapping) or set(receipt) != _RECEIPT_FIELDS:
                raise ValueError
            ToolObservation(
                dict(receipt)
                | {
                    "schema_id": "agent.run.sequential.tool_observation.v1",
                    "schema_version": 1,
                    "model_call_id": "11111111-1111-4111-8111-111111111111",
                    "tool_alias": "tool_0001",
                    "stage": "response",
                }
            )
        except Exception:
            self._invalid = True
            raise ToolExecutionContextUnavailable("tool_execution_receipt_invalid") from None
        self._receipt = receipt

    def record_effect(self, state):
        """Host adapter evidence cannot be downgraded by provider acknowledgement."""
        if self._closed or get_ident() != self._thread or state not in {"confirmed", "unknown"}:
            raise ToolExecutionContextUnavailable("tool_execution_effect_invalid")
        if self._effect != "unknown":
            self._effect = state

    def receipt(self):
        if not self._closed or self._invalid or self._effect == "unknown" or self._receipt is None:
            return None
        receipt = dict(self._receipt)
        if self._effect == "confirmed":
            if receipt["effect_certainty"] == "no_effect":
                return {
                    "settlement": "failed",
                    "effect_certainty": "confirmed",
                    "failure_kind": "response_invalid",
                    "recovery": "stop",
                    "diagnostic_code": "response_invalid",
                }
            receipt["effect_certainty"] = "confirmed"
            if receipt["settlement"] == "failed":
                receipt["recovery"] = "stop"
        return receipt

    def close(self):
        if self._closed:
            return
        self._closed = True
        failures = []
        for service in (self._services or {}).values():
            try:
                service.close()
            except BaseException as exc:
                failures.append(exc)
        if failures:
            self._invalid = True
            raise ToolExecutionContextUnavailable("tool_execution_context_close_failed") from None

    def __repr__(self):
        return "<private typed-tool context state>"

    def __reduce__(self):
        raise TypeError("tool_execution_context_is_nonserializable")

    def __copy__(self):
        raise TypeError("tool_execution_context_is_identity_only")

    def __deepcopy__(self, memo):
        raise TypeError("tool_execution_context_is_identity_only")
