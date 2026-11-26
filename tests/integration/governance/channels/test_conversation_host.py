"""Host dispatcher to real session/worker/reply; only channel transport is synthetic."""

import json
import re
import shutil
import unittest
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    prepare_function_tool_channel_grants,
)
from branespace.app.services.computer_executions.custody import live_challenge_owners
from branespace.app.services.governance.remote_channels import setup as channel_setup
from branespace.app.services.governance.remote_channels import worker
from branespace.app.services.governance.remote_channels.commands import _ChannelProviderCalls
from branespace.app.services.governance.remote_channels.control import (
    cancel_channel_turn,
    new_channel_session,
)
from branespace.app.services.governance.remote_channels.queries import _channel_records
from branespace.app.services.governance.remote_channels.setup import _ChannelGrantReview
from branespace.app.services.governance.remote_channels.worker import ChannelConversationHost
from branespace.kernel.domain.governance.channel_contracts import CHANNEL_CONTRACT_DIGESTS
from branespace.kernel.domain.governance.channel_transport import (
    CHANNEL_CONTRACT_STEWARD,
    CHANNEL_RECEIVE_CAPABILITY,
)
from branespace.kernel.domain.governance.remote_channels import RemoteChannelUnavailable
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
)
from tests.integration.governance.channels import test_run_start as startup
from tests.integration.governance.channels import test_submission as submission
from tests.integration.models.context.agent_fixture import (
    with_context_install,
    with_context_profile,
)
from tests.support.memory.operations import operation_plans as memory
from tests.support.substrate.home import sqlite_storage_provider


