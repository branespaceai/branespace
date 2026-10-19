from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
)
from branespace.app.services.memory.operation_coordination.active_generation.custody_types import (
    _MemoryObserveProfileLaneExecutionCustody,
    _MemoryRecallProfileLaneExecutionCustody,
)
from branespace.app.services.memory.operation_coordination.plans import (
    preparation as memory_plan_preparation,
)
from branespace.app.services.memory.operation_coordination.plans import (
    runtime_evidence as memory_plan_runtime_evidence,
)
from branespace.app.services.memory.operation_invocations import (
    fanout_execution,
    fanout_types,
    observe_context,
    observe_context_values,
    observe_execution,
    observe_outcomes,
    recall_context,
    recall_execution,
    recall_outcomes,
)
from branespace.app.services.memory.operation_invocations.fanout_execution import (
    _invoke_memory_observe_profile_plan,
    _invoke_memory_recall_profile_plan,
)
from branespace.data_layer.sqlite.database.manager import (
    database_path,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OBSERVE_PERSISTENCE_DENIED_REASON,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    MEMORY_RECALL_REVEAL_DENIED_REASON,
)
from tests.support.memory.operations import operation_plans as plan_fixtures
from tests.support.memory.profiles import profile_scoped_callers as profile_fixtures
from tests.support.memory.profiles.profile_coordination import (
    _prepare_joined,
)
from tests.support.memory.profiles.profile_fanout import (
    _build_profile_fixture,
    _grant_plan_authorities,
    _marker,
    _memory_events,
    _memory_events_at,
    _read_corpus_items,
    _seed_corpus_item,
)
from tests.support.memory.providers.provider_database import _grant_exact_authority
from tests.support.substrate.home import initialized_home

_PROMPT_SENTINEL = "profile Memory prompt sentinel 8cb7f"
_INTENT_FIELDS = frozenset(
    {
        "activated_manifest_digest",
        "authority_scope_digest",
        "authority_scope_schema_id",
        "binding_digest",
        "binding_schema_id",
        "capability_name",
        "contract_digest",
        "contract_id",
        "contract_steward_plugin_id",
        "operation_id",
        "parent_operation_id",
        "payload_persisted",
        "provider_ordinal",
        "provider_required",
        "response_data_persisted",
        "runtime_artifact_revision",
        "schema_version",
        "selected_provider_id",
        "selected_provider_plugin_id",
    }
)
_OUTCOME_FIELDS = _INTENT_FIELDS | {
    "observe_disposition",
    "outcome_reason",
    "outcome_state",
    "recall_item_count",
}
_FORBIDDEN_SEMANTIC_FIELDS = frozenset(
    {
        "content",
        "content_hash",
        "embedding",
        "handle",
        "private_id",
        "prompt",
        "rank",
        "score",
        "text",
        "vector",
    }
)


class _PrimaryFatal(BaseException):
    pass


class _CleanupFatal(BaseException):
    pass


