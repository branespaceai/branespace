from __future__ import annotations

import tempfile
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Event, get_ident
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.preparation.initial import (
    challenge as challenge_service,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengeState,
)
from branespace.app.services.agents.runs.sequential.preparation.session import (
    challenge_initialization as authority_service,
)
from branespace.app.services.agents.runs.sequential.preparation.session.challenge_initialization import (
    _SequentialRunConsumptionAuthoritySnapshot,
)
from branespace.app.services.agents.runs.sequential.preparation.session.consumption_authority import (
    _memory_authority_expectations,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)
from branespace.data_layer.sqlite.computer_executions.records import (
    _AUTHORITY_COLUMNS,
    _AUTHORITY_COLUMNS_SQL,
    _CHALLENGE_COLUMNS,
    _CHALLENGE_COLUMNS_SQL,
    _OPERATION_COLUMNS,
    _OPERATION_COLUMNS_SQL,
    _payload_values,
    _placeholders,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.store import SQLitePluginSettingsStore
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.computer.executions.execution_fact_primitives import (
    COMPUTER_EXECUTION_EVENT_SOURCE,
    COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.computer.executions.execution_intent_facts import (
    build_computer_execution_intent_fact,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    create_intent_computer_execution_operation,
    terminalize_computer_execution_operation,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    approve_computer_supervised_challenge,
    consume_computer_supervised_challenge,
    seal_computer_supervised_authority,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_ACTOR_ID,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PluginLifecycleState,
)
from tests.integration.agents.runs.sequential.admission.test_initial_live_custody import (
    _arranged_live_bound,
    _lifecycle_counts,
    _present,
)
from tests.support.agents.sequential.runtime import (
    AGENT_PLUGIN_ID,
    AGENT_VERSION,
    COMPUTER_PLUGIN_ID,
)
from tests.support.computer.persistence.sqlite import (
    _PROVENANCE_BY_CHALLENGE_ID,
    _prepared_challenge,
)
from tests.support.memory.operations import operation_plans as memory_plan_fixtures
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_PROVIDER_PLUGIN_ID,
    _build_dependency_fixture,
    _dependent_selections,
)
from tests.support.memory.operations.operation_plans import PROVIDER_ONE_PLUGIN_ID
from tests.support.models.embedding_provider import (
    FIXTURE_PROVIDER_PLUGIN_ID as MODEL_EMBED_PROVIDER_PLUGIN_ID,
)


class SequentialAgentConsumptionAuthorityFenceTests(unittest.TestCase):
    def test_fixture_seals_independently_expected_authority_roster(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            sealed = _authority_snapshot(arranged)

        self.assertEqual(
            {
                (participant.activation.plugin_id, participant.invalidation_code)
                for participant in sealed.participants
            },
            {
                (
                    AGENT_PLUGIN_ID,
                    SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED,
                ),
                (
                    MODEL_PROVIDER_PLUGIN_ID,
                    SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED,
                ),
                (
                    COMPUTER_PLUGIN_ID,
                    SequentialRunSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED,
                ),
                (
                    PROVIDER_ONE_PLUGIN_ID,
                    SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE,
                ),
            },
        )
        self.assertEqual(
            {
                (
                    grant.record.caller_plugin_id,
                    grant.record.capability_name,
                    grant.record.risk_class.value,
                    grant.record.authority_scope_schema_id,
                    grant.invalidation_code,
                )
                for grant in sealed.grants
            },
            {
                (
                    AGENT_PLUGIN_ID,
                    "model.infer",
                    "high",
                    "model.infer.authority_scope.v1",
                    SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED,
                ),
                (
                    AGENT_PLUGIN_ID,
                    "memory.recall",
                    "high",
                    "memory.recall.authority_scope.v1",
                    SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE,
                ),
                (
                    AGENT_PLUGIN_ID,
                    "memory.observe",
                    "high",
                    "memory.observe.authority_scope.v1",
                    SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE,
                ),
                (
                    PROVIDER_ONE_PLUGIN_ID,
                    "model.infer",
                    "high",
                    "model.infer.authority_scope.v1",
                    SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE,
                ),
            },
        )

    def test_nested_memory_dependencies_contribute_every_activation_and_grant(self) -> None:
        memory_code = SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE
        with tempfile.TemporaryDirectory() as temporary:
            fixture, _ = _build_dependency_fixture(Path(temporary))
            with fixture.runtime:
                observe_selection, recall_selection = _dependent_selections(fixture)
                observe = memory_plan_fixtures._prepare_observe_plan(
                    fixture,
                    (_persistence_admitted(observe_selection),),
                )
                recall = memory_plan_fixtures._prepare_recall_plan(
                    fixture,
                    (_persistence_admitted(recall_selection),),
                )
                activations, grants = _memory_authority_expectations(
                    recall=recall,
                    observe=observe,
                    invalidation_code=memory_code,
                )

        self.assertEqual(
            {value.activation.plugin_id for value in activations},
            {
                memory_plan_fixtures.CALLER_PLUGIN_ID,
                PROVIDER_ONE_PLUGIN_ID,
                MODEL_PROVIDER_PLUGIN_ID,
                MODEL_EMBED_PROVIDER_PLUGIN_ID,
            },
        )
        self.assertTrue(all(value.invalidation_code is memory_code for value in activations))
        self.assertEqual(
            Counter(
                (value.grant.caller_plugin_id, value.grant.capability_name) for value in grants
            ),
            Counter(
                {
                    (memory_plan_fixtures.CALLER_PLUGIN_ID, "memory.recall"): 1,
                    (memory_plan_fixtures.CALLER_PLUGIN_ID, "memory.observe"): 1,
                    (PROVIDER_ONE_PLUGIN_ID, "model.infer"): 1,
                    (PROVIDER_ONE_PLUGIN_ID, "model.embed"): 2,
                }
            ),
        )
        self.assertTrue(all(value.invalidation_code is memory_code for value in grants))

    def test_authority_snapshot_is_guard_minted_and_nonempty(self) -> None:
        with self.assertRaisesRegex(TypeError, "consumption authority unavailable"):
            _SequentialRunConsumptionAuthoritySnapshot(
                _guard=object(),
                participants=(),
                grants=(),
                binding_digest="sha256:" + ("a" * 64),
                physical_resource_lock_id="sha256:" + ("b" * 64),
                owner_thread_id=get_ident(),
                storage_provider=None,
                history=None,
            )

    def test_approved_production_consumption_rejects_both_omitted_seals(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            before = _lifecycle_counts(arranged.base.app_home)
            original = challenge_service._consume_approved_challenge_and_initialize_sequential_agent_session

            def omit_seals(**values: object):
                values["sealed_worker_settings"] = None
                values["sealed_authority"] = None
                return original(**values)

            with patch.object(
                challenge_service,
                "_consume_approved_challenge_and_initialize_sequential_agent_session",
                side_effect=omit_seals,
            ):
                result = _present(arranged)

            self.assertIs(result.state, SequentialRunInitialChallengeState.UNAVAILABLE)
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)

    def test_every_exact_memory_grant_revoked_before_begin_invalidates_zero_lifecycle(
        self,
    ) -> None:
        memory_code = SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            probe = _authority_snapshot(arranged)
            count = len(
                tuple(grant for grant in probe.grants if grant.invalidation_code is memory_code)
            )
        self.assertGreater(count, 0)

        for ordinal in range(count):
            with (
                self.subTest(grant_ordinal=ordinal),
                tempfile.TemporaryDirectory() as temporary,
                _arranged_live_bound(Path(temporary)) as arranged,
            ):
                before = _lifecycle_counts(arranged.base.app_home)

                def revoke(
                    sealed: _SequentialRunConsumptionAuthoritySnapshot,
                    *,
                    _ordinal: int = ordinal,
                ) -> None:
                    grants = tuple(
                        grant for grant in sealed.grants if grant.invalidation_code is memory_code
                    )
                    _revoke_grant(arranged.base.app_home, grants[_ordinal].record)

                result = _present_after_seal_mutation(arranged, revoke)
                self.assertIs(result.state, SequentialRunInitialChallengeState.DENIED)
                assert result.challenge is not None
                self.assertIs(result.challenge.invalidation_code, memory_code)
                self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)

    def test_model_grant_revoked_before_begin_invalidates_zero_lifecycle(self) -> None:
        code = SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            before = _lifecycle_counts(arranged.base.app_home)

            def revoke(sealed: _SequentialRunConsumptionAuthoritySnapshot) -> None:
                grants = tuple(grant for grant in sealed.grants if grant.invalidation_code is code)
                self.assertEqual(len(grants), 1)
                _revoke_grant(arranged.base.app_home, grants[0].record)

            result = _present_after_seal_mutation(arranged, revoke)
            self.assertIs(
                result.state,
                SequentialRunInitialChallengeState.DENIED,
                msg=result.reason,
            )
            assert result.challenge is not None
            self.assertIs(result.challenge.invalidation_code, code)
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)

    def test_every_participant_lifecycle_change_before_begin_invalidates_zero_lifecycle(
        self,
    ) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            probe = _authority_snapshot(arranged)
            count = len(probe.participants)
        self.assertGreaterEqual(count, 3)

        for ordinal in range(count):
            with (
                self.subTest(participant_ordinal=ordinal),
                tempfile.TemporaryDirectory() as temporary,
                _arranged_live_bound(Path(temporary)) as arranged,
            ):
                before = _lifecycle_counts(arranged.base.app_home)
                expected_code: list[SequentialRunSupervisedChallengeInvalidationCode] = []

                def disable(
                    sealed: _SequentialRunConsumptionAuthoritySnapshot,
                    *,
                    _ordinal: int = ordinal,
                    _expected_code: list[
                        SequentialRunSupervisedChallengeInvalidationCode
                    ] = expected_code,
                ) -> None:
                    participant = sealed.participants[_ordinal]
                    _expected_code.append(participant.invalidation_code)
                    with closing(
                        connect_existing_database(database_path(arranged.base.app_home))
                    ) as connection:
                        SQLitePluginLifecycleStore(connection).update_state(
                            plugin_id=participant.activation.plugin_id,
                            state=PluginLifecycleState.DISABLED,
                        )
                        connection.commit()

                result = _present_after_seal_mutation(arranged, disable)
                self.assertIs(result.state, SequentialRunInitialChallengeState.DENIED)
                assert result.challenge is not None
                self.assertEqual(len(expected_code), 1)
                self.assertIs(result.challenge.invalidation_code, expected_code[0])
                self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)

    def test_exact_same_activation_event_rotation_before_begin_is_rejected(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            before = _lifecycle_counts(arranged.base.app_home)
            model_plugin_id = arranged.binding.payload["model_provider_plugin_id"]

            def reactivate(sealed: _SequentialRunConsumptionAuthoritySnapshot) -> None:
                participant = next(
                    item
                    for item in sealed.participants
                    if item.activation.plugin_id == model_plugin_id
                )
                with closing(
                    connect_existing_database(database_path(arranged.base.app_home))
                ) as connection:
                    payload = {
                        "plugin_id": participant.lifecycle.plugin_id,
                        "name": participant.lifecycle.name,
                        "version": participant.lifecycle.version,
                        "manifest_path": participant.lifecycle.manifest_path,
                        "manifest_digest": participant.activation.manifest_digest,
                    }
                    if participant.activation.runtime_artifact_revision is not None:
                        payload["runtime_artifact_revision"] = (
                            participant.activation.runtime_artifact_revision
                        )
                    SQLiteEventStore(connection).append(
                        event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                        actor_id="local.node.operator",
                        source=PLUGIN_EVENT_SOURCE,
                        payload=payload,
                    )
                    connection.commit()

            result = _present_after_seal_mutation(arranged, reactivate)
            self.assertIs(result.state, SequentialRunInitialChallengeState.DENIED)
            assert result.challenge is not None
            self.assertIs(
                result.challenge.invalidation_code,
                SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED,
            )
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)

    def test_physical_reservation_inserted_before_begin_invalidates_zero_lifecycle(
        self,
    ) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            before = _lifecycle_counts(arranged.base.app_home)

            def reserve(_sealed: _SequentialRunConsumptionAuthoritySnapshot) -> None:
                lock_id = arranged.binding.computer_binding["physical_resource_lock_id"]
                with closing(
                    connect_existing_database(database_path(arranged.base.app_home))
                ) as connection:
                    connection.execute(
                        """
                        INSERT INTO computer_execution_physical_resource_reservations (
                            physical_resource_lock_id,
                            operation_schema_id,
                            operation_id,
                            reserved_at
                        ) VALUES (?, 'computer.execute.operation_record.v1', ?, ?)
                        """,
                        (lock_id, str(uuid4()), arranged.consumed_at),
                    )
                    connection.commit()

            result = _present_after_seal_mutation(arranged, reserve)
            self.assertIs(result.state, SequentialRunInitialChallengeState.DENIED)
            assert result.challenge is not None
            self.assertIs(
                result.challenge.invalidation_code,
                SequentialRunSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED,
            )
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)

    def test_shared_quarantine_inserted_before_begin_invalidates_zero_lifecycle(
        self,
    ) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            before = _lifecycle_counts(arranged.base.app_home)

            def quarantine(_sealed: _SequentialRunConsumptionAuthoritySnapshot) -> None:
                _append_canonical_direct_quarantine(
                    app_home=arranged.base.app_home,
                    physical_resource_lock_id=(
                        arranged.binding.computer_binding["physical_resource_lock_id"]
                    ),
                    issued_at=arranged.issued_at,
                    approved_at=arranged.approved_at,
                    consumed_at=arranged.consumed_at,
                )

            result = _present_after_seal_mutation(arranged, quarantine)
            self.assertIs(
                result.state,
                SequentialRunInitialChallengeState.DENIED,
                msg=result.reason,
            )
            assert result.challenge is not None
            self.assertIs(
                result.challenge.invalidation_code,
                SequentialRunSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED,
            )
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)

    def test_grant_writer_after_begin_waits_until_consumption_commit(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            before = _lifecycle_counts(arranged.base.app_home)
            verifier_entered = Event()
            writer_attempted = Event()
            writer_finished = Event()
            blocked_observed = Event()
            selected: list[object] = []
            original = authority_service._consumption_authority_drift_in_current_transaction

            def verify_then_continue(*, connection: object, sealed: object, storage=None):
                assert type(sealed) is _SequentialRunConsumptionAuthoritySnapshot
                grant = next(
                    item
                    for item in sealed.grants
                    if item.invalidation_code
                    is SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED
                )
                selected.append(grant.record)
                verifier_entered.set()
                if writer_attempted.wait(timeout=5.0) and not writer_finished.is_set():
                    blocked_observed.set()
                return original(connection=connection, storage=storage, sealed=sealed)

            def revoke_after_begin() -> None:
                if not verifier_entered.wait(timeout=5.0):
                    raise AssertionError("consumption verifier did not enter")
                with closing(
                    connect_existing_database(database_path(arranged.base.app_home))
                ) as connection:
                    connection.set_trace_callback(
                        lambda statement: (
                            writer_attempted.set() if statement == "BEGIN IMMEDIATE" else None
                        )
                    )
                    connection.execute("BEGIN IMMEDIATE")
                    _revoke_grant_on_connection(connection, selected[0])
                    connection.commit()
                writer_finished.set()

            with ThreadPoolExecutor(max_workers=1) as executor:
                writer = executor.submit(revoke_after_begin)
                with patch.object(
                    authority_service,
                    "_consumption_authority_drift_in_current_transaction",
                    side_effect=verify_then_continue,
                ):
                    result = _present(arranged)
                writer.result(timeout=5.0)

            self.assertTrue(blocked_observed.is_set())
            self.assertTrue(writer_finished.is_set())
            self.assertIs(result.state, SequentialRunInitialChallengeState.INITIALIZED)
            assert result.challenge is not None
            self.assertIs(result.challenge.state, SequentialRunSupervisedChallengeState.CONSUMED)
            self.assertEqual(
                _lifecycle_counts(arranged.base.app_home),
                tuple(count + 1 for count in before),
            )

    def test_settings_replacement_after_consumption_lock_is_post_consumption(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary), settings_revision="settings-r1") as arranged,
        ):
            before = _lifecycle_counts(arranged.base.app_home)
            settings_read_under_lock = Event()
            replacement_attempted = Event()
            from branespace.app.services.agents.runs.sequential.preparation.session import (
                initialization,
            )

            original_check = (
                initialization._invalidate_if_consumption_seal_changed_in_current_transaction
            )

            def observe_writer_check(**values):
                values["storage"].require_participants(values["scope"])
                current = original_check(**values)
                settings_read_under_lock.set()
                if not replacement_attempted.wait(timeout=5.0):
                    raise AssertionError("replacement did not contend with consumption")
                return current

            def replace_after_transactional_read() -> None:
                if not settings_read_under_lock.wait(timeout=5.0):
                    raise AssertionError("consumption did not read settings under its lock")
                with closing(
                    connect_existing_database(database_path(arranged.base.app_home))
                ) as connection:
                    connection.set_trace_callback(
                        lambda statement: (
                            replacement_attempted.set() if statement == "BEGIN IMMEDIATE" else None
                        )
                    )
                    connection.execute("BEGIN IMMEDIATE")
                    SQLitePluginSettingsStore(connection).upsert(
                        plugin_id=AGENT_PLUGIN_ID,
                        plugin_version=AGENT_VERSION,
                        manifest_digest=arranged.worker_settings.payload["manifest_digest"],
                        revision="settings-r2",
                        settings={"fixture_mode": "post-consumption"},
                    )
                    connection.commit()

            with (
                patch.object(
                    initialization,
                    "_invalidate_if_consumption_seal_changed_in_current_transaction",
                    observe_writer_check,
                ),
                ThreadPoolExecutor(max_workers=1) as executor,
            ):
                replacement = executor.submit(replace_after_transactional_read)
                result = _present(arranged)
                replacement.result(timeout=5.0)

            self.assertIs(result.state, SequentialRunInitialChallengeState.INITIALIZED)
            assert result.challenge is not None
            self.assertIs(result.challenge.state, SequentialRunSupervisedChallengeState.CONSUMED)
            self.assertEqual(
                _lifecycle_counts(arranged.base.app_home),
                tuple(count + 1 for count in before),
            )
            with closing(
                connect_existing_database(database_path(arranged.base.app_home))
            ) as connection:
                current = SQLitePluginSettingsStore(connection).get(plugin_id=AGENT_PLUGIN_ID)
            assert current is not None
            self.assertEqual(current.revision, "settings-r2")


