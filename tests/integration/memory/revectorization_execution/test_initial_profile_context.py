"""The profile Observe path captures preparation without granting SQL access."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
)
from branespace.app.services.memory.operation_invocations.fanout_execution import (
    _invoke_memory_observe_profile_plan,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner
from tests.support.memory.operations import operation_plans
from tests.support.memory.profiles.profile_coordination import _build_join_fixture, _prepare_joined
from tests.support.memory.profiles.profile_fanout import _grant_plan_authorities


class InitialProfileContextTests(unittest.TestCase):
    def exercise(self, *, interrupted):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        original = operation_plans._runtime_source

        def source(**kwargs):
            text = original(**kwargs).replace("async def handle_observe", "def handle_observe", 1)
            fail = ""
            if interrupted and kwargs["provider_number"] == 2:
                fail = '\n    raise RuntimeError("synthetic interruption after reservation")'
            body = (
                """    context.provider_database.with_transaction(lambda view: view.reserve())
"""
                + fail
                + """
    context.provider_database.with_transaction(lambda view: view.decline())
    return {"schema_version": 1, "disposition": "declined"}"""
            )
            return text.replace(
                '    return {"schema_version": 1, "disposition": "declined"}', body, 1
            )

        with patch.object(operation_plans, "_runtime_source", side_effect=source):
            joined = _build_join_fixture(root, recall_count=0, observe_count=2)
        self.addCleanup(lambda: asyncio.run(joined.fixture.mounted_runtime.stop()))
        _grant_plan_authorities(joined)
        recall, observe = _prepare_joined(joined)
        self.addCleanup(recall._revoke)
        self.addCleanup(observe._revoke)
        envelope = _seal_memory_observe_envelope(
            text_inputs=("Synthetic profile observation",), causal_exclusion_id=str(uuid4())
        )
        result = _invoke_memory_observe_profile_plan(
            app_home=joined.fixture.memory.app_home,
            plugin_source_roots=(joined.fixture.memory.source_root,),
            mounted_runtime=joined.fixture.mounted_runtime,
            prepared_owner=observe,
            envelope=envelope,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            vault=None,
            revalidate_outer_flow=lambda: None,
        )
        self.assertEqual(result.fanout_state, "outcome_unknown" if interrupted else "completed")
        self.assertEqual(
            tuple(lane.lane_state for lane in result.lanes),
            ("outcome_unknown" if interrupted else "observed", "observed"),
        )
        provider = select_core_storage(joined.fixture.memory.app_home).conversation_storage()
        with provider.session(readonly=True) as session, session.read_snapshot():
            for ordinal, participant in enumerate(joined.observe_admitted.plan.participants):
                owner = MemoryCorpusOwner(
                    participant.provider.provider_plugin_id,
                    participant.selection.memory_scope.memory_scope_id,
                )
                receipt = session.memory_corpus.read_receipt(
                    owner=owner, observation_id=envelope.observation_id
                )
                self.assertEqual(
                    receipt.disposition, "reserved" if interrupted and ordinal == 0 else "declined"
                )
                self.assertIsNone(session.memory_corpus.snapshot(owner=owner).generation)
                self.assertFalse(
                    (
                        joined.fixture.memory.app_home
                        / "data"
                        / "plugins"
                        / owner.plugin_id
                        / "plugin.sqlite3"
                    ).exists()
                )

    def test_profile_observers_publish_only_to_the_selected_database(self):
        self.exercise(interrupted=False)

    def test_interrupted_profile_observer_keeps_unknown_and_allows_the_next_lane(self):
        self.exercise(interrupted=True)
