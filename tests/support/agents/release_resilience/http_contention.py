from __future__ import annotations

import json
import time
import unittest
from concurrent.futures import Future
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient
from httpx import Response

from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
    parse_agent_run_sequential_command_result,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from tests.support.agents.sequential.runtime import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    _copy_contract_stewards,
    _write_agent_plugin,
)
from tests.support.models import provider_options as model_fixtures
from tests.support.models.inference_provider import grant_scoped_model_infer
from tests.support.plugins.lifecycle import install_enable_activate_plugin

AUTHORITY_TOKEN = "sequential-contention-authority"
START_PATH = "/api/v1/agent-runs/sequential"
PREPARE_PATH = f"{START_PATH}/challenges"
OPTIONS_PATH = f"{START_PATH}/composition-options"
PROFILE = "agent.run.sequential.trusted_host.v1"
COMMAND_NAME = "kernel.agent_runs.invoke"

FIRST_GOAL = "contention-first-run"
SECOND_GOAL = "contention-second-run"
FIRST_KEY = "contention-first-start"
SECOND_KEY = "contention-second-start"

ALIAS_A_PLUGIN_ID = "ai.branespace.fixture.sequential_contention_alias_a"
ALIAS_A_PROVIDER_ID = f"{ALIAS_A_PLUGIN_ID}.local"
ALIAS_A_LABEL = "Sequential contention alias A"
ALIAS_B_PLUGIN_ID = "ai.branespace.fixture.sequential_contention_alias_b"
ALIAS_B_PROVIDER_ID = f"{ALIAS_B_PLUGIN_ID}.local"
ALIAS_B_LABEL = "Sequential contention alias B"

WAIT_SECONDS = 30.0


class ContentionPaths:
    def __init__(self, root: Path) -> None:
        self.first_agent_entered = root / "first-agent-entered"
        self.second_agent_entered = root / "second-agent-entered"
        self.first_agent_release = root / "first-agent-release"
        self.second_agent_release = root / "second-agent-release"
        self.alias_a_dispatch_log = root / "alias-a-dispatch.log"
        self.alias_a_provider_release = root / "alias-a-provider-release"
        self.alias_b_dispatch_log = root / "alias-b-dispatch.log"


class RunIdentity:
    def __init__(self, row: object) -> None:
        values = tuple(row)  # type: ignore[arg-type]
        (
            self.challenge_id,
            self.invocation_id,
            self.job_id,
            self.run_id,
            self.delegation_id,
            self.resource_reference,
            self.computer_binding_digest,
            self.physical_resource_lock_id,
        ) = values

    @property
    def result_identity(self) -> tuple[str, str, str, str, str]:
        return (
            self.challenge_id,
            self.invocation_id,
            self.job_id,
            self.run_id,
            self.delegation_id,
        )


class ApprovalTerminal:
    def __init__(self, packet: dict[str, object]) -> None:
        self._packet = packet
        self.read_calls = 0
        self.present_calls = 0

    def __enter__(self) -> ApprovalTerminal:
        return self

    def __exit__(self, *values: object) -> None:
        del values

    def read_hidden_sequential_run_challenge_packet(self) -> bytes:
        self.read_calls += 1
        return canonical_json_bytes(self._packet)

    def present_and_confirm(
        self,
        *,
        display_bytes: bytes,
        expected_phrase: bytes,
    ) -> bool:
        self.present_calls += 1
        token = str(self._packet["challenge_token"]).encode("ascii")
        if token in display_bytes or b"challenge_token" in display_bytes:
            raise AssertionError("challenge token leaked into the approval display")
        if not expected_phrase.startswith(b"run ") or len(expected_phrase) != 20:
            raise AssertionError("approval phrase is not exact")
        return True


