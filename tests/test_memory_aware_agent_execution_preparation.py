from __future__ import annotations

import asyncio
import copy
import json
import pickle
import tempfile
import unittest
from contextlib import closing, suppress
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agent_runs import memory_aware_execution
from branespace.app.services.agent_runs.memory_aware_coordinator import (
    _MEMORY_AWARE_COORDINATOR_GUARD,
    _AgentRunMemoryAwareHostCallbacks,
)
from branespace.app.services.agent_runs.memory_aware_execution import (
    _AgentRunMemoryAwareExecutionUnavailable,
    _prepare_agent_run_memory_aware_execution,
)
from branespace.app.services.memory_operations.active_generation_pin_values import (
    _MemoryObservePrebindingPlan,
    _MemoryRecallPrebindingPlan,
)
from branespace.app.services.memory_operations.active_generation_pins import (
    _admit_memory_observe_profile_plan,
    _admit_memory_recall_profile_plan,
)
from branespace.app.services.memory_operations.profile_coordination import (
    _prepare_memory_profile_plan_coordinations,
)
from branespace.app.services.memory_operations.profile_scoped_callers import (
    _begin_memory_observe_profile_caller_construction,
    _begin_memory_recall_profile_caller_construction,
    _finalize_memory_profile_scoped_callers,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.kernel.domain.agent_runs import (
    AGENT_RUN_CAPABILITY_NAME,
    AgentRunInitiator,
    AgentRunProviderResult,
    AgentRunRequest,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory_aware_agent_runs import (
    AgentRunMemoryAwareAuthorityScope,
    AgentRunMemoryAwareBinding,
    parse_agent_run_memory_aware_job_metadata_payload,
    parse_agent_run_memory_aware_move_metadata_payload,
)
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from tests import test_memory_profile_scoped_caller_evidence as profile_fixtures
from tests.test_memory_aware_agent_outer_authority import _grant_scope, _revoke_scope
from tests.test_memory_profile_finalized_coordination import _prepare_joined
from tests.test_memory_profile_operation_fanout import (
    _build_profile_fixture,
    _grant_plan_authorities,
)


class MemoryAwareAgentExecutionPreparationTests(unittest.TestCase):
    def test_every_role_and_grant_is_joined_before_any_lifecycle_or_handler_effect(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
            )
            recall = observe = prepared = None
            try:
                recall, observe = _prepare_joined(joined)
                _grant_plan_authorities(joined)
                _grant_final_model_authority(joined)
                prepared = _prepare(joined, recall=recall, observe=observe)

                prepared._revalidate_before_lifecycle()
                self.assertEqual(_runtime_counts(joined), (0, 0, 0))
                self.assertTrue(all(not path.exists() for path in joined.fixture.memory.call_logs))
                rendered = repr(prepared)
                self.assertNotIn(joined.binding.payload["agent_provider"]["provider_id"], rendered)
                self.assertNotIn(joined.binding.payload["model_provider"]["provider_id"], rendered)
                self.assertNotIn("sha256:", rendered)
                self.assertNotIn("0x", rendered)
                self.assertFalse(hasattr(prepared, "__dict__"))
                for operation in (
                    lambda: copy.copy(prepared),
                    lambda: copy.deepcopy(prepared),
                    lambda: pickle.dumps(prepared),
                    lambda: json.dumps(prepared),
                ):
                    with self.assertRaises(TypeError):
                        operation()
            finally:
                if prepared is not None:
                    with suppress(BaseException):
                        prepared._revoke()
                else:
                    for coordination in (recall, observe):
                        if coordination is not None:
                            with suppress(BaseException):
                                coordination._revoke()
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_missing_outer_or_memory_grant_denies_before_lifecycle(self) -> None:
        for missing in ("model", "memory"):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as tmpdir:
                joined = _build_profile_fixture(
                    Path(tmpdir),
                    recall_count=1,
                    observe_count=1,
                )
                recall = observe = None
                try:
                    recall, observe = _prepare_joined(joined)
                    if missing != "memory":
                        _grant_plan_authorities(joined)
                    if missing != "model":
                        _grant_final_model_authority(joined)

                    with self.assertRaises(_AgentRunMemoryAwareExecutionUnavailable):
                        _prepare(joined, recall=recall, observe=observe)
                    self.assertEqual(_runtime_counts(joined), (0, 0, 0))
                    self.assertTrue(
                        all(not path.exists() for path in joined.fixture.memory.call_logs)
                    )
                finally:
                    for coordination in (recall, observe):
                        if coordination is not None:
                            with suppress(BaseException):
                                coordination._revoke()
                    asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_equivalent_but_foreign_profile_coordination_cannot_be_cross_wired(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
            )
            recall = observe = None
            try:
                recall, observe = _prepare_joined(joined)
                _grant_plan_authorities(joined)
                _grant_final_model_authority(joined)
                foreign_binding = AgentRunMemoryAwareBinding.from_payload(joined.binding.payload)
                foreign_authority = AgentRunMemoryAwareAuthorityScope.from_payload(
                    joined.authority_scope.payload
                )
                self.assertIsNot(foreign_binding, joined.binding)
                self.assertIsNot(foreign_authority, joined.authority_scope)

                with self.assertRaises(_AgentRunMemoryAwareExecutionUnavailable):
                    _prepare(
                        joined,
                        recall=recall,
                        observe=observe,
                        binding=foreign_binding,
                        authority_scope=foreign_authority,
                    )
                self.assertEqual(_runtime_counts(joined), (0, 0, 0))
                self.assertTrue(all(not path.exists() for path in joined.fixture.memory.call_logs))
            finally:
                for coordination in (recall, observe):
                    if coordination is not None:
                        with suppress(BaseException):
                            coordination._revoke()
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_independently_prepared_exact_profile_pairs_cannot_be_cross_wired(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=0,
            )
            first_recall = first_observe = second_recall = second_observe = None
            try:
                first_recall, first_observe = _prepare_joined(joined)
                second_recall, second_observe = _prepare_independent_zero_lane_pair(joined)
                _grant_plan_authorities(joined)
                _grant_final_model_authority(joined)

                with self.assertRaises(_AgentRunMemoryAwareExecutionUnavailable):
                    _prepare(
                        joined,
                        recall=first_recall,
                        observe=second_observe,
                    )
                self.assertEqual(_runtime_counts(joined), (0, 0, 0))
            finally:
                for coordination in (
                    first_recall,
                    first_observe,
                    second_recall,
                    second_observe,
                ):
                    if coordination is not None:
                        with suppress(BaseException):
                            coordination._revoke()
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_lifecycle_consumes_prepared_owner_exactly_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
            )
            recall = observe = prepared = None
            try:
                recall, observe = _prepare_joined(joined)
                _grant_plan_authorities(joined)
                _grant_final_model_authority(joined)
                prepared = _prepare(joined, recall=recall, observe=observe)
                invocation_id = str(uuid4())

                initialized = prepared._initialize_lifecycle(agent_run_invocation_id=invocation_id)
                self.assertEqual(initialized.state, "initialized")
                self.assertEqual(_runtime_counts(joined), (1, 1, 1))
                assert initialized.lifecycle is not None
                with closing(
                    connect_readonly_database(database_path(joined.fixture.memory.app_home))
                ) as connection:
                    runtime = SQLiteRuntimeStore(connection)
                    job = runtime.get_job(initialized.lifecycle.job_id)
                    move = runtime.get_move(initialized.lifecycle.move_id)
                assert job is not None
                assert move is not None
                self.assertEqual(
                    parse_agent_run_memory_aware_job_metadata_payload(job.payload)[
                        "agent_run_invocation_id"
                    ],
                    invocation_id,
                )
                parse_agent_run_memory_aware_move_metadata_payload(move.payload)

                with self.assertRaises(_AgentRunMemoryAwareExecutionUnavailable):
                    prepared._initialize_lifecycle(agent_run_invocation_id=str(uuid4()))
                self.assertEqual(_runtime_counts(joined), (1, 1, 1))
            finally:
                if prepared is not None:
                    with suppress(BaseException):
                        prepared._revoke()
                else:
                    for coordination in (recall, observe):
                        if coordination is not None:
                            with suppress(BaseException):
                                coordination._revoke()
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_malformed_invocation_id_revokes_one_use_owner(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=0,
            )
            recall = observe = prepared = None
            try:
                recall, observe = _prepare_joined(joined)
                _grant_plan_authorities(joined)
                _grant_final_model_authority(joined)
                prepared = _prepare(joined, recall=recall, observe=observe)

                with self.assertRaises(_AgentRunMemoryAwareExecutionUnavailable):
                    prepared._initialize_lifecycle(agent_run_invocation_id="not-a-uuid")
                with self.assertRaises(_AgentRunMemoryAwareExecutionUnavailable):
                    prepared._initialize_lifecycle(agent_run_invocation_id=str(uuid4()))
                self.assertEqual(_runtime_counts(joined), (0, 0, 0))
            finally:
                if prepared is not None:
                    with suppress(BaseException):
                        prepared._revoke()
                else:
                    for coordination in (recall, observe):
                        if coordination is not None:
                            with suppress(BaseException):
                                coordination._revoke()
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_plugin_grant_without_active_declared_caller_is_denied(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
            )
            recall = observe = None
            caller_plugin_id = "ai.example.inactive_memory_aware_caller"
            try:
                recall, observe = _prepare_joined(joined)
                _grant_plan_authorities(joined)
                _grant_final_model_authority(joined)
                _grant_scope(
                    joined.fixture.memory.app_home,
                    caller_plugin_id=caller_plugin_id,
                    capability_name=AGENT_RUN_CAPABILITY_NAME,
                    scope=joined.authority_scope,
                )

                with self.assertRaises(_AgentRunMemoryAwareExecutionUnavailable):
                    _prepare(
                        joined,
                        recall=recall,
                        observe=observe,
                        initiator=AgentRunInitiator.for_plugin(caller_plugin_id),
                    )
                self.assertEqual(_runtime_counts(joined), (0, 0, 0))
            finally:
                for coordination in (recall, observe):
                    if coordination is not None:
                        with suppress(BaseException):
                            coordination._revoke()
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_execution_owner_constructs_context_and_invokes_agent_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=0,
                agent_runtime_source=_agent_runtime_source(
                    """    context.seal_base_blocks(tuple(request.payload["goal"]))
    return {
        "schema_version": 1,
        "output": [{"type": "text", "text": "fixture agent output"}],
    }"""
                ),
            )
            recall = observe = prepared = None
            try:
                recall, observe = _prepare_joined(joined)
                _grant_plan_authorities(joined)
                _grant_final_model_authority(joined)
                prepared = _prepare(joined, recall=recall, observe=observe)
                prepared._initialize_lifecycle(agent_run_invocation_id=str(uuid4()))
                request = _request()

                with self.assertRaises(TypeError):
                    prepared._invoke_agent_handler(
                        _guard=_MEMORY_AWARE_COORDINATOR_GUARD,
                        request=request,
                        callbacks=_callbacks(prepared),
                        context=object(),  # type: ignore[call-arg]
                    )
                attempt = prepared._invoke_agent_handler(
                    _guard=_MEMORY_AWARE_COORDINATOR_GUARD,
                    request=request,
                    callbacks=_callbacks(prepared),
                )

                self.assertFalse(attempt.provider_failed)
                self.assertEqual(
                    AgentRunProviderResult.from_payload(attempt.provider_return).text_outputs,
                    ("fixture agent output",),
                )
                self.assertTrue(attempt.snapshot.base_block_registration_completed)
                self.assertFalse(attempt.snapshot.recall_callback_completed)
                self.assertFalse(attempt.snapshot.model_callback_completed)
                custody = object.__getattribute__(
                    prepared,
                    "_PreparedAgentRunMemoryAwareExecution__custody",
                )
                runtime_scope = object.__getattribute__(
                    custody,
                    "_AgentRunMemoryAwareOuterInvocationCustody__runtime_scope",
                )
                self.assertFalse(runtime_scope.active)
                with self.assertRaises(_AgentRunMemoryAwareExecutionUnavailable):
                    prepared._invoke_agent_handler(
                        _guard=_MEMORY_AWARE_COORDINATOR_GUARD,
                        request=request,
                        callbacks=_callbacks(prepared),
                    )
            finally:
                if prepared is not None:
                    with suppress(BaseException):
                        prepared._revoke()
                else:
                    for coordination in (recall, observe):
                        if coordination is not None:
                            with suppress(BaseException):
                                coordination._revoke()
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_stored_callback_base_exception_identity_survives_handler_suppression(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=0,
                agent_runtime_source=_agent_runtime_source(
                    """    context.seal_base_blocks(tuple(request.payload["goal"]))
    try:
        context.recall_bound_memory()
    except BaseException:
        pass
    return {
        "schema_version": 1,
        "output": [{"type": "text", "text": "must not escape"}],
    }"""
                ),
            )
            recall = observe = prepared = None
            fatal = _PrimaryFatal()
            try:
                recall, observe = _prepare_joined(joined)
                _grant_plan_authorities(joined)
                _grant_final_model_authority(joined)
                prepared = _prepare(joined, recall=recall, observe=observe)
                prepared._initialize_lifecycle(agent_run_invocation_id=str(uuid4()))

                def raise_fatal():
                    raise fatal

                with self.assertRaises(_PrimaryFatal) as raised:
                    prepared._invoke_agent_handler(
                        _guard=_MEMORY_AWARE_COORDINATOR_GUARD,
                        request=_request(),
                        callbacks=_callbacks(prepared, recall_callback=raise_fatal),
                    )
                self.assertIs(raised.exception, fatal)
            finally:
                if prepared is not None:
                    with suppress(BaseException):
                        prepared._revoke()
                else:
                    for coordination in (recall, observe):
                        if coordination is not None:
                            with suppress(BaseException):
                                coordination._revoke()
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_stored_callback_base_exception_precedes_later_handler_base_exception(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=0,
                agent_runtime_source=_agent_runtime_source(
                    """    context.seal_base_blocks(tuple(request.payload["goal"]))
    try:
        context.recall_bound_memory()
    except BaseException:
        raise SystemExit("replacement fatal") from None"""
                ),
            )
            recall = observe = prepared = None
            fatal = _PrimaryFatal()
            try:
                recall, observe = _prepare_joined(joined)
                _grant_plan_authorities(joined)
                _grant_final_model_authority(joined)
                prepared = _prepare(joined, recall=recall, observe=observe)
                prepared._initialize_lifecycle(agent_run_invocation_id=str(uuid4()))

                def raise_fatal():
                    raise fatal

                raised: BaseException | None = None
                try:
                    prepared._invoke_agent_handler(
                        _guard=_MEMORY_AWARE_COORDINATOR_GUARD,
                        request=_request(),
                        callbacks=_callbacks(prepared, recall_callback=raise_fatal),
                    )
                except BaseException as exc:
                    raised = exc
                self.assertIs(raised, fatal)
            finally:
                if prepared is not None:
                    with suppress(BaseException):
                        prepared._revoke()
                else:
                    for coordination in (recall, observe):
                        if coordination is not None:
                            with suppress(BaseException):
                                coordination._revoke()
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_post_lifecycle_grant_revocation_blocks_agent_handler(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            marker = Path(tmpdir) / "handler-executed"
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=0,
                agent_runtime_source=_agent_runtime_source(
                    f"""    with open({str(marker)!r}, "w", encoding="utf-8") as stream:
        stream.write("called")
    context.seal_base_blocks(tuple(request.payload["goal"]))
    return {{
        "schema_version": 1,
        "output": [{{"type": "text", "text": "must not execute"}}],
    }}"""
                ),
            )
            recall = observe = prepared = None
            try:
                recall, observe = _prepare_joined(joined)
                _grant_plan_authorities(joined)
                _grant_final_model_authority(joined)
                prepared = _prepare(joined, recall=recall, observe=observe)
                prepared._initialize_lifecycle(agent_run_invocation_id=str(uuid4()))
                model_scope = ModelInferenceAuthorityScope.from_payload(
                    joined.authority_scope.payload["model_authority_scope"]
                )
                _revoke_scope(
                    joined.fixture.memory.app_home,
                    caller_plugin_id=joined.binding.payload["agent_provider"]["provider_plugin_id"],
                    capability_name=MODEL_INFER_CAPABILITY_NAME,
                    scope=model_scope,
                )

                with self.assertRaises(_AgentRunMemoryAwareExecutionUnavailable):
                    prepared._invoke_agent_handler(
                        _guard=_MEMORY_AWARE_COORDINATOR_GUARD,
                        request=_request(),
                        callbacks=_callbacks(prepared),
                    )
                self.assertFalse(marker.exists())
            finally:
                if prepared is not None:
                    with suppress(BaseException):
                        prepared._revoke()
                else:
                    for coordination in (recall, observe):
                        if coordination is not None:
                            with suppress(BaseException):
                                coordination._revoke()
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_context_construction_base_exception_revokes_execution_and_preserves_identity(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=0,
            )
            recall = observe = prepared = None
            fatal = _PrimaryFatal()
            try:
                recall, observe = _prepare_joined(joined)
                _grant_plan_authorities(joined)
                _grant_final_model_authority(joined)
                prepared = _prepare(joined, recall=recall, observe=observe)
                prepared._initialize_lifecycle(agent_run_invocation_id=str(uuid4()))

                with (
                    patch.object(
                        memory_aware_execution,
                        "_AgentRunMemoryAwareInvocationController",
                        side_effect=fatal,
                    ),
                    self.assertRaises(_PrimaryFatal) as raised,
                ):
                    prepared._invoke_agent_handler(
                        _guard=_MEMORY_AWARE_COORDINATOR_GUARD,
                        request=_request(),
                        callbacks=_callbacks(prepared),
                    )
                self.assertIs(raised.exception, fatal)
                with self.assertRaises(_AgentRunMemoryAwareExecutionUnavailable):
                    prepared._revalidate_before_lifecycle()
            finally:
                if prepared is not None:
                    with suppress(BaseException):
                        prepared._revoke()
                else:
                    for coordination in (recall, observe):
                        if coordination is not None:
                            with suppress(BaseException):
                                coordination._revoke()
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_no_handler_quiescence_fatal_preserves_identity_and_cleanup_can_retry(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=0,
            )
            recall = observe = prepared = None
            fatal = _PrimaryFatal()
            try:
                recall, observe = _prepare_joined(joined)
                _grant_plan_authorities(joined)
                _grant_final_model_authority(joined)
                prepared = _prepare(joined, recall=recall, observe=observe)
                prepared._initialize_lifecycle(agent_run_invocation_id=str(uuid4()))
                custody = object.__getattribute__(
                    prepared,
                    "_PreparedAgentRunMemoryAwareExecution__custody",
                )
                runtime_scope = object.__getattribute__(
                    custody,
                    "_AgentRunMemoryAwareOuterInvocationCustody__runtime_scope",
                )

                with (
                    patch.object(type(runtime_scope), "revoke", side_effect=fatal),
                    self.assertRaises(_PrimaryFatal) as raised,
                ):
                    prepared._finish_handler_without_invocation(
                        _guard=_MEMORY_AWARE_COORDINATOR_GUARD,
                    )
                self.assertIs(raised.exception, fatal)
                self.assertTrue(runtime_scope.active)
                self.assertEqual(
                    object.__getattribute__(
                        custody,
                        "_AgentRunMemoryAwareOuterInvocationCustody__state",
                    ),
                    "release_failed",
                )

                prepared._revoke()
                self.assertFalse(runtime_scope.active)
                self.assertEqual(
                    object.__getattribute__(
                        custody,
                        "_AgentRunMemoryAwareOuterInvocationCustody__state",
                    ),
                    "released",
                )
            finally:
                if prepared is not None:
                    with suppress(BaseException):
                        prepared._revoke()
                else:
                    for coordination in (recall, observe):
                        if coordination is not None:
                            with suppress(BaseException):
                                coordination._revoke()
                asyncio.run(joined.fixture.mounted_runtime.stop())


