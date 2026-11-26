"""Synthetic Basic-agent composition on a restored, real selected SQLite home."""

import asyncio
import json
from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from time import perf_counter_ns

from branespace.app.server.features.agents.agent_runs.composition import (
    AppAgentRunCommand,
    AppAgentRunModelAuthorityEndpoint,
)
from branespace.app.server.features.agents.agent_sessions import AgentSessionWorker
from branespace.app.services.agents.composition_presets import create_agent_run_composition_preset
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.kernel.domain.agents.sessions.session_turns import new_worker_generation_id
from tests.integration.models.context.test_basic_runtime import COMPACTOR, write_fixture
from tests.support.agents.runs.session_service import CORE_PLUGIN_SOURCE_ROOT
from tests.support.plugins.lifecycle import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    MODEL_ID,
    MODEL_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    initialized_home,
    install_enable_activate_plugin,
)


def oauth_source(root):
    """Generate inert OAuth declaration source; never transplant fixture history."""
    import shutil
    from unittest import TestCase

    from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
        SelectionFixture,
    )
    from tests.integration.substrate.persistence.test_runtime_storage import (
        SQLiteRuntimeStorageTests,
    )

    class Source(SelectionFixture, TestCase):
        reopen = SQLiteRuntimeStorageTests.reopen

    fixture = Source()
    try:
        fixture.sqlite_setup()
        for name in ("core.connections", "integration.mcp"):
            shutil.copytree(
                fixture.root / name,
                root / name,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("__pycache__"),
            )
    finally:
        fixture.doCleanups()


def authorize_fixture_oauth(home, root, mounted, connection):
    """Real custom source, registration and OAuth ceremony on the selected store.

    Only the remote issuer, human choice and secret vault are synthetic. Token
    material is generated fixture data, persisted outside Core for exact restore.
    """
    from unittest import TestCase
    from unittest.mock import patch

    from branespace.app.services.governance.authorizations.ceremony import discovery, exchange
    from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
        REVIEW,
    )
    from tests.integration.extensions.authorization.registration_storage.test_callback_recovery import (
        CallbackRecoveryFixture,
    )

    class Fixture(CallbackRecoveryFixture, TestCase):
        def remount(self):
            # This seed owns an already-mounted runtime. Reopening a callback is
            # covered by its contract suite, and is not a premise of this recipe.
            pass

        def attempt(self, provider=None):
            return discovery.open_oauth_metadata_discovery(
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.mounted,
                core_port=8765,
                consumer_class="remote_mcp",
                storage_provider=self.provider,
                **self.query,
            )

    fixture = Fixture()
    fixture.home, fixture.root, fixture.roots = home, root, (root,)
    fixture.provider = mounted.loading_result._publication_metadata.storage_provider
    fixture.reopen = lambda: fixture.provider
    fixture.mounted, fixture.runtime = mounted, mounted.loading_result
    fixture.connection = connection
    fixture.data = json.loads((root / "integration.mcp/plugin.json").read_text())
    try:
        commands, query, registration = fixture.custom()
        with patch(REVIEW, return_value=True):
            commands.register_from_controlling_terminal(**registration)
        fixture.query = query | {"connection_id": connection.connection_id}
        fixture.source_id = query["source_id"]
        token = dict(
            access_token="synthetic-fixed-home-access", token_type="Bearer", expires_in=86400
        )
        with fixture.pending_callback(token=token) as (callback, uri, vault):
            with fixture.callback_context(callback, uri) as (attempt, validated):
                authorization = exchange.exchange_authorization_code(attempt, validated)
            if authorization.lifecycle.state != "ready":
                raise RuntimeError("Synthetic OAuth ceremony did not reach ready.")
        (home.parent / "synthetic-vault.json").write_text(
            json.dumps(
                [
                    dict(reference=f"{ref.namespace}:{ref.name}", value=value.reveal())
                    for ref, value in vault.values.items()
                ]
            )
        )
        return vault, dict(source_id=fixture.source_id, connection_id=connection.connection_id)
    finally:
        fixture.doCleanups()


def fixture_vault(work):
    from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
    from tests.integration.extensions.authorization.discovery.test_discovery_attempt import (
        PendingVault,
    )

    path = Path(work) / "synthetic-vault.json"
    if not path.exists():
        return None
    vault = PendingVault()
    vault.values = {
        SecretRef.parse(row["reference"]): SecretValue(row["value"])
        for row in json.loads(path.read_text())
    }
    return vault


