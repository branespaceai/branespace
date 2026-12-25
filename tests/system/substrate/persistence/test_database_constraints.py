from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from tests.support.substrate.database import seed_event

_INSERT_JOB = "INSERT INTO jobs (id, job_type, state, payload_json) VALUES (?, ?, ?, ?)"
_INSERT_RUN = "INSERT INTO runs (id, job_id, state) VALUES (?, ?, ?)"
_INSERT_MOVE = """
    INSERT INTO moves (id, run_id, sequence, move_type, state, payload_json)
    VALUES (?, ?, ?, ?, ?, ?)
"""


class DatabaseConstraintTests(unittest.TestCase):
    def setUp(self) -> None:
        tmpdir = self.enterContext(tempfile.TemporaryDirectory())
        app_home = ensure_home(Path(tmpdir) / ".branespace")
        initialize_database(app_home)
        self.connection = self.enterContext(closing(connect_database(database_path(app_home))))

    def _seed_run(self) -> None:
        self.connection.execute(_INSERT_JOB, ("job-1", "user.request", "queued", "{}"))
        self.connection.execute(_INSERT_RUN, ("run-1", "job-1", "queued"))

    def _assert_invalid_writes(self, sql: str, *cases: tuple[str, tuple]) -> None:
        for label, parameters in cases:
            with self.subTest(label=label), self.assertRaises(sqlite3.IntegrityError):
                self.connection.execute(sql, parameters)

    def test_command_idempotency_schema_rejects_invalid_direct_writes(self) -> None:
        valid_values = {
            "command_name": "kernel.capability_invocations.invoke",
            "command_origin": "local.http",
            "authority_scope": "app_home:/tmp/branespace",
            "profile_namespace": "",
            "caller_plugin_id": "",
            "capability_name": "",
            "requested_provider_id": "",
            "idempotency_key": "request-1",
            "request_digest": f"sha256:{'a' * 64}",
            "state": "in_progress",
            "selected_provider_id": "",
            "invocation_id": "",
            "trace_event_id": "",
            "trace_event_sequence": None,
            "failure_category": "",
            "failure_reason": "",
            "created_at": "2026-06-24T10:00:00Z",
            "updated_at": "2026-06-24T10:00:00Z",
            "expires_at": "2026-06-25T10:00:00Z",
        }
        insert_sql = """
            INSERT INTO command_idempotency (
                command_name, command_origin, authority_scope, profile_namespace,
                caller_plugin_id, capability_name, requested_provider_id,
                idempotency_key, request_digest, state, selected_provider_id,
                invocation_id, trace_event_id, trace_event_sequence,
                failure_category, failure_reason, created_at, updated_at, expires_at
            )
            VALUES (
                :command_name, :command_origin, :authority_scope, :profile_namespace,
                :caller_plugin_id, :capability_name, :requested_provider_id,
                :idempotency_key, :request_digest, :state, :selected_provider_id,
                :invocation_id, :trace_event_id, :trace_event_sequence,
                :failure_category, :failure_reason, :created_at, :updated_at, :expires_at
            )
        """
        invalid_writes = (
            ("command name must not be padded", {"command_name": " padded.command "}),
            (
                "profile namespace must be a lowercase dotted identifier",
                {"profile_namespace": "Agent.run.v1"},
            ),
            (
                "profile namespace segments must start with a letter",
                {"profile_namespace": "agent.1run.v1"},
            ),
            (
                "profile namespace must be bounded",
                {"profile_namespace": "a" * 256},
            ),
            (
                "profile namespace must not contain an embedded NUL",
                {"profile_namespace": "agent.run\x00PRIVATE.v1"},
            ),
            ("state must be supported", {"state": "unknown"}),
            ("idempotency key must not be blank", {"idempotency_key": "   "}),
            ("digest must not be short", {"request_digest": f"sha256:{'a' * 63}"}),
            ("digest must be lowercase", {"request_digest": f"sha256:{'A' * 64}"}),
            ("digest must be hex", {"request_digest": f"sha256:{'g' * 64}"}),
            (
                "trace event sequence must be positive",
                {"trace_event_id": "event-1", "trace_event_sequence": 0},
            ),
            (
                "trace event sequence must reject real values",
                {"trace_event_id": "event-1", "trace_event_sequence": 1.5},
            ),
            (
                "trace event sequence must reject numeric text values",
                {"trace_event_id": "event-1", "trace_event_sequence": "1.5"},
            ),
            (
                "trace event sequence must reject integer text values",
                {"trace_event_id": "event-1", "trace_event_sequence": "1"},
            ),
            (
                "trace event sequence must reject text values",
                {"trace_event_id": "event-1", "trace_event_sequence": "abc"},
            ),
            (
                "trace event id requires sequence",
                {"trace_event_id": "event-1", "trace_event_sequence": None},
            ),
            (
                "trace event sequence requires id",
                {"trace_event_id": "", "trace_event_sequence": 1},
            ),
            (
                "failure category must be bounded",
                {"failure_category": "c" * 65},
            ),
            (
                "failure category must reject spaces",
                {"failure_category": "provider error"},
            ),
            (
                "failure category must reject uppercase",
                {"failure_category": "ProviderError"},
            ),
            (
                "failure category must reject source paths",
                {"failure_category": "/tmp/plugin.py"},
            ),
            (
                "failure category must reject secret-shaped text",
                {"failure_category": "secret=abc"},
            ),
            (
                "failure category must reject leading dot",
                {"failure_category": ".hidden"},
            ),
            (
                "failure category must reject numeric text",
                {"failure_category": "123"},
            ),
            (
                "failure category must reject direct numeric values",
                {"failure_category": 123},
            ),
            (
                "failure reason must be bounded",
                {"failure_reason": "r" * 257},
            ),
            (
                "failure reason must reject spaces",
                {"failure_reason": "provider error"},
            ),
            (
                "failure reason must reject uppercase",
                {"failure_reason": "ProviderError"},
            ),
            (
                "failure reason must reject source paths",
                {"failure_reason": "/tmp/plugin.py"},
            ),
            (
                "failure reason must reject secret-shaped text",
                {"failure_reason": "secret=abc"},
            ),
            (
                "failure reason must reject leading dot",
                {"failure_reason": ".hidden"},
            ),
            (
                "failure reason must reject numeric text",
                {"failure_reason": "123"},
            ),
            (
                "failure reason must reject direct numeric values",
                {"failure_reason": 123},
            ),
        )

        for index, (label, overrides) in enumerate(invalid_writes, start=1):
            values = valid_values | {"idempotency_key": f"request-{index}"} | overrides
            with self.subTest(label=label), self.assertRaises(sqlite3.IntegrityError):
                self.connection.execute(insert_sql, values)

    def test_brane_relation_schema_rejects_invalid_direct_writes(self) -> None:
        event_id = seed_event(self.connection)
        insert_brane = "INSERT INTO branes (id, brane_type, source_event_id) VALUES (?, ?, ?)"
        insert_relation = """
            INSERT INTO relations (id, relation_type, source_event_id) VALUES (?, ?, ?)
        """
        self.connection.execute(insert_brane, ("brane-1", "core.message", event_id))
        self.connection.execute(insert_relation, ("relation-1", "derived_from", event_id))

        self._assert_invalid_writes(
            insert_brane,
            ("brane id must not be null", (None, "core.message", event_id)),
            ("brane id must not be blank", ("   ", "core.message", event_id)),
            ("brane id must not be padded", (" brane-padded-id ", "core.message", event_id)),
            ("brane type must not be blank", ("brane-blank-type", "   ", event_id)),
            (
                "brane type must not be padded",
                ("brane-padded-type", " core.message ", event_id),
            ),
        )
        self._assert_invalid_writes(
            insert_relation,
            ("relation id must not be null", (None, "derived_from", event_id)),
            ("relation id must not be blank", ("   ", "derived_from", event_id)),
            (
                "relation id must not be padded",
                (" relation-padded-id ", "derived_from", event_id),
            ),
            ("relation type must not be blank", ("relation-blank-type", "   ", event_id)),
            (
                "relation type must not be padded",
                ("relation-padded-type", " derived_from ", event_id),
            ),
        )
        self._assert_invalid_writes(
            """
                INSERT INTO relation_participants (relation_id, position, role, target_type, target_id)
                VALUES (?, ?, ?, ?, ?)
            """,
            (
                "participant role must not be blank",
                ("relation-1", 1, "   ", "brane", "brane-1"),
            ),
            (
                "participant role must not be padded",
                ("relation-1", 1, " source ", "brane", "brane-1"),
            ),
            (
                "participant target type must be supported",
                ("relation-1", 1, "source", "unsupported", "target-1"),
            ),
            (
                "participant target id must not be padded",
                ("relation-1", 1, "source", "event", " event-1 "),
            ),
            (
                "participant target id must not be blank",
                ("relation-1", 1, "source", "event", "   "),
            ),
        )

    def test_runtime_schema_rejects_invalid_direct_ids(self) -> None:
        self._seed_run()

        self._assert_invalid_writes(
            _INSERT_JOB,
            ("job id must not be null", (None, "user.request", "queued", "{}")),
            ("job id must not be blank", ("   ", "user.request", "queued", "{}")),
            ("job id must not be padded", (" job-padded-id ", "user.request", "queued", "{}")),
            (
                "job type must not be padded",
                ("job-padded-type", " user.request ", "queued", "{}"),
            ),
        )
        self._assert_invalid_writes(
            _INSERT_RUN,
            ("run id must not be null", (None, "job-1", "queued")),
            ("run id must not be blank", ("   ", "job-1", "queued")),
            ("run id must not be padded", (" run-padded-id ", "job-1", "queued")),
        )
        self._assert_invalid_writes(
            _INSERT_MOVE,
            (
                "move id must not be null",
                (None, "run-1", 1, "capability.request", "pending", "{}"),
            ),
            (
                "move id must not be padded",
                (" move-padded-id ", "run-1", 1, "capability.request", "pending", "{}"),
            ),
            (
                "move type must not be padded",
                ("move-padded-type", "run-1", 1, " capability.request ", "pending", "{}"),
            ),
            (
                "move id must not be blank",
                ("   ", "run-1", 1, "capability.request", "pending", "{}"),
            ),
        )

    def test_plugin_lifecycle_schema_rejects_invalid_direct_writes(self) -> None:
        insert_plugin = """
            INSERT INTO plugin_lifecycle (
                plugin_id, name, version, state, source_root, manifest_path
            )
            VALUES (?, ?, ?, ?, ?, ?)
        """

        def plugin_row(
            plugin_id, *, state="installed", manifest_path="/fixture/plugins/fixture/plugin.json"
        ):
            return (plugin_id, "Fixture", "0.1.0", state, "/fixture/plugins", manifest_path)

        self.connection.execute(insert_plugin, plugin_row("ai.branespace.fixture.valid"))

        self._assert_invalid_writes(
            insert_plugin,
            ("plugin id must not be null", plugin_row(None)),
            ("plugin id must not be blank", plugin_row("   ")),
            ("plugin id must not be padded", plugin_row(" ai.branespace.fixture.padded ")),
            (
                "plugin lifecycle state must be durable only",
                plugin_row("ai.branespace.fixture.activated", state="activated"),
            ),
            (
                "plugin lifecycle state must not be source discovered",
                plugin_row("ai.branespace.fixture.source", state="source_discovered"),
            ),
            (
                "manifest path must not be padded",
                plugin_row(
                    "ai.branespace.fixture.path",
                    manifest_path=" /fixture/plugins/fixture/plugin.json ",
                ),
            ),
        )

    def test_json_columns_reject_invalid_direct_writes(self) -> None:
        self._seed_run()

        self._assert_invalid_writes(
            "INSERT INTO events (id, event_type, source, payload_json) VALUES (?, ?, ?, ?)",
            (
                "event payload must be valid JSON object",
                ("event-bad-json", "kernel.test", "test", "not-json"),
            ),
            (
                "event payload must not be JSON array",
                ("event-array", "kernel.test", "test", "[]"),
            ),
        )
        self._assert_invalid_writes(
            "INSERT INTO settings (scope_type, scope_id, key, value_json) VALUES (?, ?, ?, ?)",
            ("setting value must be valid JSON", ("global", "default", "bad-json", "not-json")),
        )
        self._assert_invalid_writes(
            _INSERT_JOB,
            (
                "job payload must be valid JSON object",
                ("job-bad-json", "user.request", "queued", "not-json"),
            ),
            (
                "job payload must not be JSON scalar",
                ("job-scalar", "user.request", "queued", "1"),
            ),
        )
        self._assert_invalid_writes(
            _INSERT_MOVE,
            (
                "move payload must be valid JSON object",
                ("move-bad-json", "run-1", 1, "capability.request", "pending", "not-json"),
            ),
            (
                "move payload must not be JSON array",
                ("move-array", "run-1", 1, "capability.request", "pending", "[]"),
            ),
        )

    def test_event_sequence_must_be_positive_at_database_boundary(self) -> None:
        for sequence in (0, -1):
            with self.subTest(sequence=sequence), self.assertRaises(sqlite3.IntegrityError):
                self.connection.execute(
                    """
                    INSERT INTO events (sequence, id, event_type, source, payload_json)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (sequence, f"event-{sequence}", "kernel.test", "test", "{}"),
                )


if __name__ == "__main__":
    unittest.main()
