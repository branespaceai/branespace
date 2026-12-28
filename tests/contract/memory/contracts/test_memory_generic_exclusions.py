from __future__ import annotations

import unittest
from pathlib import Path

from branespace.app.services.extensions.runtime import ProviderHandlerReference
from branespace.app.services.governance.capabilities.invocation_envelopes import (
    prepare_capability_invocation_envelope,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    inspect_capability_invocation_preflight,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    invoke_capability_provider_with_trace,
)
from branespace.app.services.governance.capabilities.invocations import (
    invoke_capability_provider,
    invoke_prepared_capability_provider,
)
from branespace.app.services.governance.capabilities.invocations import (
    queries as invocation_queries,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
)
from branespace.kernel.domain.memory.memory_management import (
    MEMORY_ITEM_FORGET_CAPABILITY_NAME,
    MEMORY_ITEMS_QUERY_CAPABILITY_NAME,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
)
from tests.support.capabilities.generic_exclusions import (
    GenericInvocationFixture,
)
from tests.support.substrate.home import sqlite_storage_provider

TYPED_CAPABILITY_NAMES = (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MEMORY_ITEMS_QUERY_CAPABILITY_NAME,
    MEMORY_ITEM_FORGET_CAPABILITY_NAME,
)
OTHER_CAPABILITY_NAME = "fixture.echo"
CALLER_PLUGIN_ID = "ai.example.caller"
PROVIDER_ID = "ai.example.excluded"
PROVIDER_PLUGIN_ID = "ai.example.excluded_plugin"
INVALID_COMMAND_ORIGIN = "plugin.runtime"


def generic_unsupported_reason(capability_name: str) -> str:
    return f"{capability_name} is not available through generic capability invocation."


_INVOCATION = GenericInvocationFixture(
    invocation_id="forged-excluded-invocation",
    caller_plugin_id=CALLER_PLUGIN_ID,
    provider_id=PROVIDER_ID,
    provider_plugin_id=PROVIDER_PLUGIN_ID,
)


class TypedCapabilityGenericExclusionTests(unittest.TestCase):
    def test_invalid_origin_wins_across_generic_excluded_entry_points(self) -> None:
        for capability_name in TYPED_CAPABILITY_NAMES:
            preflight = inspect_capability_invocation_preflight(
                home=Path("/must/not/be/resolved"),
                caller_plugin_id=" padded caller ",
                capability_name=capability_name,
                command_origin=INVALID_COMMAND_ORIGIN,
                provider_id=" padded provider ",
            )
            envelope = prepare_capability_invocation_envelope(
                home=Path("/must/not/be/resolved"),
                caller_plugin_id=" padded caller ",
                capability_name=capability_name,
                command_origin=INVALID_COMMAND_ORIGIN,
                payload=object(),
                provider_id=" padded provider ",
            )
            direct = invoke_capability_provider(
                storage_provider=object(),
                home=Path("/must/not/be/resolved"),
                caller_plugin_id=" padded caller ",
                capability_name=capability_name,
                command_origin=INVALID_COMMAND_ORIGIN,
                payload=object(),
                provider_id=" padded provider ",
            )
            prepared = _INVOCATION.prepared(
                preparation_capability_name=capability_name,
                command_origin=INVALID_COMMAND_ORIGIN,
            )
            prepared_result = invoke_prepared_capability_provider(prepared)
            raw_prepared = _INVOCATION.prepared(
                preparation_capability_name=OTHER_CAPABILITY_NAME,
                request_capability_name=capability_name,
                selected_capability_name=OTHER_CAPABILITY_NAME,
                command_origin=INVALID_COMMAND_ORIGIN,
            )
            raw_handler_result = invocation_queries.invoke_provider_handler(
                preparation=raw_prepared.preparation,
                request_envelope=raw_prepared.request_envelope,
                handler_ref=ProviderHandlerReference(
                    provider_id=PROVIDER_ID,
                    provider_plugin_id=PROVIDER_PLUGIN_ID,
                    capability_name=OTHER_CAPABILITY_NAME,
                    handler=lambda _request: {"unexpected": True},
                ),
                plugin_source_roots=(),
                vault=None,
            )
            traced = invoke_capability_provider_with_trace(
                storage_provider=sqlite_storage_provider(Path("/must/not/be/resolved")),
                home=Path("/must/not/be/resolved"),
                caller_plugin_id=" padded caller ",
                capability_name=capability_name,
                command_origin=INVALID_COMMAND_ORIGIN,
                payload=object(),
                provider_id=" padded provider ",
            )

            for result_reason in (
                preflight.preflight_reason,
                envelope.preparation_reason,
                direct.invocation_reason,
                prepared_result.invocation_reason,
                raw_handler_result.invocation_reason,
                traced.invocation_result.invocation_reason,
            ):
                with self.subTest(
                    capability_name=capability_name,
                    result_reason=result_reason,
                ):
                    self.assertIn(
                        f"not allowed from origin {INVALID_COMMAND_ORIGIN}",
                        result_reason,
                    )
                    self.assertNotEqual(
                        result_reason,
                        generic_unsupported_reason(capability_name),
                    )


if __name__ == "__main__":
    unittest.main()