class MemoryProfileOperationFanoutTests(unittest.TestCase):
    def test_zero_lane_profile_fanouts_are_valid_and_effect_free(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=0,
            )
            recall = observe = None
            outer_calls = 0

            def outer() -> None:
                nonlocal outer_calls
                outer_calls += 1

            try:
                recall, observe = _prepare_joined(joined)
                with _forbid_generic_memory_seams():
                    recall_result = _invoke_memory_recall_profile_plan(
                        app_home=joined.fixture.memory.app_home,
                        plugin_source_roots=(joined.fixture.memory.source_root,),
                        mounted_runtime=joined.fixture.mounted_runtime,
                        prepared_owner=recall,
                        text_inputs=(_PROMPT_SENTINEL,),
                        parent_operation_id=str(uuid4()),
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=None,
                        revalidate_outer_flow=outer,
                    )
                    observe_result = _invoke_memory_observe_profile_plan(
                        app_home=joined.fixture.memory.app_home,
                        plugin_source_roots=(joined.fixture.memory.source_root,),
                        mounted_runtime=joined.fixture.mounted_runtime,
                        prepared_owner=observe,
                        envelope=_seal_memory_observe_envelope(
                            text_inputs=(_PROMPT_SENTINEL,),
                            causal_exclusion_id=str(uuid4()),
                        ),
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=None,
                        revalidate_outer_flow=outer,
                    )
                    repeated_recall = _invoke_memory_recall_profile_plan(
                        app_home=joined.fixture.memory.app_home,
                        plugin_source_roots=(joined.fixture.memory.source_root,),
                        mounted_runtime=joined.fixture.mounted_runtime,
                        prepared_owner=recall,
                        text_inputs=(_PROMPT_SENTINEL,),
                        parent_operation_id=str(uuid4()),
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=None,
                        revalidate_outer_flow=outer,
                    )
                    repeated_observe = _invoke_memory_observe_profile_plan(
                        app_home=joined.fixture.memory.app_home,
                        plugin_source_roots=(joined.fixture.memory.source_root,),
                        mounted_runtime=joined.fixture.mounted_runtime,
                        prepared_owner=observe,
                        envelope=_seal_memory_observe_envelope(
                            text_inputs=(_PROMPT_SENTINEL,),
                            causal_exclusion_id=str(uuid4()),
                        ),
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=None,
                        revalidate_outer_flow=outer,
                    )
                self.assertEqual(recall_result.fanout_state, "succeeded")
                self.assertEqual(recall_result.lanes, ())
                self.assertEqual(recall_result.items, ())
                self.assertEqual(observe_result.fanout_state, "completed")
                self.assertEqual(observe_result.lanes, ())
                self.assertEqual(repeated_recall.fanout_state, "unavailable")
                self.assertEqual(repeated_recall.lanes, ())
                self.assertEqual(repeated_observe.fanout_state, "unavailable")
                self.assertEqual(repeated_observe.lanes, ())
                self.assertEqual(outer_calls, 0)
                self.assertEqual(_memory_events(joined), ())
                self.assertEqual(
                    profile_fixtures._total_memory_provider_calls(joined.fixture),
                    0,
                )
            finally:
                _revoke_no_raise(recall, observe)
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_two_provider_observe_then_recall_uses_isolated_selected_corpora(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=2,
                observe_count=2,
            )
            recall = observe = None
            try:
                _grant_plan_authorities(joined)
                recall, observe = _prepare_joined(joined)
                envelope = _seal_memory_observe_envelope(
                    text_inputs=(_PROMPT_SENTINEL,),
                    causal_exclusion_id=str(uuid4()),
                )
                recall_parent_id = str(uuid4())
                with _forbid_generic_memory_seams():
                    observe_result = _invoke_memory_observe_profile_plan(
                        app_home=joined.fixture.memory.app_home,
                        plugin_source_roots=(joined.fixture.memory.source_root,),
                        mounted_runtime=joined.fixture.mounted_runtime,
                        prepared_owner=observe,
                        envelope=envelope,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=None,
                        revalidate_outer_flow=lambda: None,
                    )
                    recall_result = _invoke_memory_recall_profile_plan(
                        app_home=joined.fixture.memory.app_home,
                        plugin_source_roots=(joined.fixture.memory.source_root,),
                        mounted_runtime=joined.fixture.mounted_runtime,
                        prepared_owner=recall,
                        text_inputs=(_PROMPT_SENTINEL,),
                        parent_operation_id=recall_parent_id,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=None,
                        revalidate_outer_flow=lambda: None,
                    )

                self.assertEqual(observe_result.fanout_state, "completed")
                self.assertEqual(
                    tuple(lane.lane_state for lane in observe_result.lanes),
                    ("observed", "observed"),
                )
                self.assertEqual(recall_result.fanout_state, "succeeded")
                self.assertEqual(
                    tuple(lane.lane_state for lane in recall_result.lanes),
                    ("contributed", "contributed"),
                )
                expected_items = tuple(_marker(provider_number) for provider_number in (1, 2))
                self.assertEqual(
                    tuple(item.text for item in recall_result.items),
                    expected_items,
                )
                self.assertEqual(
                    tuple(item.participant_ordinal for item in recall_result.items),
                    (0, 1),
                )
                self.assertNotIn(_PROMPT_SENTINEL, repr(recall_result))
                for marker in expected_items:
                    self.assertNotIn(marker, repr(recall_result))

                for participant in joined.observe_admitted.plan.participants:
                    provider_number = _provider_number(participant.provider.provider_plugin_id)
                    self.assertEqual(
                        _read_corpus_items(
                            joined,
                            participant.provider.provider_plugin_id,
                        ),
                        (_marker(provider_number),),
                    )

                events = _memory_events(joined)
                self.assertEqual(len(events), 8)
                self.assertEqual(
                    tuple(event.event_type for event in events),
                    (
                        MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                        MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                    )
                    * 4,
                )
                _assert_closed_metadata_only_events(self, events)
                for intent, outcome in zip(events[::2], events[1::2], strict=True):
                    self.assertEqual(
                        intent.payload["operation_id"],
                        outcome.payload["operation_id"],
                    )
                    self.assertEqual(
                        intent.payload["parent_operation_id"],
                        outcome.payload["parent_operation_id"],
                    )
                    self.assertEqual(
                        intent.payload["provider_ordinal"],
                        outcome.payload["provider_ordinal"],
                    )
                    self.assertEqual(
                        str(UUID(intent.payload["operation_id"])),
                        intent.payload["operation_id"],
                    )
                self.assertEqual(
                    tuple(event.payload["parent_operation_id"] for event in events[:4]),
                    (envelope.causal_exclusion_id,) * 4,
                )
                self.assertEqual(
                    tuple(event.payload["parent_operation_id"] for event in events[4:]),
                    (recall_parent_id,) * 4,
                )
                self.assertEqual(
                    tuple(event.payload["operation_id"] for event in events[::2]),
                    tuple(
                        lane.lane_operation_id
                        for lane in (*observe_result.lanes, *recall_result.lanes)
                    ),
                )
                self.assertEqual(
                    len({event.payload["operation_id"] for event in events[::2]}),
                    4,
                )
                core_bytes = database_path(joined.fixture.memory.app_home).read_bytes()
                self.assertNotIn(_PROMPT_SENTINEL.encode(), core_bytes)
                for marker in expected_items:
                    self.assertTrue(marker.encode() in core_bytes)
                    self.assertFalse(any(marker in repr(event.payload) for event in events))
            finally:
                _revoke_no_raise(recall, observe)
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_no_persistence_observe_records_only_the_omission_outcome(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=1,
                no_persistence_observe=True,
            )
            recall = observe = None
            outer_calls = 0

            def outer() -> None:
                nonlocal outer_calls
                outer_calls += 1

            forbidden = AssertionError("no-persistence lane reached a semantic facet")
            try:
                recall, observe = _prepare_joined(joined)
                recall._revoke()
                recall = None
                with (
                    _forbid_generic_memory_seams(),
                    patch.object(
                        observe_execution,
                        "_prepare_memory_observe_profile_database_facet",
                        side_effect=forbidden,
                    ) as prepare_database,
                    patch.object(
                        observe_execution,
                        "_open_memory_profile_operation_database_facet",
                        side_effect=forbidden,
                    ) as open_database,
                    patch.object(
                        observe_execution,
                        "_record_memory_operation_intent",
                        side_effect=forbidden,
                    ) as record_intent,
                    patch.object(
                        observe_execution,
                        "_retention_inference_child",
                        side_effect=forbidden,
                    ) as retention_child,
                    patch.object(
                        observe_execution,
                        "_document_embedding_child",
                        side_effect=forbidden,
                    ) as embedding_child,
                ):
                    result = _invoke_memory_observe_profile_plan(
                        app_home=joined.fixture.memory.app_home,
                        plugin_source_roots=(joined.fixture.memory.source_root,),
                        mounted_runtime=joined.fixture.mounted_runtime,
                        prepared_owner=observe,
                        envelope=_seal_memory_observe_envelope(
                            text_inputs=(_PROMPT_SENTINEL,),
                            causal_exclusion_id=str(uuid4()),
                        ),
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=None,
                        revalidate_outer_flow=outer,
                    )

                self.assertEqual(result.fanout_state, "completed")
                self.assertEqual(len(result.lanes), 1)
                self.assertEqual(result.lanes[0].lane_state, "persistence_denied")
                self.assertEqual(outer_calls, 0)
                self.assertEqual(
                    profile_fixtures._total_memory_provider_calls(joined.fixture),
                    0,
                )
                for mock in (
                    prepare_database,
                    open_database,
                    record_intent,
                    retention_child,
                    embedding_child,
                ):
                    mock.assert_not_called()
                events = _memory_events(joined)
                self.assertEqual(len(events), 1)
                self.assertEqual(
                    events[0].event_type,
                    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                )
                self.assertEqual(events[0].payload["outcome_state"], "omitted")
                self.assertEqual(
                    events[0].payload["outcome_reason"],
                    MEMORY_OBSERVE_PERSISTENCE_DENIED_REASON,
                )
                _assert_closed_metadata_only_events(self, events)
                self.assertNotIn(
                    _PROMPT_SENTINEL.encode(),
                    database_path(joined.fixture.memory.app_home).read_bytes(),
                )
            finally:
                _revoke_no_raise(recall, observe)
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_observe_unknown_is_sticky_while_the_next_observer_runs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=2,
                observe_behaviors={2: "commit_then_raise"},
            )
            recall = observe = None
            try:
                _grant_plan_authorities(joined)
                recall, observe = _prepare_joined(joined)
                recall._revoke()
                recall = None
                with _forbid_generic_memory_seams():
                    result = _invoke_memory_observe_profile_plan(
                        app_home=joined.fixture.memory.app_home,
                        plugin_source_roots=(joined.fixture.memory.source_root,),
                        mounted_runtime=joined.fixture.mounted_runtime,
                        prepared_owner=observe,
                        envelope=_seal_memory_observe_envelope(
                            text_inputs=(_PROMPT_SENTINEL,),
                            causal_exclusion_id=str(uuid4()),
                        ),
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=None,
                        revalidate_outer_flow=lambda: None,
                    )

                self.assertEqual(result.fanout_state, "outcome_unknown")
                self.assertEqual(
                    tuple(lane.lane_state for lane in result.lanes),
                    ("outcome_unknown", "observed"),
                )
                for participant in joined.observe_admitted.plan.participants:
                    number = _provider_number(participant.provider.provider_plugin_id)
                    self.assertEqual(
                        _read_corpus_items(
                            joined,
                            participant.provider.provider_plugin_id,
                        ),
                        (_marker(number),),
                    )
                self.assertEqual(
                    profile_fixtures._total_memory_provider_calls(joined.fixture),
                    2,
                )
            finally:
                _revoke_no_raise(recall, observe)
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_no_persistence_observe_cannot_write_to_a_foreign_core_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            joined = _build_profile_fixture(
                root / "owner",
                recall_count=0,
                observe_count=1,
                no_persistence_observe=True,
            )
            foreign_home = initialized_home(root / "foreign")
            recall = observe = None
            try:
                recall, observe = _prepare_joined(joined)
                recall._revoke()
                recall = None
                with _forbid_generic_memory_seams():
                    result = _invoke_memory_observe_profile_plan(
                        app_home=foreign_home,
                        plugin_source_roots=(joined.fixture.memory.source_root,),
                        mounted_runtime=joined.fixture.mounted_runtime,
                        prepared_owner=observe,
                        envelope=_seal_memory_observe_envelope(
                            text_inputs=(_PROMPT_SENTINEL,),
                            causal_exclusion_id=str(uuid4()),
                        ),
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=None,
                        revalidate_outer_flow=lambda: None,
                    )

                self.assertEqual(result.fanout_state, "completed")
                self.assertEqual(len(result.lanes), 1)
                self.assertEqual(result.lanes[0].lane_state, "failed")
                self.assertEqual(result.lanes[0].invocation_state, "unavailable")
                self.assertEqual(_memory_events(joined), ())
                self.assertEqual(_memory_events_at(foreign_home), ())
                self.assertEqual(
                    profile_fixtures._total_memory_provider_calls(joined.fixture),
                    0,
                )
            finally:
                _revoke_no_raise(recall, observe)
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_recall_required_and_optional_failure_policy_is_preserved(self) -> None:
        cases = (
            ("optional", {2: "raise"}, "succeeded", ("contributed", "optional_failed")),
            ("required", {1: "raise"}, "failed", ("failed", "unattempted")),
        )
        for name, behaviors, fanout_state, lane_states in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmpdir:
                joined = _build_profile_fixture(
                    Path(tmpdir),
                    recall_count=2,
                    observe_count=0,
                    recall_behaviors=behaviors,
                )
                recall = observe = None
                try:
                    for participant in joined.recall_admitted.plan.participants:
                        _seed_corpus_item(
                            joined,
                            participant.provider.provider_plugin_id,
                            _marker(_provider_number(participant.provider.provider_plugin_id)),
                        )
                        _grant_exact_authority(joined, participant)
                    recall, observe = _prepare_joined(joined)
                    observe._revoke()
                    observe = None
                    with _forbid_generic_memory_seams():
                        result = _invoke_memory_recall_profile_plan(
                            app_home=joined.fixture.memory.app_home,
                            plugin_source_roots=(joined.fixture.memory.source_root,),
                            mounted_runtime=joined.fixture.mounted_runtime,
                            prepared_owner=recall,
                            text_inputs=(_PROMPT_SENTINEL,),
                            parent_operation_id=str(uuid4()),
                            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                            vault=None,
                            revalidate_outer_flow=lambda: None,
                        )

                    self.assertEqual(result.fanout_state, fanout_state)
                    self.assertEqual(
                        tuple(lane.lane_state for lane in result.lanes),
                        lane_states,
                    )
                    if name == "optional":
                        self.assertEqual(
                            tuple(item.text for item in result.items),
                            (_marker(1),),
                        )
                    else:
                        self.assertEqual(result.items, ())
                        self.assertFalse(joined.fixture.memory.call_logs[1].exists())
                finally:
                    _revoke_no_raise(recall, observe)
                    asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_stale_optional_observer_does_not_poison_later_healthy_observer(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=2,
            )
            recall = observe = None
            outer_calls = 0

            def disable_optional_provider() -> None:
                nonlocal outer_calls
                outer_calls += 1
                if outer_calls == 1:
                    disable_plugin(
                        home=joined.fixture.memory.app_home,
                        plugin_id=plan_fixtures.PROVIDER_TWO_PLUGIN_ID,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    )

            try:
                _grant_plan_authorities(joined)
                recall, observe = _prepare_joined(joined)
                recall._revoke()
                recall = None
                with _forbid_generic_memory_seams():
                    result = _invoke_memory_observe_profile_plan(
                        app_home=joined.fixture.memory.app_home,
                        plugin_source_roots=(joined.fixture.memory.source_root,),
                        mounted_runtime=joined.fixture.mounted_runtime,
                        prepared_owner=observe,
                        envelope=_seal_memory_observe_envelope(
                            text_inputs=(_PROMPT_SENTINEL,),
                            causal_exclusion_id=str(uuid4()),
                        ),
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=None,
                        revalidate_outer_flow=disable_optional_provider,
                    )

                self.assertEqual(result.fanout_state, "completed")
                self.assertEqual(
                    tuple(lane.lane_state for lane in result.lanes),
                    ("failed", "observed"),
                )
                self.assertEqual(result.lanes[0].invocation_state, "unavailable")
                self.assertEqual(
                    _read_corpus_items(
                        joined,
                        plan_fixtures.PROVIDER_ONE_PLUGIN_ID,
                    ),
                    (_marker(1),),
                )
                self.assertEqual(
                    _read_corpus_items(
                        joined,
                        plan_fixtures.PROVIDER_TWO_PLUGIN_ID,
                    ),
                    (),
                )
            finally:
                _revoke_no_raise(recall, observe)
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_profile_owner_loss_stops_recall_and_discards_prior_items(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=2,
                observe_count=0,
            )
            recall = observe = None
            try:
                for participant in joined.recall_admitted.plan.participants:
                    number = _provider_number(participant.provider.provider_plugin_id)
                    _seed_corpus_item(
                        joined,
                        participant.provider.provider_plugin_id,
                        _marker(number),
                    )
                    _grant_exact_authority(joined, participant)
                recall, observe = _prepare_joined(joined)
                observe._revoke()
                observe = None
                invoke = fanout_execution._invoke_memory_recall_profile_participant

                def invoke_then_revoke_owner(**arguments: object):
                    result = invoke(**arguments)  # type: ignore[arg-type]
                    participant = arguments["participant"]
                    if participant.selection.participant_ordinal == 0:  # type: ignore[union-attr]
                        arguments["prepared_owner"]._revoke()  # type: ignore[union-attr]
                    return result

                with (
                    _forbid_generic_memory_seams(),
                    patch.object(
                        fanout_execution,
                        "_invoke_memory_recall_profile_participant",
                        side_effect=invoke_then_revoke_owner,
                    ),
                ):
                    result = _invoke_memory_recall_profile_plan(
                        app_home=joined.fixture.memory.app_home,
                        plugin_source_roots=(joined.fixture.memory.source_root,),
                        mounted_runtime=joined.fixture.mounted_runtime,
                        prepared_owner=recall,
                        text_inputs=(_PROMPT_SENTINEL,),
                        parent_operation_id=str(uuid4()),
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=None,
                        revalidate_outer_flow=lambda: None,
                    )

                self.assertEqual(result.fanout_state, "unavailable")
                self.assertEqual(
                    tuple(lane.lane_state for lane in result.lanes),
                    ("contributed", "unattempted"),
                )
                self.assertEqual(result.items, ())
                self.assertEqual(
                    profile_fixtures._total_memory_provider_calls(joined.fixture),
                    1,
                )
            finally:
                _revoke_no_raise(recall, observe)
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_outer_denial_marks_every_recall_lane_unattempted(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=2,
                observe_count=0,
            )
            recall = observe = None
            try:
                for participant in joined.recall_admitted.plan.participants:
                    _grant_exact_authority(joined, participant)
                recall, observe = _prepare_joined(joined)
                observe._revoke()
                observe = None
                with _forbid_generic_memory_seams():
                    result = _invoke_memory_recall_profile_plan(
                        app_home=joined.fixture.memory.app_home,
                        plugin_source_roots=(joined.fixture.memory.source_root,),
                        mounted_runtime=joined.fixture.mounted_runtime,
                        prepared_owner=recall,
                        text_inputs=(_PROMPT_SENTINEL,),
                        parent_operation_id=str(uuid4()),
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=None,
                        revalidate_outer_flow=lambda: "authority_denied",
                    )

                self.assertEqual(result.fanout_state, "authority_denied")
                self.assertEqual(
                    tuple(lane.lane_state for lane in result.lanes),
                    ("unattempted", "unattempted"),
                )
                self.assertEqual(result.items, ())
                self.assertEqual(_memory_events(joined), ())
                self.assertEqual(
                    profile_fixtures._total_memory_provider_calls(joined.fixture),
                    0,
                )
            finally:
                _revoke_no_raise(recall, observe)
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_recall_revocation_after_provider_read_blocks_final_reveal(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
                recall_behaviors={1: "signal_after_read"},
            )
            recall = observe = None
            signal_path = joined.fixture.memory.call_logs[0].with_name("reveal.signal")
            try:
                participant = joined.recall_admitted.plan.participants[0]
                _seed_corpus_item(
                    joined,
                    participant.provider.provider_plugin_id,
                    _marker(1),
                )
                _grant_exact_authority(joined, participant)
                recall, observe = _prepare_joined(joined)
                observe._revoke()
                observe = None
                with _forbid_generic_memory_seams():
                    result = _invoke_memory_recall_profile_plan(
                        app_home=joined.fixture.memory.app_home,
                        plugin_source_roots=(joined.fixture.memory.source_root,),
                        mounted_runtime=joined.fixture.mounted_runtime,
                        prepared_owner=recall,
                        text_inputs=(_PROMPT_SENTINEL,),
                        parent_operation_id=str(uuid4()),
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=None,
                        revalidate_outer_flow=lambda: (
                            "authority_denied" if signal_path.exists() else None
                        ),
                    )

                self.assertTrue(signal_path.is_file())
                self.assertEqual(result.fanout_state, "authority_denied")
                self.assertEqual(result.lanes[0].lane_state, "failed")
                self.assertEqual(
                    result.lanes[0].invocation_state,
                    "reveal_denied",
                )
                self.assertEqual(result.items, ())
                events = _memory_events(joined)
                self.assertEqual(len(events), 2)
                self.assertEqual(
                    events[-1].payload["outcome_reason"],
                    MEMORY_RECALL_REVEAL_DENIED_REASON,
                )
                _assert_closed_metadata_only_events(self, events)
            finally:
                _revoke_no_raise(recall, observe)
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_primary_base_exception_survives_release_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
            )
            recall = observe = None
            primary = _PrimaryFatal()
            cleanup = _CleanupFatal()
            try:
                _grant_exact_authority(
                    joined,
                    joined.recall_admitted.plan.participants[0],
                )
                recall, observe = _prepare_joined(joined)
                observe._revoke()
                observe = None
                with (
                    _forbid_generic_memory_seams(),
                    patch.object(
                        recall_execution,
                        "_run_memory_recall_profile_participant",
                        side_effect=primary,
                    ),
                    patch.object(
                        _MemoryRecallProfileLaneExecutionCustody,
                        "_release_after_invocation",
                        side_effect=cleanup,
                    ) as release,
                    self.assertRaises(_PrimaryFatal) as raised,
                ):
                    _invoke_memory_recall_profile_plan(
                        app_home=joined.fixture.memory.app_home,
                        plugin_source_roots=(joined.fixture.memory.source_root,),
                        mounted_runtime=joined.fixture.mounted_runtime,
                        prepared_owner=recall,
                        text_inputs=(_PROMPT_SENTINEL,),
                        parent_operation_id=str(uuid4()),
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=None,
                        revalidate_outer_flow=lambda: None,
                    )

                self.assertIs(raised.exception, primary)
                release.assert_called_once()
                self.assertEqual(_memory_events(joined), ())
                self.assertEqual(
                    profile_fixtures._total_memory_provider_calls(joined.fixture),
                    0,
                )
            finally:
                _revoke_no_raise(recall, observe)
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_observe_release_failure_cannot_downgrade_unknown_outcome(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=1,
                observe_behaviors={2: "commit_then_raise"},
            )
            recall = observe = None
            release = _MemoryObserveProfileLaneExecutionCustody._release_after_invocation

            def release_then_fail(
                custody: _MemoryObserveProfileLaneExecutionCustody,
                **arguments: object,
            ) -> None:
                release(custody, **arguments)  # type: ignore[arg-type]
                raise RuntimeError("release failure")

            try:
                _grant_exact_authority(
                    joined,
                    joined.observe_admitted.plan.participants[0],
                )
                recall, observe = _prepare_joined(joined)
                recall._revoke()
                recall = None
                with (
                    _forbid_generic_memory_seams(),
                    patch.object(
                        _MemoryObserveProfileLaneExecutionCustody,
                        "_release_after_invocation",
                        autospec=True,
                        side_effect=release_then_fail,
                    ),
                ):
                    result = _invoke_memory_observe_profile_plan(
                        app_home=joined.fixture.memory.app_home,
                        plugin_source_roots=(joined.fixture.memory.source_root,),
                        mounted_runtime=joined.fixture.mounted_runtime,
                        prepared_owner=observe,
                        envelope=_seal_memory_observe_envelope(
                            text_inputs=(_PROMPT_SENTINEL,),
                            causal_exclusion_id=str(uuid4()),
                        ),
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=None,
                        revalidate_outer_flow=lambda: None,
                    )

                self.assertEqual(result.fanout_state, "outcome_unknown")
                self.assertEqual(result.lanes[0].lane_state, "outcome_unknown")
                self.assertEqual(
                    _read_corpus_items(
                        joined,
                        plan_fixtures.PROVIDER_TWO_PLUGIN_ID,
                    ),
                    (_marker(2),),
                )
            finally:
                _revoke_no_raise(recall, observe)
                asyncio.run(joined.fixture.mounted_runtime.stop())