def arrange_fixture(
    root: Path,
    *,
    paths: ContentionPaths,
) -> model_fixtures._OptionsFixture:
    inference_option = (
        "return _envelope([{'model_id': MODEL_ID, 'availability': 'available', "
        "'resolved_target': None}])"
    )
    arranged = model_fixtures._build_fixture(
        root,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        resolver_body=model_fixtures._resolver_body(return_source=inference_option),
    )
    source_root = arranged.plugin_source_root
    _copy_contract_stewards(source_root)
    _write_agent_plugin(
        source_root,
        handler_source=_agent_source(paths),
        handler_name="handle",
    )
    _write_computer_alias(
        source_root,
        plugin_dir_name="sequential_contention_alias_a",
        plugin_id=ALIAS_A_PLUGIN_ID,
        provider_id=ALIAS_A_PROVIDER_ID,
        provider_resource_id="sequential.contention.alias_a",
        display_label=ALIAS_A_LABEL,
        dispatch_log=paths.alias_a_dispatch_log,
        release_path=paths.alias_a_provider_release,
    )
    _write_computer_alias(
        source_root,
        plugin_dir_name="sequential_contention_alias_b",
        plugin_id=ALIAS_B_PLUGIN_ID,
        provider_id=ALIAS_B_PROVIDER_ID,
        provider_resource_id="sequential.contention.alias_b",
        display_label=ALIAS_B_LABEL,
        dispatch_log=paths.alias_b_dispatch_log,
        release_path=None,
    )
    for plugin_id in (
        "ai.branespace.core.agent_runtime",
        "ai.branespace.core.computer_resources",
        AGENT_PLUGIN_ID,
        ALIAS_A_PLUGIN_ID,
        ALIAS_B_PLUGIN_ID,
    ):
        install_enable_activate_plugin(arranged.app_home, plugin_id, source_root)
    grant_scoped_model_infer(
        arranged.app_home,
        caller_plugin_id=AGENT_PLUGIN_ID,
        provider_id=model_fixtures.PROVIDER_ID,
        provider_plugin_id=model_fixtures.PROVIDER_PLUGIN_ID,
        model_id=model_fixtures.MODEL_ID,
        provider_class="deterministic_test",
        data_egress_class="none",
        connection_type_id=model_fixtures.CONNECTION_TYPE_ID,
    )
    return arranged


def _agent_source(paths: ContentionPaths) -> str:
    return f"""from pathlib import Path
import time

FIRST_GOAL = {FIRST_GOAL!r}
SECOND_GOAL = {SECOND_GOAL!r}
FIRST_ENTERED = Path({str(paths.first_agent_entered)!r})
SECOND_ENTERED = Path({str(paths.second_agent_entered)!r})
FIRST_RELEASE = Path({str(paths.first_agent_release)!r})
SECOND_RELEASE = Path({str(paths.second_agent_release)!r})


def _wait_for_release(path):
    deadline = time.monotonic() + {WAIT_SECONDS!r}
    while not path.exists():
        if time.monotonic() >= deadline:
            raise AssertionError("agent pre-T1 fixture barrier timed out")
        time.sleep(0.005)


def handle(request, context):
    goal = request["goal"][0]["text"]
    if goal == FIRST_GOAL:
        FIRST_ENTERED.write_text("entered\\n", encoding="utf-8")
        _wait_for_release(FIRST_RELEASE)
    elif goal == SECOND_GOAL:
        SECOND_ENTERED.write_text("entered\\n", encoding="utf-8")
        _wait_for_release(SECOND_RELEASE)
    else:
        raise AssertionError("unexpected contention fixture goal")
    observed = context.execute_bound_computer(request={{
        "schema_version": 1,
        "executable": "/bin/printf",
        "arguments": ["%s", goal],
        "cwd": "/tmp",
    }})
    if observed["response"]["outcome"] != "launch_failed":
        raise AssertionError("computer response changed")
    return {{
        "schema_version": 1,
        "output": [{{"type": "text", "text": goal + "-completed"}}],
    }}
"""


