"""Real gateway and process stop; fixture outer Run, issuer and human consent."""

import socket
import subprocess
import sys
from contextlib import contextmanager
from datetime import UTC, datetime
from time import sleep
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.oauth.writer_owner import _macos_process_birth
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.tools.execution.local import ToolInvocationOutcomeUnknown
from branespace.app.services.governance.authorizations.lifecycle import reconciliation
from branespace.bootstrap.storage.runtime import RUNTIME_LOCK_FILENAME
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    sequential_agent_run_authority_scope,
    sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.agents.function_tools.remote_storage.oauth_fixture import OAuthToolFixture
from tests.support.extensions.mcp_gateway import fault_server


class RecoveryFixture(OAuthToolFixture):
    @contextmanager
    def network(self, documents):
        # The issuer fixture supplies synthetic public DNS. A separate real
        # runtime owner must still resolve its literal loopback address locally.
        resolve = socket.getaddrinfo
        with super().network(documents):
            issuer_dns = socket.getaddrinfo

            def lookup(host, *args, **kwargs):
                return (resolve if host in {"127.0.0.1", "::1"} else issuer_dns)(
                    host, *args, **kwargs
                )

            with patch.object(socket, "getaddrinfo", lookup):
                yield

    def arrange_runtime(self):
        initiator = AgentRunInitiator.for_local_operator(command_origin="local.cli")
        commitment = "hmac-sha256:" + "a" * 64
        authority = sequential_agent_run_authority_scope(
            initiator=initiator, binding=self.outer, plan_commitment=commitment
        )
        metadata = sequential_agent_run_job_metadata(
            invocation_id=str(uuid4()),
            initiator=initiator,
            binding=self.outer,
            authority_scope=authority,
            delegation_id=str(uuid4()),
            delegation_scope_digest="sha256:" + "b" * 64,
            plan_commitment=commitment,
        )
        actor = self.outer.payload["agent_provider_plugin_id"]
        with self.provider.session() as storage, storage.transaction() as scope:
            runtime = RuntimeService(
                runtime=storage.runtime, events=storage.events, transactions=storage.transactions
            )
            self.history = storage.history.current(scope=scope)
            job = runtime.create_job_in_current_transaction(
                scope=scope,
                job_type="agent.run.v1",
                payload=metadata,
                actor_id=initiator.payload["actor_id"],
            )
            runtime.transition_job_in_current_transaction(
                scope=scope, job_id=job.id, state=JobState.RUNNING, actor_id=actor
            )
            run = runtime.create_run_in_current_transaction(
                scope=scope, job_id=job.id, actor_id=actor
            )
            runtime.transition_run_in_current_transaction(
                scope=scope, run_id=run.id, state=RunState.RUNNING, actor_id=actor
            )
            move = runtime.create_move_in_current_transaction(
                scope=scope,
                run_id=run.id,
                move_type="agent.run.model_inference.v1",
                payload={"schema_version": 1},
                actor_id=actor,
            )
            for state in (MoveState.RUNNING, MoveState.COMPLETED):
                runtime.transition_move_in_current_transaction(
                    scope=scope, move_id=move.id, state=state, actor_id=actor
                )
        self.parents = {
            "job_id": job.id,
            "run_id": run.id,
            "source_model_move_id": move.id,
            "worker_generation": str(uuid4()),
        }
        self.run_storage = RunStorage(self.provider, self.history)
        self.addCleanup(self.run_storage.close)
        self.monotonic_now = 100.0

    def event_rows(self):
        with self.run_storage.read("fixture_recovery_events") as phase:
            return phase.session.events.list_events()

    def start_owner(self):
        code = """
import http.server,json,sys,threading
from pathlib import Path
from branespace.bootstrap.storage.runtime import personal_storage_runtime
class Handler(http.server.BaseHTTPRequestHandler):
 def do_GET(self):
  body=json.dumps({'runtime_generation_id':sys.argv[2]}).encode()
  self.send_response(200);self.end_headers();self.wfile.write(body)
 def log_message(self,*args):pass
with personal_storage_runtime(Path(sys.argv[1])):
 server=http.server.HTTPServer(('127.0.0.1',0),Handler)
 threading.Thread(target=server.serve_forever,daemon=True).start()
 print(server.server_port,flush=True)
 sys.stdin.readline()
 server.shutdown();server.server_close()
"""
        self.owner = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-c",
                code,
                str(self.home),
                self.outer.payload["host_generation_id"],
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self.stop_owner)
        line = self.owner.stdout.readline()
        self.assertTrue(line, "temporary runtime owner did not start")
        self.owner_port = int(line)
        self.guard = self.home / "config" / RUNTIME_LOCK_FILENAME
        # The recorded dispatch has second precision. Never backdate this guard.
        birth = max(int(self.guard.stat().st_birthtime), _macos_process_birth(self.owner.pid)[2])
        while datetime.now(UTC).timestamp() < birth + 1:
            sleep(0.02)

    def stop_owner(self):
        if self.owner.poll() is None:
            self.owner.communicate("stop\n", timeout=5)

    def orphan(self):
        self.start_owner()
        self.prepare_execution()
        with (
            fault_server(
                self.http, lambda *_: (200, "application/json", b'{"jsonrpc":', [])
            ) as seen,
            patch.object(
                self.executor, "_finish_credential_custody", side_effect=lambda ctx: ctx._close()
            ),
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(len(seen), 1)
        (record,) = self.records()
        self.assertIsNone(record.settlement)
        self.invocation_id = record.reservation.payload["invocation_id"]
        self.original, self.seen = record, seen
        self.assertIsNone(self.closure())
        return record

    def closure(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.tool_invocations.inspect_credential_custody_closure(
                self.invocation_id, required=False
            )

    def recover(self, **changes):
        return reconciliation.reconcile_stopped_tool_credential_use(
            **(
                dict(
                    home=self.home,
                    storage_provider=self.provider,
                    invocation_id=self.invocation_id,
                    owner_pid=self.owner.pid,
                    core_port=self.owner_port,
                    node_will_remain_stopped=True,
                    wait_seconds=2,
                    owner_captured=self.stop_owner,
                )
                | changes
            )
        )

    def assert_remote_unchanged(self):
        self.assertEqual(self.records(), (self.original,))
        self.assertEqual(len(self.seen), 1)
