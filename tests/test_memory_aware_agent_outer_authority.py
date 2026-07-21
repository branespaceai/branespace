from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.agent_runs.memory_aware_authority import (
    _AgentRunMemoryAwareAuthorityState,
    _inspect_agent_run_memory_aware_outer_authority,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agent_runs import (
    AGENT_RUN_CAPABILITY_NAME,
    AgentRunInitiator,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory_aware_agent_runs import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantService,
)
from tests import test_memory_aware_agent_outer_prebinding as fixtures
from tests.test_memory_aware_agent_outer_invocation_custody import (
    _zero_lane_authority_scope,
)


class MemoryAwareAgentOuterAuthorityTests(unittest.TestCase):
    def test_local_operator_requires_only_the_exact_final_model_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fixtures._build_fixture(Path(tmpdir))
            try:
                binding = fixtures._zero_lane_binding(fixture)
                authority_scope = _zero_lane_authority_scope(fixture, binding)
                initiator = AgentRunInitiator.for_local_operator(
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN
                )

                self.assertIs(
                    _inspect_agent_run_memory_aware_outer_authority(
                        app_home=fixture.app_home,
                        binding=binding,
                        authority_scope=authority_scope,
                        initiator=initiator,
                    ),
                    _AgentRunMemoryAwareAuthorityState.DENIED,
                )
                _grant_scope(
                    fixture.app_home,
                    caller_plugin_id=fixtures.AGENT_PLUGIN_ID,
                    capability_name=MODEL_INFER_CAPABILITY_NAME,
                    scope=ModelInferenceAuthorityScope.from_payload(
                        authority_scope.payload["model_authority_scope"]
                    ),
                )
                self.assertIs(
                    _inspect_agent_run_memory_aware_outer_authority(
                        app_home=fixture.app_home,
                        binding=binding,
                        authority_scope=authority_scope,
                        initiator=initiator,
                    ),
                    _AgentRunMemoryAwareAuthorityState.READY,
                )
            finally:
                asyncio.run(fixture.mounted_runtime.stop())

    def test_plugin_initiator_requires_composite_and_final_model_grants(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fixtures._build_fixture(Path(tmpdir))
            try:
                binding = fixtures._zero_lane_binding(fixture)
                authority_scope = _zero_lane_authority_scope(fixture, binding)
                caller_plugin_id = "fixture.memory_aware.caller"
                initiator = AgentRunInitiator.for_plugin(caller_plugin_id)
                _grant_scope(
                    fixture.app_home,
                    caller_plugin_id=fixtures.AGENT_PLUGIN_ID,
                    capability_name=MODEL_INFER_CAPABILITY_NAME,
                    scope=ModelInferenceAuthorityScope.from_payload(
                        authority_scope.payload["model_authority_scope"]
                    ),
                )

                self.assertIs(
                    _inspect_agent_run_memory_aware_outer_authority(
                        app_home=fixture.app_home,
                        binding=binding,
                        authority_scope=authority_scope,
                        initiator=initiator,
                    ),
                    _AgentRunMemoryAwareAuthorityState.DENIED,
                )
                _grant_scope(
                    fixture.app_home,
                    caller_plugin_id=caller_plugin_id,
                    capability_name=AGENT_RUN_CAPABILITY_NAME,
                    scope=authority_scope,
                )
                self.assertIs(
                    _inspect_agent_run_memory_aware_outer_authority(
                        app_home=fixture.app_home,
                        binding=binding,
                        authority_scope=authority_scope,
                        initiator=initiator,
                    ),
                    _AgentRunMemoryAwareAuthorityState.READY,
                )
            finally:
                asyncio.run(fixture.mounted_runtime.stop())


def _grant_scope(
    app_home: Path,
    *,
    caller_plugin_id: str,
    capability_name: str,
    scope: AgentRunMemoryAwareAuthorityScope | ModelInferenceAuthorityScope,
) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).grant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope=scope.payload,
            authority_scope_digest=scope.digest,
            actor_id=None,
        )


def _revoke_scope(
    app_home: Path,
    *,
    caller_plugin_id: str,
    capability_name: str,
    scope: AgentRunMemoryAwareAuthorityScope | ModelInferenceAuthorityScope,
) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).revoke(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope_digest=scope.digest,
            actor_id=None,
        )


if __name__ == "__main__":
    unittest.main()