def _write_computer_alias(
    source_root: Path,
    *,
    plugin_dir_name: str,
    plugin_id: str,
    provider_id: str,
    provider_resource_id: str,
    display_label: str,
    dispatch_log: Path,
    release_path: Path | None,
) -> None:
    plugin = source_root / plugin_dir_name
    plugin.mkdir()
    contract_reference = {
        "steward_plugin_id": COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        "contract_digest": COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    }
    manifest = {
        "id": plugin_id,
        "name": display_label,
        "version": "0.1.0",
        "type": "provider",
        "entrypoints": {"python": "runtime:register"},
        "runtime_artifacts": ["runtime.py"],
        "capabilities": {
            "provides": [
                {
                    "name": "computer.execute",
                    "risk_class": "critical",
                    "contract_references": [contract_reference],
                }
            ],
            "requires": [],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    (plugin / "plugin.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    wait_source = ""
    if release_path is not None:
        wait_source = f"""    release = Path({str(release_path)!r})
    deadline = time.monotonic() + {WAIT_SECONDS!r}
    while not release.exists():
        if context.cancellation_requested():
            return ComputerExecutionResponse.from_payload(
                {{"schema_version": 1, "outcome": "cancelled"}},
                contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            )
        if time.monotonic() >= deadline:
            raise AssertionError("provider post-T1 fixture barrier timed out")
        time.sleep(0.005)
"""
    runtime = f"""from pathlib import Path
import time

from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionResponse,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import ComputerExecutionLimits
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceAffordances,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceShellProfile,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
)
from branespace.kernel.domain.governance.permissions import RiskClass


def resource():
    return ComputerResourceDescriptorDeclaration(
        schema_id=COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
        provider_resource_id={provider_resource_id!r},
        provider_principal_revision="sequential-contention-principal-v1",
        display_label={display_label!r},
        target_kind="local_current_host",
        platform_family="macos",
        platform_release="15.5",
        platform_build="24F74",
        architecture="arm64",
        shell_profiles=(ComputerResourceShellProfile(
            shell_profile_id="shell.posix.sh.v1",
            executable="/bin/sh",
            executable_revision="sequential-contention-shell-v1",
            dialect_id="shell.posix.v1",
        ),),
        principal_class="current_user",
        trust_class="trusted_host",
        containment="none",
        affordances=ComputerResourceAffordances(
            filesystem="ambient", network="ambient", persistence="ambient",
            stdin="eof", pty="unsupported", streaming="buffered",
            background="unsupported", descendant_lifetime="unmanaged",
        ),
        limits=ComputerExecutionLimits(
            schema_id=COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
            deadline_milliseconds=120000,
            stdout_bytes=786432,
            stderr_bytes=786432,
            argument_count=128,
            argument_bytes=8192,
            aggregate_argument_bytes=65536,
            command_line_limit=None,
            command_line_unit="none",
            concurrency=1,
        ),
    )


def execute(request, context):
    del request
    with open({str(dispatch_log)!r}, "a", encoding="utf-8") as stream:
        stream.write("dispatched\\n")
{wait_source}    return ComputerExecutionResponse.from_payload(
        {{"schema_version": 1, "outcome": "launch_failed"}},
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )


def register(context):
    context.provide_capability(
        provider_id={provider_id!r},
        capability_name="computer.execute",
        risk_class=RiskClass.CRITICAL,
        handler=execute,
    )
    context.declare_computer_resource_resolver(
        provider_id={provider_id!r},
        resolver=resource,
    )
    context.declare_provider_contract(
        provider_id={provider_id!r},
        steward_plugin_id={COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID!r},
        contract_digest={COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST!r},
    )
"""
    (plugin / "runtime.py").write_text(runtime, encoding="utf-8")


def prepare_request(*, resource_reference: str, goal: str) -> dict[str, object]:
    return {
        "schema_id": "agent.run.prepare_request.sequential_trusted_host.v1",
        "schema_version": 1,
        "agent_provider_id": AGENT_PROVIDER_ID,
        "model_provider_id": model_fixtures.PROVIDER_ID,
        "model_id": model_fixtures.MODEL_ID,
        "presenter_session_id": None,
        "memory_mode": "disabled",
        "memory_recall_provider_id": None,
        "memory_observe_provider_id": None,
        "memory_scope_id": None,
        "resource_reference": resource_reference,
        "computer_cwd": "/tmp",
        "computer_predicates": [
            {
                "schema_id": "computer.execute.predicate.run_delegated.v1",
                "schema_version": 1,
                "predicate_ordinal": 1,
                "approval_requirement": "run_delegated",
                "predicate_kind": "exact_executable",
                "executable": "/bin/printf",
            }
        ],
        "computer_allowance": 1,
        "delegation_lifetime_seconds": 300,
        "request": {
            "schema_version": 1,
            "goal": [{"type": "text", "text": goal}],
            "metadata": {},
        },
    }


def authorization() -> dict[str, str]:
    return {"Authorization": f"Bearer {AUTHORITY_TOKEN}"}


def start_run(
    client: TestClient,
    *,
    packet: dict[str, object],
    idempotency_key: str,
) -> Response:
    return client.post(
        START_PATH,
        headers={**authorization(), "Idempotency-Key": idempotency_key},
        json=packet,
    )


def exact_start_result(test: unittest.TestCase, response: Response) -> dict[str, object]:
    test.assertEqual(response.status_code, 200, response.text)
    test.assertEqual(response.headers["cache-control"], "no-store")
    payload = response.json()
    exact = parse_agent_run_sequential_command_result(
        payload,
        command_namespace=AgentRunSequentialCommandNamespace.START,
    )
    test.assertEqual(exact.to_payload(), payload)
    return payload


def consumed_identity(home: Path, *, challenge_id: object) -> RunIdentity:
    with closing(connect_existing_database(database_path(home))) as connection:
        row = connection.execute(
            """
            SELECT challenge_id, invocation_id, job_id, run_id, delegation_id,
                   resource_reference, computer_binding_digest,
                   physical_resource_lock_id
            FROM agent_run_sequential_supervised_challenges
            WHERE challenge_id = ? AND state = 'consumed'
            """,
            (challenge_id,),
        ).fetchone()
    if row is None:
        raise AssertionError("sequential challenge did not reach consumed lifecycle")
    return RunIdentity(row)


def job_run_states(connection: object, identity: RunIdentity) -> tuple[str, str]:
    row = connection.execute(  # type: ignore[attr-defined]
        """
        SELECT jobs.state, runs.state
        FROM jobs JOIN runs ON runs.job_id = jobs.id
        WHERE jobs.id = ? AND runs.id = ?
        """,
        (identity.job_id, identity.run_id),
    ).fetchone()
    return tuple(row)


def delegation_state(
    connection: object,
    identity: RunIdentity,
) -> tuple[str, int, int, str | None, str | None]:
    row = connection.execute(  # type: ignore[attr-defined]
        """
        SELECT state, allowance_reserved, next_allowance_ordinal,
               active_operation_id, terminal_reason
        FROM agent_run_sequential_delegations
        WHERE delegation_id = ? AND job_id = ? AND run_id = ?
        """,
        (identity.delegation_id, identity.job_id, identity.run_id),
    ).fetchone()
    return tuple(row)


def prefix_state(
    connection: object,
    identity: RunIdentity,
) -> tuple[int, str | None, str | None]:
    row = connection.execute(  # type: ignore[attr-defined]
        """
        SELECT move_count, last_move_id, last_move_state
        FROM agent_run_sequential_move_prefixes
        WHERE delegation_id = ? AND run_id = ?
        """,
        (identity.delegation_id, identity.run_id),
    ).fetchone()
    return tuple(row)


def run_move_count(connection: object, identity: RunIdentity) -> int:
    return connection.execute(  # type: ignore[attr-defined]
        "SELECT COUNT(*) FROM moves WHERE run_id = ?",
        (identity.run_id,),
    ).fetchone()[0]


def run_operation_count(connection: object, identity: RunIdentity) -> int:
    return connection.execute(  # type: ignore[attr-defined]
        "SELECT COUNT(*) FROM agent_run_sequential_computer_operations WHERE run_id = ?",
        (identity.run_id,),
    ).fetchone()[0]


def move_id(connection: object, identity: RunIdentity) -> str:
    return connection.execute(  # type: ignore[attr-defined]
        "SELECT id FROM moves WHERE run_id = ? AND sequence = 1",
        (identity.run_id,),
    ).fetchone()[0]


def move_state(connection: object, identity: RunIdentity) -> str:
    return connection.execute(  # type: ignore[attr-defined]
        "SELECT state FROM moves WHERE run_id = ? AND sequence = 1",
        (identity.run_id,),
    ).fetchone()[0]


def operation_state(
    connection: object,
    identity: RunIdentity,
) -> tuple[str, str | None, str | None]:
    row = connection.execute(  # type: ignore[attr-defined]
        """
        SELECT state, provider_outcome, terminal_event_id
        FROM agent_run_sequential_computer_operations
        WHERE run_id = ?
        """,
        (identity.run_id,),
    ).fetchone()
    return tuple(row)


def t1_ownership(connection: object, identity: RunIdentity) -> tuple[object, ...]:
    move = connection.execute(  # type: ignore[attr-defined]
        "SELECT id, state, updated_at FROM moves WHERE run_id = ? AND sequence = 1",
        (identity.run_id,),
    ).fetchone()
    operation = connection.execute(  # type: ignore[attr-defined]
        """
        SELECT state, operation_id, terminal_event_id, provider_outcome,
               intent_event_id, updated_at
        FROM agent_run_sequential_computer_operations
        WHERE run_id = ?
        """,
        (identity.run_id,),
    ).fetchone()
    reservation = connection.execute(  # type: ignore[attr-defined]
        """
        SELECT physical_resource_lock_id, operation_schema_id, operation_id, reserved_at
        FROM computer_execution_physical_resource_reservations
        """
    ).fetchone()
    delegation = connection.execute(  # type: ignore[attr-defined]
        """
        SELECT state, revision, allowance_reserved, next_allowance_ordinal,
               active_operation_id, state_changed_at
        FROM agent_run_sequential_delegations
        WHERE delegation_id = ?
        """,
        (identity.delegation_id,),
    ).fetchone()
    if any(value is None for value in (move, operation, reservation, delegation)):
        raise AssertionError("first Run T1 ownership is incomplete")
    return (tuple(move), tuple(operation), tuple(reservation), tuple(delegation))


def reservation_rows(connection: object) -> tuple[tuple[object, ...], ...]:
    rows = connection.execute(  # type: ignore[attr-defined]
        """
        SELECT physical_resource_lock_id, operation_schema_id, operation_id, reserved_at
        FROM computer_execution_physical_resource_reservations
        ORDER BY physical_resource_lock_id
        """
    ).fetchall()
    return tuple(tuple(row) for row in rows)


def computer_fact_counts(connection: object) -> tuple[int, int, int]:
    intent_count = connection.execute(  # type: ignore[attr-defined]
        "SELECT COUNT(*) FROM events WHERE event_type = ?",
        (SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,),
    ).fetchone()[0]
    terminal_count = connection.execute(  # type: ignore[attr-defined]
        "SELECT COUNT(*) FROM events WHERE event_type = ?",
        (SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,),
    ).fetchone()[0]
    relation_count = connection.execute(  # type: ignore[attr-defined]
        "SELECT COUNT(*) FROM relations WHERE relation_type = ?",
        (SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,),
    ).fetchone()[0]
    return intent_count, terminal_count, relation_count


def idempotency_states(connection: object) -> tuple[tuple[str, str], ...]:
    rows = connection.execute(  # type: ignore[attr-defined]
        """
        SELECT idempotency_key, state
        FROM command_idempotency
        WHERE command_name = ? AND command_origin = 'local.http'
          AND profile_namespace = ?
          AND idempotency_key IN (?, ?)
        ORDER BY idempotency_key
        """,
        (COMMAND_NAME, PROFILE, FIRST_KEY, SECOND_KEY),
    ).fetchall()
    return tuple(tuple(row) for row in rows)


def idempotency_records(connection: object) -> tuple[tuple[object, ...], ...]:
    rows = connection.execute(  # type: ignore[attr-defined]
        """
        SELECT idempotency_key, state, failure_category, failure_reason, invocation_id
        FROM command_idempotency
        WHERE command_name = ? AND command_origin = 'local.http'
          AND profile_namespace = ?
          AND idempotency_key IN (?, ?)
        ORDER BY idempotency_key
        """,
        (COMMAND_NAME, PROFILE, FIRST_KEY, SECOND_KEY),
    ).fetchall()
    return tuple(tuple(row) for row in rows)


def result_identity(body: dict[str, object]) -> tuple[object, ...]:
    return tuple(
        body[field]
        for field in (
            "challenge_id",
            "invocation_id",
            "job_id",
            "run_id",
            "delegation_id",
        )
    )


def logical_snapshot(home: Path) -> tuple[str, ...]:
    with closing(connect_existing_database(database_path(home))) as connection:
        return tuple(connection.iterdump())


def call_count(path: Path) -> int:
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def release(path: Path) -> None:
    path.write_text("release\n", encoding="utf-8")


def wait_for_path(path: Path, *, future: Future[Response]) -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while not path.exists():
        if future.done():
            response = future.result()
            raise AssertionError(
                f"fixture barrier {path.name} was not reached: "
                f"HTTP {response.status_code} {response.text}"
            )
        if time.monotonic() >= deadline:
            raise AssertionError(f"fixture barrier {path.name} timed out")
        time.sleep(0.01)


__all__ = (
    "ALIAS_A_LABEL",
    "ALIAS_B_LABEL",
    "AUTHORITY_TOKEN",
    "ApprovalTerminal",
    "ContentionPaths",
    "FIRST_GOAL",
    "FIRST_KEY",
    "OPTIONS_PATH",
    "PREPARE_PATH",
    "PROFILE",
    "RunIdentity",
    "SECOND_GOAL",
    "SECOND_KEY",
    "WAIT_SECONDS",
    "arrange_fixture",
    "authorization",
    "call_count",
    "computer_fact_counts",
    "consumed_identity",
    "delegation_state",
    "exact_start_result",
    "idempotency_records",
    "idempotency_states",
    "job_run_states",
    "logical_snapshot",
    "move_id",
    "move_state",
    "operation_state",
    "prefix_state",
    "prepare_request",
    "release",
    "reservation_rows",
    "result_identity",
    "run_move_count",
    "run_operation_count",
    "start_run",
    "t1_ownership",
    "wait_for_path",
)
