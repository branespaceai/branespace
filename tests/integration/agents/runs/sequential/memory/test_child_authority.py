from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.agents.runs.sequential.memory.preparation.child_authority import (
    SequentialMemoryChildAuthorityUnavailable,
    prepare_sequential_memory_child_authority,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    read_scoped_permission_grant_snapshot,
)
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_EMBED_PROVIDER_ID,
    MODEL_ID,
    MODEL_INFER_PROVIDER_ID,
    PROVIDER_ONE_PLUGIN_ID,
    RETENTION_MODEL_ID,
    _build_dependency_fixture,
)
from tests.support.memory.operations.operation_plans import _provider_id


class SequentialMemoryChildAuthorityTests(unittest.TestCase):
    def test_clean_home_derives_exact_settings_children_without_granting_them(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture, _ = _build_dependency_fixture(
                Path(temporary),
                with_memory_provider_database=True,
                with_retention_settings=True,
            )

            prepared = prepare_sequential_memory_child_authority(
                app_home=fixture.app_home,
                source_roots=(fixture.source_root,),
                runtime_snapshot=fixture.runtime,
                memory_plugin_id=PROVIDER_ONE_PLUGIN_ID,
                memory_recall_provider_id=_provider_id(1, "recall"),
                memory_observe_provider_id=_provider_id(1, "observe"),
                memory_scope_id="fixture.memory.scope.clean_home.v1",
            )

            self.assertEqual(
                tuple(requirement.kind for requirement in prepared.requirements),
                ("memory_retention", "memory_embedding"),
            )
            self.assertEqual(
                tuple(requirement.caller_plugin_id for requirement in prepared.requirements),
                (PROVIDER_ONE_PLUGIN_ID, PROVIDER_ONE_PLUGIN_ID),
            )
            self.assertEqual(
                tuple(requirement.capability_name for requirement in prepared.requirements),
                ("model.infer", "model.embed"),
            )
            self.assertEqual(
                tuple(requirement.provider_id for requirement in prepared.requirements),
                (MODEL_INFER_PROVIDER_ID, MODEL_EMBED_PROVIDER_ID),
            )
            self.assertEqual(
                tuple(requirement.model_id for requirement in prepared.requirements),
                (RETENTION_MODEL_ID, MODEL_ID),
            )
            records = read_scoped_permission_grant_snapshot(
                database_path(fixture.app_home),
                grants=tuple(
                    ScopedPermissionGrant(
                        caller_plugin_id=requirement.caller_plugin_id,
                        capability_name=requirement.capability_name,
                        risk_class=requirement.risk_class,
                        authority_scope_schema_id=requirement.authority_scope_schema_id,
                        authority_scope_digest=requirement.authority_scope_digest,
                    )
                    for requirement in prepared.requirements
                ),
            )
            self.assertEqual(records, (None, None))

    def test_bound_memory_pair_must_belong_to_the_exact_selected_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture, _ = _build_dependency_fixture(
                Path(temporary),
                with_memory_provider_database=True,
                with_retention_settings=True,
            )

            with self.assertRaises(SequentialMemoryChildAuthorityUnavailable):
                prepare_sequential_memory_child_authority(
                    app_home=fixture.app_home,
                    source_roots=(fixture.source_root,),
                    runtime_snapshot=fixture.runtime,
                    memory_plugin_id="ai.branespace.fixture.other_memory",
                    memory_recall_provider_id=_provider_id(1, "recall"),
                    memory_observe_provider_id=_provider_id(1, "observe"),
                    memory_scope_id="fixture.memory.scope.clean_home.v1",
                )


if __name__ == "__main__":
    unittest.main()