class _ModelHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        size = int(self.headers.get("Content-Length", "0"))
        if self.path not in self.server.responses or not 0 < size <= 4 * 1024 * 1024:
            self.send_error(400)
            return
        self.rfile.read(size)
        self.server.received.append(perf_counter_ns())
        self.server.paths.append(self.path)
        choices = self.server.responses[self.path]
        if not choices:
            self.send_error(409)
            return
        body = json.dumps(choices[0] if self.server.repeat_response else choices.pop(0)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@contextmanager
def model_server(port=0, *, responses=None):
    with ThreadingHTTPServer(("127.0.0.1", port), _ModelHandler) as server:
        server.received = []
        server.paths = []
        server.repeat_response = responses is None
        server.responses = responses or {
            "/infer": [
                dict(
                    schema_version=1,
                    stop_reason="complete",
                    output=[dict(type="text", text="READY")],
                )
            ]
        }
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(timeout=2)
            if thread.is_alive():
                raise RuntimeError("The fixture model server did not stop.")


def initialize(work, port, *, home_initializer=initialized_home):
    work = Path(work)
    plugins = work / "plugins"
    write_fixture(plugins, work / "unused-model-log")
    control = work / "transport.json"
    control.write_text(json.dumps({"port": port}) + "\n")
    model = plugins / "leaf_model/history_leaf_model_runtime.py"
    source = model.read_text()
    start, end = (
        source.index("def handle(request, context):"),
        source.index("def register(registration):"),
    )
    handler = f"""def handle(request, context):
    import http.client
    import json
    if context.model_request_prepared:
        context.consume_prepared_model_request(request.payload)
    port = json.loads(Path({str(control)!r}).read_text())["port"]
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        body = json.dumps(dict(request.payload),
            default=lambda value: dict(value) if hasattr(value, "items") else list(value))
        connection.request("POST", "/infer", body, {{"Content-Type": "application/json"}})
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError("Fixture model rejected the request")
        return json.loads(response.read())
    finally:
        connection.close()

"""
    source = source[:start] + handler + source[end:]
    source = source.replace("data_egress_class='none'", "data_egress_class='local_network'")
    source = source.replace(
        "ModelContextFacts('fixture', 1000)", "ModelContextFacts('fixture', 65536)"
    )
    model.write_text(source)
    compactor = plugins / "context_fixture/context_fixture_runtime.py"
    compactor.write_text(
        compactor.read_text().replace("'fixture-policy', 1000,", "'fixture-policy', 65536,")
    )
    home = home_initializer(work)
    for plugin in (MODEL_PLUGIN_ID, COMPACTOR, AGENT_PLUGIN_ID):
        install_enable_activate_plugin(home, plugin, plugins, require_activated=True)
    preset = create_agent_run_composition_preset(
        home=home,
        display_name="Fixed preparation fixture",
        agent_provider_id=AGENT_PROVIDER_ID,
        agent_provider_plugin_id=AGENT_PLUGIN_ID,
        model_provider_id=MODEL_PROVIDER_ID,
        model_provider_plugin_id=MODEL_PLUGIN_ID,
        model_id=MODEL_ID,
        compaction_provider_id=COMPACTOR + ".default",
        compaction_provider_plugin_id=COMPACTOR,
        command_origin="local.cli",
        actor_id="local.node.operator",
    ).preset
    metadata = dict(
        home=str(home.relative_to(work)),
        roots=[str(plugins.relative_to(work))],
        preset_id=preset.preset_id,
        preset_revision=preset.revision,
        model_port=port,
    )
    with mounted(work, metadata) as (service, worker, runtime):
        authority = AppAgentRunModelAuthorityEndpoint(
            app_home=home,
            plugin_source_roots=(plugins,),
            runtime_snapshot=runtime,
            storage_provider=runtime._publication_metadata.storage_provider,
        )
        selection = dict(
            agent_provider_id=AGENT_PROVIDER_ID,
            expected_agent_provider_plugin_id=AGENT_PLUGIN_ID,
            model_provider_id=MODEL_PROVIDER_ID,
            expected_model_provider_plugin_id=MODEL_PLUGIN_ID,
            model_id=MODEL_ID,
            execution_profile="agent.run.single_move.conversation_history.model_only.v1",
            preset_id=preset.preset_id,
            expected_preset_revision=preset.revision,
        )
        review = authority.inspect(**selection)
        digest = next(
            item.authority_scope_digest
            for item in review.required_grants
            if item.kind == "context_compaction"
        )
        granted = authority.grant(**selection, expected_compaction_scope_digest=digest)
        if not granted.conjunction_active:
            raise RuntimeError("Synthetic model authority was not granted.")
        created = service.create_session(
            command_origin="local.cli",
            authority_scope=f"app_home:{home}",
            idempotency_key="fixed-conversation",
        )
        metadata["conversation_id"] = created.session.session_id
    (work / "case.json").write_text(json.dumps(metadata, indent=2) + "\n")
    return metadata


@contextmanager
def mounted(work, metadata=None):
    work = Path(work)
    metadata = metadata or json.loads((work / "case.json").read_text())
    home, roots = work / metadata["home"], tuple(work / value for value in metadata["roots"])
    with ExitStack() as stack:
        runtime = load_plugin_runtime_providers(home=home, plugin_source_roots=roots)
        stack.callback(runtime.close)
        storage = runtime._publication_metadata.storage_provider
        service = AgentSessionService(
            app_home=home, plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,), storage_provider=storage
        )
        stack.callback(service.close)
        command = AppAgentRunCommand(
            storage_provider=storage,
            app_home=home,
            plugin_source_roots=roots,
            runtime_loading_result=runtime,
        )
        worker = AgentSessionWorker(
            service=service,
            command=command,
            authority_scope=f"app_home:{home}",
            generation_id=new_worker_generation_id(),
        )
        yield service, worker, runtime


async def execute(service, worker, metadata, *, key):
    """Run ordinary acceptance, claim, worker and canonical completion."""
    submitted = await asyncio.to_thread(
        service.submit_turn,
        session_id=metadata["conversation_id"],
        preset_id=metadata["preset_id"],
        preset_revision=metadata["preset_revision"],
        model_id=None,
        text_blocks=("Reply READY.",),
        command_origin="local.http",
        authority_scope=f"app_home:{service.app_home}",
        idempotency_key=key,
    )
    claimed = await asyncio.to_thread(service.claim_next_turn, generation_id=worker._generation_id)
    if claimed is None or claimed.turn_id != submitted.turn.turn_id:
        raise RuntimeError("The restored fixture did not claim its sole offered turn.")
    await worker._execute_claim(claimed)
    turn = await asyncio.to_thread(
        service.get_turn, session_id=metadata["conversation_id"], turn_id=claimed.turn_id
    )
    if turn.state != "completed":
        raise RuntimeError("Fixed prompt did not complete: " + str(turn.reason_code))
    return turn