class ChannelConversationHostTests(unittest.TestCase):
    def fixture(self, *, selected=None):
        if selected is None:
            f = submission.RemoteSubmissionTests()
            self.addCleanup(f.doCleanups)
            profile = submission.fixture.FunctionToolProfilePreparationTests
            options = submission.fixture.options_fixture
            with (
                patch.object(
                    startup.model_fixture, "WORKER_SOURCE", startup.worker_fixture.WORKER_SOURCE
                ),
                patch.object(
                    options,
                    "_install",
                    with_context_install(
                        options._install,
                        expand_tool_result=False,
                    ),
                ),
                patch.object(profile, "harness", with_context_profile(profile.harness)),
            ):
                f.setUp()
            selectors = f.f.arguments(f.h)
            home, mounted, provider = f.h.home, f.h.mounted, sqlite_storage_provider(f.h.home)
        else:
            selected.arrange_channel()
            f = selected
            f.h = selected.source
            selectors = selected.arguments()
            home, mounted, provider = selected.home, selected.mounted, selected.provider
        for name in ("core.conversations", "core.artifacts"):
            shutil.copytree(submission.REPOSITORY_ROOT / "plugins" / name, f.h.root / name)
        calls = object.__new__(_ChannelProviderCalls)
        calls.home, calls.roots, calls.mounted = (
            home,
            selectors["plugin_source_roots"],
            mounted,
        )
        calls._storage_provider = provider
        calls.plugin_id = f.transport.route.configuration.plugin_id
        calls.runtime = SimpleNamespace(
            _publication_metadata=mounted.loading_result._publication_metadata,
            provider_contract_sidecars=(
                SimpleNamespace(
                    provider_id=f.transport.binding.provider_id,
                    provider_plugin_id=calls.plugin_id,
                    capability_name=CHANNEL_RECEIVE_CAPABILITY,
                    runtime_artifact_revision=f.transport.binding.runtime_revision,
                    steward_plugin_id=CHANNEL_CONTRACT_STEWARD,
                    contract_id=CHANNEL_RECEIVE_CAPABILITY + ".v1",
                    contract_digest=CHANNEL_CONTRACT_DIGESTS[CHANNEL_RECEIVE_CAPABILITY],
                ),
            ),
        )
        # Only this fixture's transport publication is synthetic. Preserve the
        # real observer for every mounted profile/model participant and verify
        # the synthetic participant is used with its exact scope and observation.
        observed_transport = object()

        def require_transport(**coordinates):
            self.assertIs(coordinates["runtime_snapshot"], calls.runtime)
            self.assertEqual(coordinates["home"], home)
            self.assertEqual(coordinates["plugin_source_roots"], calls.roots)
            self.assertIs(coordinates["runtime_observation"], observed_transport)

        calls.participant = SimpleNamespace(_require_current=require_transport)
        observe_real = channel_setup.observe_runtime_publications

        @contextmanager
        def observe_transport(publications, **coordinates):
            if (
                type(publications) is tuple
                and len(publications) == 1
                and publications[0] is calls.participant
            ):
                yield observed_transport
            else:
                with observe_real(publications, **coordinates) as observed:
                    yield observed

        self.enterContext(
            patch.object(channel_setup, "observe_runtime_publications", observe_transport)
        )
        self.enterContext(
            patch.object(
                calls,
                "require_current",
                return_value=SimpleNamespace(provider_id=f.transport.binding.provider_id),
            )
        )
        f.transport.calls = calls
        review = _ChannelGrantReview(calls, f.transport.binding.route_id)
        with prepare_function_tool_channel_grants(
            **selectors,
            review=review,
            predicate_count=1,
            computer_allowance=1,
            delegation_lifetime_seconds=600,
        ) as roles:
            authority = FunctionToolProfileAuthority.from_prepared_roles(roles)
            try:
                snapshot = authority.inspect()
                from branespace.app.cli.commands.common.channels import _display_value

                json.dumps(_display_value(snapshot))
                authority.authorize_all(
                    grant_requirements_snapshot_id=snapshot.grant_requirements_snapshot_id,
                    expected_preset_revision=snapshot.preset_revision,
                    idempotency_key=str(uuid4()),
                    command_origin="local.cli",
                )
                # A local review can inspect/grant the route policy, never prepare an operation.
                with self.assertRaises(RuntimeError):
                    roles.computer._fresh_operation_from(
                        prepared_resource=None, delegation_id=None, operation_id=None, lock=None
                    )
            finally:
                authority.close()
        _, request, _ = startup.values.payloads()
        for predicate in request["computer_predicates"]:
            predicate["approval_requirement"] = "per_operation"
        host = ChannelConversationHost(
            f.transport,
            computer_predicates=request["computer_predicates"],
            computer_allowance=1,
            lifetime_seconds=600,
        )
        self.addCleanup(host.close)
        texts = []

        def send(*, source_event_id, purpose, text, chunk=0):
            with (
                _channel_records(provider, readonly=False) as (
                    authority,
                    tx,
                ),
                tx.transaction() as scope,
            ):
                intent = authority.begin_delivery(
                    f.transport.binding.route_id,
                    expected_revision=f.transport.binding.revision,
                    source_event_id=source_event_id,
                    purpose=purpose,
                    chunk=chunk,
                    content=text,
                    scope=scope,
                )
            if not intent.fresh:
                return intent.delivery
            texts.append((purpose, text))
            with (
                _channel_records(provider, readonly=False) as (
                    authority,
                    tx,
                ),
                tx.transaction() as scope,
            ):
                return authority.finish_delivery(
                    intent.delivery.delivery_id, state="accepted", scope=scope
                )

        self.enterContext(patch.object(f.transport, "send", side_effect=send))
        return f, host, texts

    def test_phone_message_uses_locally_reviewed_grants_and_returns_canonical_reply_once(self):
        f, host, texts = self.fixture()
        f.h.set_response(startup.worker_fixture.FINAL)
        prepare = worker.prepare_function_tool_remote_initial_run
        execute = worker.execute_function_tool_remote_turn
        gates = []

        def prepare_in_window(prepared):
            owner = prepare(prepared)
            gate = live_challenge_owners._transition_gate(live_challenge_owners._key(**owner._key))
            gates.append(gate)
            try:
                self.assertTrue(gate.is_owned_by_current_thread())
            except BaseException:
                owner.close()
                raise
            return owner

        def execute_outside_window(*args, **kwargs):
            self.assertEqual(len(gates), 1)
            self.assertFalse(gates[0].is_owned_by_current_thread())
            return execute(*args, **kwargs)

        with (
            patch.object(worker, "prepare_function_tool_remote_initial_run", prepare_in_window),
            patch.object(worker, "execute_function_tool_remote_turn", execute_outside_window),
        ):
            host.handle(f.message)
            host._worker.join(timeout=40)
        self.assertFalse(host._worker.is_alive())
        self.assertIsNotNone(host.last_terminal, texts)
        self.assertEqual(host.last_terminal.state.value, "completed", texts)
        self.assertEqual(
            texts, [("answer", "[Branespace] " + startup.worker_fixture.FINAL["assistant_text"])]
        )
        host.handle(f.message)
        host._worker.join(timeout=10)
        self.assertEqual(len(texts), 1)
        self.assertEqual(len(f.h.requests()), 1)

    def test_new_is_atomic_and_fences_old_session_admission(self):
        f, _, _ = self.fixture()
        message = replace(f.message, external_id=str(uuid4()), text="/new")
        result = new_channel_session(f.transport, message)
        self.assertNotEqual(result.session.session_id, f.transport.binding.session_id)
        self.assertIn(
            result.session.session_id,
            {item.session_id for item in f.sessions.list_sessions()},
        )
        self.assertEqual(
            f.sessions.get_session(session_id=result.session.session_id).summary.session_id,
            result.session.session_id,
        )
        with _channel_records(sqlite_storage_provider(f.h.home), readonly=False) as (authority, _):
            route = authority.route(f.transport.binding.route_id)
            self.assertEqual(route.configuration.session_id, result.session.session_id)
            self.assertEqual(route.revision, f.transport.binding.revision + 1)
            self.assertIsNotNone(
                authority.admission(route.configuration.route_id, message.external_id)
            )
        with self.assertRaises((RemoteChannelUnavailable, submission.AgentSessionUnavailable)):
            f.submit()

    def memory_fixture(self, *, model_children=False):
        from tests.integration.agents.function_tool_preparation.coordinators import (
            test_memory as memory_fixture,
        )

        profile = submission.fixture.FunctionToolProfilePreparationTests
        create = profile.harness
        logs = []

        def with_memory(test, **kwargs):
            harness = create(test, **kwargs)
            logs.append(memory_fixture.install_memory(harness, model_children=model_children))
            test.replace_profile(
                harness,
                memory_mode=memory_fixture.SequentialAgentRunMemoryMode.BOUND,
                memory_plugin_id=memory_fixture.memory.PROVIDER_ONE_PLUGIN_ID,
                memory_recall_provider_id=memory_fixture.memory._provider_id(1, "recall"),
                memory_observe_provider_id=memory_fixture.memory._provider_id(1, "observe"),
                memory_scope_id="fixture.memory.scope.v1",
            )
            return harness

        with (
            patch.object(profile, "harness", with_memory),
            patch.object(
                startup.worker_fixture,
                "WORKER_SOURCE",
                memory_fixture.WORKER.replace(
                    "layout=handles + base",
                    "layout=(*context.conversation_history_handles, *handles, *base)",
                ),
            ),
        ):
            f, host, texts = self.fixture()
        return f, host, texts, logs[0]

    @staticmethod
    def memory_grants(f):
        return tuple(
            e
            for e in f.h.events.list_events()
            if e.event_type == SCOPED_PERMISSION_GRANTED_EVENT_TYPE
            and e.payload["capability_name"] in ("memory.recall", "memory.observe")
        )

    def test_remote_worker_retains_bound_memory_recall_and_observation(self):
        f, host, texts, log = self.memory_fixture()
        grants = self.memory_grants(f)
        self.assertEqual(len(grants), 2)
        f.h.set_response(startup.worker_fixture.FINAL)
        host.handle(f.message)
        host._worker.join(timeout=40)
        self.assertFalse(host._worker.is_alive())
        self.assertIsNotNone(host.last_terminal, texts)
        self.assertEqual(host.last_terminal.state.value, "completed", texts)
        self.assertIn("Synthetic remembered preference.", json.dumps(f.h.requests()[0]))
        self.assertEqual(
            log.read_text().splitlines(),
            [
                "recall provider call sentinel",
                "observe provider call sentinel",
            ],
        )
        self.assertEqual(self.memory_grants(f), grants)
        self.assertEqual(texts[-1][0], "answer")

    def test_remote_memory_runs_query_retention_and_document_children(self):
        f, host, texts, _ = self.memory_fixture(model_children=True)
        grants = self.memory_grants(f)
        f.h.set_response(startup.worker_fixture.FINAL)
        host.handle(f.message)
        host._worker.join(timeout=40)
        self.assertFalse(host._worker.is_alive())
        self.assertIsNotNone(host.last_terminal, texts)
        self.assertEqual(host.last_terminal.state.value, "completed", texts)
        self.assertEqual(
            (f.h.home / "embedding-calls").read_text().splitlines(), ["called", "called"]
        )
        self.assertEqual(
            (f.h.home / "retention-calls").read_text().splitlines(), ["model.infer called"]
        )
        children = tuple(
            event
            for event in f.h.events.list_events()
            if event.event_type
            in ("kernel.model.embedding.started", "kernel.model.invocation.started")
            and event.payload["caller_plugin_id"] == memory.PROVIDER_ONE_PLUGIN_ID
        )
        self.assertEqual(len(children), 3)
        self.assertEqual(
            {event.payload["command_origin"] for event in children}, {"remote.channel"}
        )
        self.assertTrue(all(event.payload["payload_persisted"] is False for event in children))
        outcomes = tuple(
            event.payload["outcome_state"]
            for event in f.h.events.list_events()
            if event.event_type == "kernel.memory.operation.outcome_recorded"
        )
        self.assertEqual(outcomes, ("success", "success"))
        self.assertEqual(self.memory_grants(f), grants)
        self.assertEqual(texts[-1][0], "answer")

    def test_remote_memory_cannot_regrant_revoked_model_children(self):
        from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
            SQLiteScopedPermissionGrantStore,
        )
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )

        for capability in ("model.embed", "model.infer"):
            with self.subTest(capability=capability):
                f, host, _, log = self.memory_fixture(model_children=True)
                grants = tuple(
                    event
                    for event in f.h.events.list_events()
                    if event.event_type == SCOPED_PERMISSION_GRANTED_EVENT_TYPE
                )
                child = next(
                    event.payload
                    for event in grants
                    if event.payload["caller_plugin_id"] == memory.PROVIDER_ONE_PLUGIN_ID
                    and event.payload["capability_name"] == capability
                )
                ScopedPermissionGrantService(
                    grants=SQLiteScopedPermissionGrantStore(f.h.connection),
                    events=f.h.events,
                    transactions=f.h.transactions,
                ).revoke(
                    **{
                        key: child[key]
                        for key in (
                            "caller_plugin_id",
                            "capability_name",
                            "risk_class",
                            "authority_scope_schema_id",
                            "authority_scope_digest",
                        )
                    },
                    actor_id="local.node.operator",
                )
                host.handle(f.message)
                host._worker.join(timeout=40)
                self.assertFalse(host._worker.is_alive())
                self.assertEqual(f.h.requests(), [])
                self.assertFalse(log.exists())
                self.assertFalse((f.h.home / "embedding-calls").exists())
                self.assertFalse((f.h.home / "retention-calls").exists())
                self.assertEqual(
                    tuple(
                        event
                        for event in f.h.events.list_events()
                        if event.event_type == SCOPED_PERMISSION_GRANTED_EVENT_TYPE
                    ),
                    grants,
                )

    def test_remote_memory_rechecks_embedding_grant_at_child_dispatch(self):
        from branespace.app.services.memory.operation_invocations import recall_context
        from branespace.app.services.models.embedding.authority_commands import (
            revoke_model_embedding_authority,
        )

        f, host, texts, _ = self.memory_fixture(model_children=True)
        invoke = recall_context._invoke_presealed_model_embedding
        intercepted = []

        def revoke_before_dispatch(**kwargs):
            child = kwargs["child"]
            revoke_model_embedding_authority(
                storage_provider=select_core_storage(f.h.home).conversation_storage(),
                home=f.h.home,
                plugin_source_roots=(f.h.root,),
                caller_plugin_id=child.binding.caller_plugin_id,
                provider_id=child.binding.provider_id,
                model_id=child.binding.model_id,
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
            intercepted.append(kwargs["command_origin"])
            return invoke(**kwargs)

        with patch.object(
            recall_context, "_invoke_presealed_model_embedding", side_effect=revoke_before_dispatch
        ):
            host.handle(f.message)
            host._worker.join(timeout=40)
        self.assertFalse(host._worker.is_alive())
        self.assertEqual(intercepted, ["remote.channel"])
        self.assertIsNotNone(host.last_terminal, texts)
        # Revocation also invalidates the outer Memory pair; its durable closeout
        # can conservatively remain unknown, but the child must never dispatch.
        self.assertIn(host.last_terminal.state.value, ("failed", "outcome_unknown"))
        self.assertFalse((f.h.home / "embedding-calls").exists())
        self.assertEqual(f.h.requests(), [])

    def test_phone_turn_cannot_regrant_revoked_memory_authority(self):
        from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
            SQLiteScopedPermissionGrantStore,
        )
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )

        f, host, _, log = self.memory_fixture()
        grants = self.memory_grants(f)
        recall = next(e.payload for e in grants if e.payload["capability_name"] == "memory.recall")
        ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(f.h.connection),
            events=f.h.events,
            transactions=f.h.transactions,
        ).revoke(
            **{
                key: recall[key]
                for key in (
                    "caller_plugin_id",
                    "capability_name",
                    "risk_class",
                    "authority_scope_schema_id",
                    "authority_scope_digest",
                )
            },
            actor_id="local.node.operator",
        )
        host.handle(f.message)
        host._worker.join(timeout=40)
        self.assertFalse(host._worker.is_alive())
        self.assertEqual(f.h.requests(), [])
        self.assertFalse(log.exists())
        self.assertEqual(self.memory_grants(f), grants)

    def test_phone_approval_reaches_original_tool_owner_and_worker_continues(self):
        f, host, texts = self.fixture()
        f.h.set_response(
            {
                "schema_version": 1,
                "response_kind": "tool_proposal",
                "proposal": {
                    "tool_alias": "tool_0001",
                    "arguments_json": '{"document_id":"fixture"}',
                },
            }
        )
        delivered = host.controls.approvals.delivered

        def approve(action):
            delivered(action)
            self.assertEqual(len(f.h.requests()), 1)
            code = re.search(r"/approve ([A-Z2-9]{8})", texts[-1][1]).group(1)
            f.h.set_response(startup.worker_fixture.FINAL)
            host.handle(
                replace(
                    f.message,
                    external_id=str(uuid4()),
                    created_at=datetime.now(UTC).isoformat(),
                    text=f"/approve {code}",
                )
            )

        with patch.object(host.controls.approvals, "delivered", side_effect=approve):
            host.handle(f.message)
            host._worker.join(timeout=40)
        self.assertFalse(host._worker.is_alive())
        self.assertIsNotNone(host.last_terminal, texts)
        self.assertEqual(host.last_terminal.state.value, "completed", texts)
        self.assertEqual([purpose for purpose, _ in texts], ["approval", "answer"])
        self.assertEqual(len(f.h.requests()), 2)
        self.assertIn(startup.model_fixture.PRIVATE_TOOL_RESULT, json.dumps(f.h.requests()[-1]))

    def test_remote_native_tools_keep_existing_grants_and_local_artifact_publication(self):
        from tests.integration.agents.function_tool_preparation.coordinators import (
            test_native as native_fixture,
        )

        profile = submission.fixture.FunctionToolProfilePreparationTests
        create, install = profile.harness, profile.install_native
        source = startup.worker_fixture.WORKER_SOURCE.replace(
            "    transcript = None",
            """    native = context.search_bound_web(query="synthetic native query")
    image = context.generate_bound_image(prompt="synthetic image", display_name="native.png")
    if image["artifact"]["display_name"] != "native.png":
        raise RuntimeError("native image unavailable")
    base += context.seal_transient_blocks(({"type": "text", "text": native["answer"]},))
    transcript = None""",
        )
        with (
            patch.object(
                profile, "harness", lambda test, **kw: create(test, **(kw | {"native": True}))
            ),
            patch.object(
                profile,
                "install_native",
                lambda test, h: install(test, h, handler_source=native_fixture.HANDLER),
            ),
            patch.object(startup.worker_fixture, "WORKER_SOURCE", source),
        ):
            f, host, texts = self.fixture()
        f.h.set_response(startup.worker_fixture.FINAL)
        host.handle(f.message)
        host._worker.join(timeout=40)
        self.assertFalse(host._worker.is_alive())
        self.assertIsNotNone(host.last_terminal, texts)
        self.assertEqual(host.last_terminal.state.value, "completed", texts)
        self.assertIn("Synthetic native answer", json.dumps(f.h.requests()[0]))
        view = host.sessions.get_turn(
            session_id=host.last_terminal.conversation_id, turn_id=host.last_terminal.turn_id
        )
        self.assertEqual([a.display_name for a in view.output_artifacts], ["native.png"])
        self.assertIn("Files are available", texts[-1][1])

    def test_exact_cancel_commits_control_with_original_turn_transition(self):
        f, host, texts = self.fixture()
        _, claimed = f.submit()
        host.handle(replace(f.message, external_id=str(uuid4()), text="/status"))
        self.assertIn("unfinished task", texts[-1][1])
        message = replace(f.message, external_id=str(uuid4()), text="/cancel")
        result = cancel_channel_turn(f.transport, message, turn_id=claimed.turn_id)
        self.assertEqual(result.turn.state, "cancellation_requested")
        with _channel_records(sqlite_storage_provider(f.h.home), readonly=False) as (authority, _):
            self.assertIsNotNone(
                authority.admission(f.transport.binding.route_id, message.external_id)
            )
        with self.assertRaises(RemoteChannelUnavailable):
            cancel_channel_turn(
                f.transport, replace(message, participant_id="wrong"), turn_id=claimed.turn_id
            )