@contextmanager
def _forbid_generic_memory_seams():
    forbidden = AssertionError("profile path reached a generic Memory seam")
    targets = (
        (memory_plan_preparation, "_validate_caller"),
        (memory_plan_runtime_evidence, "_validate_caller"),
        (fanout_execution, "_validate_structural_inputs"),
        (fanout_execution, "_invoke_memory_recall_participant"),
        (fanout_execution, "_invoke_memory_observe_participant"),
        (fanout_types, "revalidate_prepared_memory_recall_plan"),
        (fanout_types, "revalidate_prepared_memory_observe_plan"),
        (recall_context, "_inspect_current_participant"),
        (recall_execution, "_inspect_current_participant"),
        (recall_outcomes, "_inspect_current_participant"),
        (recall_context, "rederive_prepared_memory_recall_participant"),
        (recall_execution, "_prepare_memory_recall_database_facet"),
        (recall_execution, "_open_memory_operation_database_facet"),
        (observe_context_values, "_inspect_current_participant"),
        (observe_context, "_inspect_current_participant"),
        (observe_execution, "_inspect_current_participant"),
        (observe_outcomes, "_inspect_current_participant"),
        (observe_context_values, "rederive_prepared_memory_observe_participant"),
        (observe_execution, "_prepare_memory_observe_database_facet"),
        (observe_execution, "_open_memory_operation_database_facet"),
    )
    with ExitStack() as stack:
        mocks: list[Mock] = []
        for module, name in targets:
            mocks.append(stack.enter_context(patch.object(module, name, side_effect=forbidden)))
        try:
            yield
        finally:
            for mock in mocks:
                mock.assert_not_called()