def _prepare_independent_zero_lane_pair(joined):
    recall_selections = ()
    observe_selections = ()
    recall_claim = _begin_memory_recall_profile_caller_construction(
        outer_prebinding=joined.fixture.outer_prebinding,
        selections=recall_selections,
    )
    observe_claim = _begin_memory_observe_profile_caller_construction(
        outer_prebinding=joined.fixture.outer_prebinding,
        selections=observe_selections,
    )
    recall_admitted = _admit_memory_recall_profile_plan(
        home=joined.fixture.memory.app_home,
        plugin_source_roots=(joined.fixture.memory.source_root,),
        mounted_runtime=joined.fixture.mounted_runtime,
        prebinding_plan=_MemoryRecallPrebindingPlan(
            caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
            selections=recall_selections,
        ),
        admission_lease=recall_claim._begin_plan_admission(
            selections=recall_selections,
        ),
    )
    observe_admitted = _admit_memory_observe_profile_plan(
        home=joined.fixture.memory.app_home,
        plugin_source_roots=(joined.fixture.memory.source_root,),
        mounted_runtime=joined.fixture.mounted_runtime,
        prebinding_plan=_MemoryObservePrebindingPlan(
            caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
            selections=observe_selections,
        ),
        admission_lease=observe_claim._begin_plan_admission(
            selections=observe_selections,
        ),
    )
    recall_seal, observe_seal = _finalize_memory_profile_scoped_callers(
        recall_claim=recall_claim,
        observe_claim=observe_claim,
        binding=joined.binding,
        authority_scope=joined.authority_scope,
        recall_plan=recall_admitted.plan,
        observe_plan=observe_admitted.plan,
    )
    return _prepare_memory_profile_plan_coordinations(
        home=joined.fixture.memory.app_home,
        plugin_source_roots=(joined.fixture.memory.source_root,),
        mounted_runtime=joined.fixture.mounted_runtime,
        binding=joined.binding,
        authority_scope=joined.authority_scope,
        recall_admitted=recall_admitted,
        observe_admitted=observe_admitted,
        recall_caller_seal=recall_seal,
        observe_caller_seal=observe_seal,
    )