def _present_after_seal_mutation(arranged: object, mutation: object):
    original = challenge_service._consume_approved_challenge_and_initialize_sequential_agent_session

    def mutate_then_initialize(**values: object):
        sealed = values.get("sealed_authority")
        if type(sealed) is not _SequentialRunConsumptionAuthoritySnapshot:
            raise AssertionError("consumption authority snapshot was not sealed")
        mutation(sealed)
        return original(**values)

    with patch.object(
        challenge_service,
        "_consume_approved_challenge_and_initialize_sequential_agent_session",
        side_effect=mutate_then_initialize,
    ):
        return _present(arranged)


def _revoke_grant(app_home: Path, record: object) -> None:
    with closing(connect_existing_database(database_path(app_home))) as connection:
        connection.execute("BEGIN IMMEDIATE")
        _revoke_grant_on_connection(connection, record)
        connection.commit()


def _append_canonical_direct_quarantine(
    *,
    app_home: Path,
    physical_resource_lock_id: str,
    issued_at: str,
    approved_at: str,
    consumed_at: str,
) -> None:
    prepared = _prepared_challenge(
        940_001,
        issued_at=issued_at,
        authority_scope=f"app_home:{app_home}/direct-quarantine",
        physical_resource_lock_id=physical_resource_lock_id,
    )
    if prepared.physical_resource_lock_id != physical_resource_lock_id:
        raise AssertionError("direct quarantine did not resolve to the shared resource lock")
    approved = approve_computer_supervised_challenge(
        prepared,
        transitioned_at=approved_at,
    )
    consumed = consume_computer_supervised_challenge(
        approved,
        transitioned_at=consumed_at,
        authority_id=str(uuid4()),
        operation_id=str(uuid4()),
    )
    authority = seal_computer_supervised_authority(consumed)
    limits, policy, binding = _PROVENANCE_BY_CHALLENGE_ID[consumed.challenge_id]
    intent = build_computer_execution_intent_fact(
        challenge=consumed,
        authority=authority,
        binding=binding,
        policy=policy,
        limits=limits,
        http_idempotency_request_digest=None,
        recorded_at=consumed_at,
    )
    with closing(connect_existing_database(database_path(app_home))) as connection:
        connection.execute("BEGIN IMMEDIATE")
        events = SQLiteEventStore(connection)
        intent_event = events.append(
            event_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
            actor_id=COMPUTER_EXECUTION_ACTOR_ID,
            source=COMPUTER_EXECUTION_EVENT_SOURCE,
            payload=intent.payload,
        )
        intent_operation = create_intent_computer_execution_operation(
            challenge=consumed,
            authority=authority,
            intent_event_id=intent_event.id,
            http_idempotency_request_digest=None,
            recorded_at=consumed_at,
        )
        unrelated_terminal = events.append(
            event_type="test.computer.terminal_marker",
            actor_id=COMPUTER_EXECUTION_ACTOR_ID,
            source="test.fixture",
            payload={"operation_id": consumed.operation_id},
        )
        quarantining_operation = terminalize_computer_execution_operation(
            intent_operation,
            terminal_event_id=unrelated_terminal.id,
            provider_outcome="launch_failed",
            recorded_at=consumed_at,
        )
        connection.execute(
            f"""
            INSERT INTO computer_supervised_challenges (
                {_CHALLENGE_COLUMNS_SQL}
            ) VALUES ({_placeholders(_CHALLENGE_COLUMNS)})
            """,
            _payload_values(consumed.to_payload(), _CHALLENGE_COLUMNS),
        )
        connection.execute(
            f"""
            INSERT INTO computer_supervised_authorities (
                {_AUTHORITY_COLUMNS_SQL}
            ) VALUES ({_placeholders(_AUTHORITY_COLUMNS)})
            """,
            _payload_values(authority.to_payload(), _AUTHORITY_COLUMNS),
        )
        connection.execute(
            f"""
            INSERT INTO computer_execution_operations (
                {_OPERATION_COLUMNS_SQL}
            ) VALUES ({_placeholders(_OPERATION_COLUMNS)})
            """,
            _payload_values(quarantining_operation.to_payload(), _OPERATION_COLUMNS),
        )
        reservation = connection.execute(
            """
            SELECT operation_id
            FROM computer_execution_physical_resource_reservations
            WHERE physical_resource_lock_id = ?
            """,
            (physical_resource_lock_id,),
        ).fetchone()
        if reservation is not None:
            raise AssertionError("canonical shared quarantine unexpectedly owns a reservation")
        connection.commit()


def _revoke_grant_on_connection(connection: object, record: object) -> None:
    SQLiteScopedPermissionGrantStore(connection).revoke(
        caller_plugin_id=record.caller_plugin_id,
        capability_name=record.capability_name,
        risk_class=record.risk_class,
        authority_scope_schema_id=record.authority_scope_schema_id,
        authority_scope_digest=record.authority_scope_digest,
        revoked_by="local.node.operator",
    )


def _persistence_admitted(selection: object):
    return replace(
        selection,
        policy=MemoryPolicyProfile("agent.memory_policy.persistence_admitted.v1"),
        limits=MemoryLimitsProfile("agent.memory_limits.bounded.v1"),
    )


if __name__ == "__main__":
    unittest.main()


def _authority_snapshot(arranged):
    from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage

    inputs = arranged.currentness._storage_inputs(arranged.base.app_home)
    with (
        closing(RunStorage(inputs["storage_provider"], inputs["expected_history"])) as owner,
        owner.read("test.consumption.seal") as phase,
    ):
        return arranged.currentness._authority_snapshot_for_consumption(
            prepare_result=arranged.prepare_result,
            binding=arranged.binding,
            storage_phase=phase,
        )
