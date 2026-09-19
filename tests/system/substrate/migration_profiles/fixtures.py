"""Shared setup values and collaborators for this conformance boundary."""

from __future__ import annotations

import json
import sqlite3

from branespace.data_layer.sqlite.agents.challenges.records import (
    CHALLENGE_COLUMNS,
)


class _DatabaseMigrationFixtures:
    @staticmethod
    def _migration_fixture_id(value: int) -> str:
        return f"00000000-0000-0000-0000-{value:012d}"

    @classmethod
    def _insert_sequential_challenge_fixture(
        cls,
        connection: sqlite3.Connection,
        *,
        identity_base: int,
        execution_profile: str,
        request_schema_id: str,
    ) -> str:
        challenge_id = cls._migration_fixture_id(identity_base)
        plan_digest = f"{identity_base + 1:064x}"
        values = {
            "schema_id": "agent.run.supervised_challenge.sequential_trusted_host.v1",
            "schema_version": 1,
            "challenge_id": challenge_id,
            "invocation_id": cls._migration_fixture_id(identity_base + 1),
            "execution_profile": execution_profile,
            "state": "prepared",
            "actor_id": "local.node.operator",
            "command_name": "kernel.agent_runs.invoke",
            "command_origin": "local.cli",
            "authority_scope": f"app_home:/tmp/brane-{identity_base}",
            "presenter_id": "agent.run.presenter.local_cli_controlling_tty.v1",
            "approval_method": "agent.run.approval.controlling_tty_exact_phrase.v1",
            "warning_id": "agent.run.warning.trusted_host_delegation.v1",
            "presenter_nonce": f"{identity_base:043d}",
            "presenter_session_id": None,
            "host_generation_id": cls._migration_fixture_id(identity_base + 2),
            "agent_provider_id": "agent.fixture",
            "agent_provider_plugin_id": "plugin.agent.fixture",
            "agent_runtime_artifact_revision": "sha256:" + f"{identity_base + 2:064x}",
            "model_provider_id": "model.fixture",
            "model_provider_plugin_id": "plugin.model.fixture",
            "model_id": "fixture-model",
            "model_provider_class": "cloud_api",
            "model_data_egress_class": "external_provider",
            "memory_mode": "disabled",
            "memory_plugin_id": None,
            "memory_recall_provider_id": None,
            "memory_observe_provider_id": None,
            "memory_scope_id": None,
            "resource_reference": cls._migration_fixture_id(identity_base + 3),
            "resource_descriptor_digest": "sha256:" + f"{identity_base + 3:064x}",
            "principal_class": "current_user",
            "agent_binding_digest": "sha256:" + f"{identity_base + 4:064x}",
            "computer_binding_digest": "sha256:" + f"{identity_base + 5:064x}",
            "physical_resource_lock_id": "sha256:" + f"{identity_base + 6:064x}",
            "policy_digest": "sha256:" + f"{identity_base + 7:064x}",
            "limits_digest": "sha256:" + f"{identity_base + 8:064x}",
            "predicate_count": 1,
            "computer_output_flow_id": (
                "computer.output_to_agent_bound_model_and_local_operator.v1"
            ),
            "concurrency": 1,
            "plan_commitment": "hmac-sha256:" + plan_digest,
            "fingerprint": plan_digest[:16],
            "request_schema_id": request_schema_id,
            "computer_allowance": 1,
            "delegation_lifetime_seconds": 600,
            "issued_at": "2026-08-27T12:00:00Z",
            "expires_at": "2026-08-27T12:05:00Z",
            "state_changed_at": "2026-08-27T12:00:00Z",
            "approved_at": None,
            "consumed_at": None,
            "job_id": None,
            "run_id": None,
            "delegation_id": None,
            "invalidation_code": None,
            "response_construction_json": None,
            "response_construction_display_digest": None,
        }
        connection.execute(
            f"INSERT INTO agent_run_sequential_supervised_challenges "
            f"({', '.join(CHALLENGE_COLUMNS)}) "
            f"VALUES ({', '.join('?' for _ in CHALLENGE_COLUMNS)})",
            tuple(values[column] for column in CHALLENGE_COLUMNS),
        )
        return challenge_id

    @classmethod
    def _insert_conversation_turn_fixture(
        cls,
        connection: sqlite3.Connection,
        *,
        identity_base: int,
        command_origin: str,
        execution_profile: str,
        web_presenter_session_id: str | None,
    ) -> None:
        event_id = cls._migration_fixture_id(identity_base)
        conversation_id = cls._migration_fixture_id(identity_base + 1)
        turn_id = cls._migration_fixture_id(identity_base + 2)
        submitted_message_id = cls._migration_fixture_id(identity_base + 3)
        timestamp = "2026-08-28T12:00:00.000Z"
        connection.execute(
            "INSERT INTO events "
            "(sequence, id, event_type, actor_id, source, payload_json, created_at) "
            "VALUES (?, ?, 'test.fixture', NULL, 'test', '{}', ?)",
            (identity_base, event_id, timestamp),
        )
        for brane_id, brane_type in (
            (conversation_id, "core.conversation"),
            (turn_id, "core.conversation.turn"),
            (submitted_message_id, "core.message"),
        ):
            connection.execute(
                "INSERT INTO branes (id, brane_type, source_event_id, created_at) "
                "VALUES (?, ?, ?, ?)",
                (brane_id, brane_type, event_id, timestamp),
            )
        connection.execute(
            "INSERT INTO conversation_agent_turns "
            "(turn_id, conversation_id, submitted_message_id, submitted_content_object_id, "
            "preset_id, preset_revision, preset_display_name, agent_provider_id, "
            "agent_provider_plugin_id, model_provider_id, model_provider_plugin_id, model_id, "
            "execution_profile, state, revision, command_origin, accepted_event_id, "
            "accepted_event_sequence, latest_event_id, latest_event_sequence, reason_code, "
            "reason, created_at, updated_at, conversation_authority_agent_provider_id, "
            "conversation_authority_agent_provider_plugin_id, web_presenter_session_id) "
            "VALUES (?, ?, ?, ?, 'preset_11111111111111111111111111111111', "
            "'rev_11111111111111111111111111111111', 'Migration fixture', "
            "'agent.fixture', 'plugin.fixture', 'model.fixture', 'plugin.model', "
            "'fixture-model', ?, 'queued', 1, ?, ?, ?, ?, ?, 'queued', 'Queued', ?, ?, "
            "'agent.fixture', 'plugin.fixture', ?)",
            (
                turn_id,
                conversation_id,
                submitted_message_id,
                f"{identity_base:x}"[-1] * 64,
                execution_profile,
                command_origin,
                event_id,
                identity_base,
                event_id,
                identity_base,
                timestamp,
                timestamp,
                web_presenter_session_id,
            ),
        )

    @classmethod
    def _insert_sequential_approval_fixture(
        cls,
        connection: sqlite3.Connection,
        *,
        identity_base: int,
    ) -> str:
        operation_request_commitment = "hmac-sha256:" + f"{identity_base + 13:064x}"
        approval_plan_value = f"{identity_base + 14:064x}"
        approval_plan_commitment = "hmac-sha256:" + approval_plan_value
        approval_id = cls._migration_fixture_id(identity_base + 10)
        connection.execute(
            """
            INSERT INTO agent_run_sequential_computer_operation_approvals (
                schema_id, schema_version, approval_id, invocation_id, job_id,
                run_id, delegation_id, worker_generation_id, callback_ordinal,
                predicate_ordinal, expected_delegation_revision, operation_id,
                prospective_allowance_ordinal, operation_request_commitment,
                approval_plan_commitment, fingerprint, presenter_session_id,
                presenter_nonce, presenter_id, approval_method, state, issued_at,
                expires_at, state_changed_at, approved_at, consumed_at,
                invalidation_code
            ) VALUES (
                'agent.run.computer_operation_approval.v1', 1, ?, ?, ?, ?, ?, ?,
                1, 1, 1, ?, 1, ?, ?, ?, NULL, ?,
                'agent.run.presenter.local_cli_controlling_tty.v1',
                'agent.run.approval.controlling_tty_exact_phrase.v1',
                'prepared', '2026-08-27T12:00:03Z', '2026-08-27T12:04:03Z',
                '2026-08-27T12:00:03Z', NULL, NULL, NULL
            )
            """,
            (
                approval_id,
                cls._migration_fixture_id(identity_base + 2),
                cls._migration_fixture_id(identity_base + 3),
                cls._migration_fixture_id(identity_base + 4),
                cls._migration_fixture_id(identity_base),
                cls._migration_fixture_id(identity_base + 11),
                cls._migration_fixture_id(identity_base + 12),
                operation_request_commitment,
                approval_plan_commitment,
                approval_plan_value[:16],
                f"{identity_base:043d}",
            ),
        )
        return approval_id

    @classmethod
    def _insert_sequential_operation_fixture(
        cls,
        connection: sqlite3.Connection,
        *,
        identity_base: int,
        physical_resource_digit: str,
    ) -> str:
        delegation_id = cls._migration_fixture_id(identity_base)
        invocation_id = cls._migration_fixture_id(identity_base + 2)
        job_id = cls._migration_fixture_id(identity_base + 3)
        run_id = cls._migration_fixture_id(identity_base + 4)
        operation_id = cls._migration_fixture_id(identity_base + 10)
        move_id = cls._migration_fixture_id(identity_base + 11)
        event_id = cls._migration_fixture_id(identity_base + 12)
        delegation_scope_digest = "sha256:" + f"{identity_base:x}"[-1] * 64
        plan_commitment = "hmac-sha256:" + f"{identity_base + 1:x}"[-1] * 64
        operation_request_commitment = "hmac-sha256:" + f"{identity_base + 13:064x}"
        physical_resource_lock_id = "sha256:" + physical_resource_digit * 64
        recorded_at = "2026-08-27T12:00:04Z"

        connection.execute(
            "INSERT INTO moves "
            "(id, run_id, sequence, move_type, state, payload_json, created_at, updated_at) "
            "VALUES (?, ?, 1, 'agent.run.computer_execution.v1', 'pending', '{}', ?, ?)",
            (move_id, run_id, recorded_at, recorded_at),
        )
        connection.execute(
            "UPDATE moves SET state = 'running', updated_at = ? WHERE id = ?",
            (recorded_at, move_id),
        )
        connection.execute(
            """
            UPDATE agent_run_sequential_delegations
            SET state = 'exhausted', revision = 2, allowance_reserved = 1,
                next_allowance_ordinal = 2, active_operation_id = ?,
                state_changed_at = ?
            WHERE delegation_id = ?
            """,
            (operation_id, recorded_at, delegation_id),
        )
        event_payload = {
            "schema_id": "computer.execute.intent.run_delegated.v1",
            "schema_version": 1,
            "operation_id": operation_id,
            "invocation_id": invocation_id,
            "job_id": job_id,
            "run_id": run_id,
            "move_id": move_id,
            "move_sequence": 1,
            "delegation_id": delegation_id,
            "delegation_scope_digest": delegation_scope_digest,
            "allowance_ordinal": 1,
            "physical_resource_lock_id": physical_resource_lock_id,
            "plan_commitment": plan_commitment,
            "operation_request_commitment": operation_request_commitment,
            "recorded_at": recorded_at,
        }
        connection.execute(
            "INSERT INTO events "
            "(sequence, id, event_type, actor_id, source, payload_json, created_at) "
            "VALUES (?, ?, 'kernel.computer.execution.run_delegated.intent_recorded', "
            "NULL, 'kernel.computer.execution', ?, ?)",
            (
                identity_base + 10000,
                event_id,
                json.dumps(event_payload, separators=(",", ":"), sort_keys=True),
                recorded_at,
            ),
        )
        connection.execute(
            """
            INSERT INTO agent_run_sequential_computer_operations (
                schema_id, schema_version, operation_id, invocation_id, job_id,
                run_id, move_id, move_sequence, delegation_id,
                delegation_scope_digest, allowance_ordinal, physical_resource_lock_id,
                binding_digest, policy_digest, limits_digest, plan_commitment,
                operation_request_commitment, state, intent_event_id,
                terminal_event_id, provider_outcome, created_at, updated_at
            ) VALUES (
                'computer.execute.operation_record.run_delegated.v1', 1, ?, ?, ?, ?, ?,
                1, ?, ?, 1, ?, ?, ?, ?, ?, ?, 'intent_recorded', ?, NULL, NULL, ?, ?
            )
            """,
            (
                operation_id,
                invocation_id,
                job_id,
                run_id,
                move_id,
                delegation_id,
                delegation_scope_digest,
                physical_resource_lock_id,
                "sha256:" + "2" * 64,
                "sha256:" + "5" * 64,
                "sha256:" + "6" * 64,
                plan_commitment,
                operation_request_commitment,
                event_id,
                recorded_at,
                recorded_at,
            ),
        )
        return operation_id

    @classmethod
    def _insert_sequential_delegation_fixture(
        cls,
        connection: sqlite3.Connection,
        *,
        identity_base: int,
        execution_profile: str,
        physical_resource_digit: str = "3",
    ) -> None:
        delegation_id = cls._migration_fixture_id(identity_base)
        challenge_id = cls._migration_fixture_id(identity_base + 1)
        invocation_id = cls._migration_fixture_id(identity_base + 2)
        job_id = cls._migration_fixture_id(identity_base + 3)
        run_id = cls._migration_fixture_id(identity_base + 4)
        delegation_scope_digest = "sha256:" + f"{identity_base:x}"[-1] * 64
        plan_commitment = "hmac-sha256:" + f"{identity_base + 1:x}"[-1] * 64
        timestamp = "2026-08-27T12:00:02Z"
        scope = {
            "schema_id": "computer.execute.run_delegation_scope.v1",
            "schema_version": 1,
            "delegation_id": delegation_id,
            "actor_id": "local.node.operator",
            "command_origin": "local.http",
            "authority_scope": "app_home:/tmp/brane",
            "challenge_id": challenge_id,
            "invocation_id": invocation_id,
            "job_id": job_id,
            "run_id": run_id,
            "execution_profile": execution_profile,
            "agent_binding_digest": "sha256:" + "1" * 64,
            "computer_binding_digest": "sha256:" + "2" * 64,
            "physical_resource_lock_id": "sha256:" + physical_resource_digit * 64,
            "principal_digest": "sha256:" + "4" * 64,
            "policy_digest": "sha256:" + "5" * 64,
            "limits_digest": "sha256:" + "6" * 64,
            "predicate_count": 1,
            "plan_commitment": plan_commitment,
            "computer_output_flow_id": (
                "computer.output_to_agent_bound_model_and_local_operator.v1"
            ),
            "allowance_total": 1,
            "concurrency": 1,
            "issued_at": "2026-08-27T12:00:00Z",
            "approved_at": "2026-08-27T12:00:01Z",
            "consumed_at": timestamp,
            "expires_at": "2026-08-27T12:05:02Z",
        }
        job_payload = {
            "schema_id": "agent.run.sequential.job_metadata.v1",
            "invocation_id": invocation_id,
            "delegation_id": delegation_id,
            "delegation_scope_digest": delegation_scope_digest,
            "plan_commitment": plan_commitment,
        }
        connection.execute(
            "INSERT INTO jobs (id, job_type, state, payload_json) "
            "VALUES (?, 'agent.run.v1', 'running', ?)",
            (job_id, json.dumps(job_payload, separators=(",", ":"), sort_keys=True)),
        )
        connection.execute(
            "INSERT INTO runs (id, job_id, state) VALUES (?, ?, 'running')",
            (run_id, job_id),
        )
        connection.execute(
            "INSERT INTO agent_run_sequential_delegations "
            "(schema_id, schema_version, delegation_id, challenge_id, invocation_id, "
            "job_id, run_id, delegation_scope_json, delegation_scope_digest, state, "
            "revision, allowance_reserved, next_allowance_ordinal, active_operation_id, "
            "state_changed_at, terminal_at, terminal_reason) "
            "VALUES ('computer.execute.run_delegation.v1', 1, ?, ?, ?, ?, ?, ?, ?, "
            "'active', 1, 0, 1, NULL, ?, NULL, NULL)",
            (
                delegation_id,
                challenge_id,
                invocation_id,
                job_id,
                run_id,
                json.dumps(scope, separators=(",", ":"), sort_keys=True),
                delegation_scope_digest,
                timestamp,
            ),
        )

    @staticmethod
    def _insert_pre_0023_conversation_turns(connection: sqlite3.Connection) -> None:
        created_at = "2026-08-24T12:00:00.000Z"
        conversation_ids = (
            "00000000-0000-0000-0000-000000000001",
            "00000000-0000-0000-0000-000000000002",
        )
        artifact_id = "00000000-0000-0000-0000-000000000021"
        artifact_version_id = "00000000-0000-0000-0000-000000000022"
        event_ids = tuple(f"00000000-0000-0000-0000-{value:012d}" for value in range(101, 104))
        for sequence, event_id in enumerate(event_ids, start=1):
            connection.execute(
                "INSERT INTO events "
                "(sequence, id, event_type, actor_id, source, payload_json, created_at) "
                "VALUES (?, ?, 'test.fixture', NULL, 'test', '{}', ?)",
                (sequence, event_id, created_at),
            )
        for brane_id, brane_type, source_event_id in (
            (conversation_ids[0], "core.conversation", event_ids[0]),
            (conversation_ids[1], "core.conversation", event_ids[0]),
            (
                "00000000-0000-0000-0000-000000000011",
                "core.conversation.turn",
                event_ids[1],
            ),
            (
                "00000000-0000-0000-0000-000000000012",
                "core.conversation.turn",
                event_ids[2],
            ),
            (
                "00000000-0000-0000-0000-000000000031",
                "core.message",
                event_ids[1],
            ),
            (
                "00000000-0000-0000-0000-000000000032",
                "core.message",
                event_ids[2],
            ),
            (artifact_id, "core.artifact", event_ids[2]),
            (artifact_version_id, "core.artifact.version", event_ids[2]),
        ):
            connection.execute(
                "INSERT INTO branes (id, brane_type, source_event_id, created_at) "
                "VALUES (?, ?, ?, ?)",
                (brane_id, brane_type, source_event_id, created_at),
            )

        turn_insert = """
            INSERT INTO conversation_agent_turns (
                turn_id,
                conversation_id,
                submitted_message_id,
                submitted_content_object_id,
                preset_id,
                preset_revision,
                preset_display_name,
                agent_provider_id,
                agent_provider_plugin_id,
                model_provider_id,
                model_provider_plugin_id,
                model_id,
                state,
                revision,
                command_origin,
                accepted_event_id,
                accepted_event_sequence,
                latest_event_id,
                latest_event_sequence,
                reason_code,
                reason,
                created_at,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', 1,
                      'local.http', ?, ?, ?, ?, 'queued', 'queued', ?, ?)
        """
        for position in (1, 2):
            suffix = 10 + position
            accepted_event_id = event_ids[position]
            connection.execute(
                turn_insert,
                (
                    f"00000000-0000-0000-0000-{suffix:012d}",
                    conversation_ids[position - 1],
                    f"00000000-0000-0000-0000-{30 + position:012d}",
                    str(position) * 64,
                    "preset_" + str(position) * 32,
                    "rev_" + str(position) * 32,
                    f"Profile {position}",
                    "agent.provider",
                    "agent.plugin",
                    "model.provider",
                    "model.plugin",
                    "model-id",
                    accepted_event_id,
                    position + 1,
                    accepted_event_id,
                    position + 1,
                    created_at,
                    created_at,
                ),
            )

        relation_id = "00000000-0000-0000-0000-000000000041"
        connection.execute(
            "INSERT INTO relations "
            "(id, relation_type, source_event_id, created_at, weight, schema_version) "
            "VALUES (?, 'core.conversation.turn.input_artifact_version', ?, ?, 1.0, 1)",
            (relation_id, event_ids[2], created_at),
        )
        connection.execute(
            "INSERT INTO conversation_agent_turn_attachments "
            "(turn_id, position, relation_id, artifact_id, artifact_version_id, "
            "content_object_id, display_name, media_type, size_bytes, egress_confirmed) "
            "VALUES (?, 1, ?, ?, ?, ?, 'fixture.txt', 'text/plain', 1, 1)",
            (
                "00000000-0000-0000-0000-000000000012",
                relation_id,
                artifact_id,
                artifact_version_id,
                "a" * 64,
            ),
        )

    @staticmethod
    def _insert_representative_0007_data(connection: sqlite3.Connection) -> None:
        timestamp = "2026-08-06T10:00:00.000Z"
        digest = "sha256:" + ("a" * 64)
        connection.execute(
            """
            INSERT INTO events (
                sequence, id, event_type, actor_id, source, payload_json, created_at
            ) VALUES (1, 'event-floor', 'release.upgrade.floor', 'operator',
                      'release-test', '{"preserved":true}', ?)
            """,
            (timestamp,),
        )
        connection.execute(
            "INSERT INTO settings (scope_type, scope_id, key, value_json) "
            "VALUES ('node', 'local', 'release.floor', ?)",
            ('{"preserved":true}',),
        )
        connection.execute(
            "INSERT INTO jobs (id, job_type, state, payload_json) "
            "VALUES ('job-floor', 'release.fixture', 'running', ?)",
            ('{"preserved":true}',),
        )
        connection.execute(
            "INSERT INTO runs (id, job_id, state) VALUES ('run-floor', 'job-floor', 'running')"
        )
        connection.execute(
            "INSERT INTO moves (id, run_id, sequence, move_type, state, payload_json) "
            "VALUES ('move-floor', 'run-floor', 1, 'release.fixture', 'completed', '{}')"
        )
        connection.execute(
            "INSERT INTO branes (id, brane_type, source_event_id) "
            "VALUES ('brane-floor', 'release.fixture', 'event-floor')"
        )
        connection.execute(
            "INSERT INTO relations (id, relation_type, source_event_id) "
            "VALUES ('relation-floor', 'release.links', 'event-floor')"
        )
        connection.execute(
            "INSERT INTO relation_participants "
            "(relation_id, position, role, target_type, target_id) "
            "VALUES ('relation-floor', 1, 'subject', 'brane', 'brane-floor')"
        )
        connection.execute(
            "INSERT INTO relation_participants "
            "(relation_id, position, role, target_type, target_id) "
            "VALUES ('relation-floor', 2, 'job', 'job', 'job-floor')"
        )
        connection.execute(
            """
            INSERT INTO plugin_lifecycle (
                plugin_id, name, version, state, source_root, manifest_path,
                installed_at, updated_at
            ) VALUES (
                'ai.branespace.release.fixture', 'Release fixture', '0.0.8',
                'enabled', '/tmp/release-fixture', '/tmp/release-fixture/plugin.json', ?, ?
            )
            """,
            (timestamp, timestamp),
        )
        connection.execute(
            """
            INSERT INTO permission_grants (
                caller_plugin_id, capability_name, risk_class, granted_by,
                granted_at, status
            ) VALUES (
                'ai.branespace.release.fixture', 'release.probe', 'low',
                'operator', ?, 'active'
            )
            """,
            (timestamp,),
        )
        connection.execute(
            """
            INSERT INTO command_idempotency (
                command_name, command_origin, authority_scope, idempotency_key,
                request_digest, state, created_at, updated_at, expires_at
            ) VALUES (
                'release.upgrade', 'local.cli', 'release-floor',
                'upgrade-floor-key', ?, 'in_progress', ?, ?,
                '2026-08-07T10:00:00.000Z'
            )
            """,
            (digest, timestamp, timestamp),
        )
        connection.execute(
            """
            INSERT INTO connections (
                connection_id, display_name, connection_type_id,
                declaring_plugin_id, connection_type_digest, status,
                settings_json, secret_refs_json, created_at, updated_at
            ) VALUES (
                'conn_00000000000000000000000000000001', 'Release fixture',
                'release.fixture', 'ai.branespace.release.fixture', ?, 'active',
                '{"preserved":true}', '{}', ?, ?
            )
            """,
            (digest, timestamp, timestamp),
        )
        connection.execute(
            """
            INSERT INTO connection_defaults (connection_type_id, connection_id, set_at)
            VALUES (
                'release.fixture', 'conn_00000000000000000000000000000001', ?
            )
            """,
            (timestamp,),
        )
        connection.execute(
            """
            INSERT INTO scoped_permission_grants (
                caller_plugin_id, capability_name, risk_class,
                authority_scope_schema_id, authority_scope_json,
                authority_scope_digest, granted_by, granted_at, status
            ) VALUES (
                'ai.branespace.release.fixture', 'release.probe', 'low',
                'release.scope.v1', '{}', ?, 'operator', ?, 'active'
            )
            """,
            (digest, timestamp),
        )