def _prepare(
    joined,
    *,
    recall,
    observe,
    binding=None,
    authority_scope=None,
    initiator=None,
):
    return _prepare_agent_run_memory_aware_execution(
        home=joined.fixture.memory.app_home,
        plugin_source_roots=(joined.fixture.memory.source_root,),
        mounted_runtime=joined.fixture.mounted_runtime,
        initiator=(
            AgentRunInitiator.for_local_operator(command_origin=LOCAL_CLI_COMMAND_ORIGIN)
            if initiator is None
            else initiator
        ),
        outer_prebinding=joined.fixture.outer_prebinding,
        binding=joined.binding if binding is None else binding,
        authority_scope=(joined.authority_scope if authority_scope is None else authority_scope),
        recall=recall,
        observe=observe,
    )


def _grant_final_model_authority(joined) -> None:
    _grant_scope(
        joined.fixture.memory.app_home,
        caller_plugin_id=joined.binding.payload["agent_provider"]["provider_plugin_id"],
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        scope=ModelInferenceAuthorityScope.from_payload(
            joined.authority_scope.payload["model_authority_scope"]
        ),
    )


def _runtime_counts(joined) -> tuple[int, int, int]:
    with closing(
        connect_readonly_database(database_path(joined.fixture.memory.app_home))
    ) as connection:
        return tuple(
            connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("jobs", "runs", "moves")
        )


