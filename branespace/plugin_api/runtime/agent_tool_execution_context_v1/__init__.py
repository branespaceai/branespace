"""Opt-in typed-tool invocation context. Implementing this protocol grants no authority."""

from collections.abc import Mapping
from typing import Any, Protocol

__all__ = ("AgentToolExecutionContextV1",)


class AgentToolExecutionContextV1(Protocol):
    def invoke(self, service_id: str, payload: Mapping[str, Any], /) -> Mapping[str, Any]:
        """Call one exact host-prepared, declared service within this invocation."""
        ...

    def complete(self, receipt: Mapping[str, Any], /) -> None:
        """Acknowledge the outcome once; durable settlement occurs after callback return.

        The closed receipt has settlement, effect_certainty, failure_kind,
        recovery and diagnostic_code fields from the tool observation grammar.
        It is trusted provider acknowledgement, not a claim of OS containment.
        """
        ...