def _assert_closed_metadata_only_events(
    test: unittest.TestCase,
    events: tuple[object, ...],
) -> None:
    for event in events:
        payload = event.payload  # type: ignore[attr-defined]
        expected_fields = (
            _INTENT_FIELDS
            if event.event_type == MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE  # type: ignore[attr-defined]
            else _OUTCOME_FIELDS
        )
        test.assertEqual(frozenset(payload), expected_fields)
        test.assertEqual(frozenset(payload) & _FORBIDDEN_SEMANTIC_FIELDS, frozenset())
        test.assertFalse(payload["payload_persisted"])
        test.assertFalse(payload["response_data_persisted"])
        rendered = repr(dict(payload))
        test.assertNotIn(_PROMPT_SENTINEL, rendered)
        for provider_number in (1, 2):
            test.assertNotIn(_marker(provider_number), rendered)


def _provider_number(plugin_id: str) -> int:
    if plugin_id == plan_fixtures.PROVIDER_ONE_PLUGIN_ID:
        return 1
    if plugin_id == plan_fixtures.PROVIDER_TWO_PLUGIN_ID:
        return 2
    raise AssertionError("unexpected fixture provider")


def _revoke_no_raise(*owners: object) -> None:
    for owner in owners:
        if owner is not None:
            with suppress(BaseException):
                owner._revoke()  # type: ignore[attr-defined]


if __name__ == "__main__":
    unittest.main()