class _PrimaryFatal(BaseException):
    pass


def _request() -> AgentRunRequest:
    return AgentRunRequest.from_payload(
        {
            "schema_version": 1,
            "goal": [{"type": "text", "text": "fixture input"}],
            "metadata": {},
        }
    )


def _callbacks(
    prepared,
    *,
    recall_callback=None,
    model_callback=None,
) -> _AgentRunMemoryAwareHostCallbacks:
    return _AgentRunMemoryAwareHostCallbacks(
        execution_owner=prepared,
        recall_callback=(
            (lambda: _unexpected("Recall")) if recall_callback is None else recall_callback
        ),
        model_callback=(
            (lambda _payload, _selection: _unexpected("model"))
            if model_callback is None
            else model_callback
        ),
    )


def _unexpected(name: str):
    raise AssertionError(f"unexpected {name} callback")


def _agent_runtime_source(handler_body: str) -> str:
    return f"""from __future__ import annotations


def handle(request, context):
{handler_body}


def register(context):
    context.provide_capability(
        provider_id={profile_fixtures._AGENT_PROVIDER_ID!r},
        capability_name="agent.run",
        risk_class="high",
        handler=handle,
    )
    context.declare_agent_run_memory_aware_requirement(
        provider_id={profile_fixtures._AGENT_PROVIDER_ID!r},
    )
"""


if __name__ == "__main__":
    unittest.main()
