"""Saved function-tool intent through real HTTP/CLI and selected native storage."""

import asyncio
import io
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import fields, replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.cli import main as cli
from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools import (
    AppFunctionToolPresetEndpoint,
)
from branespace.app.services.agents.sequential_presets import function_tools as profile_service
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetDeleted,
    SequentialAgentRunCompositionPresetRevisionConflict,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.agents.function_tool_preparation.storage import fixture, test_profile
from tests.integration.agents.function_tools.profiles.test_http_presets import OPTIONS, PATH
from tests.integration.agents.function_tools.profiles.test_saved_presets import (
    LATER,
    LEGACY,
    ORIGIN,
    PRESET,
    TIME,
    _document_v5,
    document,
)
from tests.integration.agents.function_tools.remote_storage.fixture import RemoteExecutionFixture
from tests.support.http.fakes import StaticStatusService
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.oracle_profiles import (
    cancel_profile_turn,
    prepare_sequential,
    queue_profile_turn,
)


class SelectedProfileConfigurationContract(fixture.ProfileFixture):
    def client(self, *, provider=None, expected_history=None):
        endpoint = AppFunctionToolPresetEndpoint(
            app_home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            storage_provider=self.reopen() if provider is None else provider,
            expected_history=expected_history,
        )
        self.addCleanup(endpoint.close)
        services = HttpServices(
            status_service=StaticStatusService(None),
            local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                expected_token="disposable-profile-proof", authority_scope=f"app_home:{self.home}"
            ),
            function_tool_preset_endpoint=endpoint,
        )
        return self.enterContext(
            TestClient(
                create_asgi_app(services=services),
                headers={"Authorization": "Bearer disposable-profile-proof"},
            )
        )

    def request_body(self, client, current=None):
        values = {
            field.name: getattr(self.document, field.name)
            for field in fields(self.document)
            if field.name not in {"computer_selection_id", "function_tool_bindings"}
        }
        values["memory_mode"] = self.document.memory_mode.value
        (resource,) = self.mounted.computer_resources.inspection_records(
            durable_quarantined_physical_resource_lock_ids=()
        )
        values["computer_resource_reference"] = resource.descriptor.resource_reference
        query = {key: values[key] for key in ("model_provider_id", "model_id", "execution_profile")}
        if current is not None:
            query.update(preset_id=current["preset_id"], preset_revision=current["revision"])
            values["expected_revision"] = current["revision"]
        response = client.get(OPTIONS, params=query)
        self.assertEqual(response.status_code, 200, response.text)
        options = response.json()
        values.update(
            tool_options_snapshot_id=options["tool_options_snapshot_id"],
            tool_binding_ids=[options["options"][0]["binding_id"]],
        )
        return values

    def test_http_create_replace_reopen_and_tombstone_keep_canonical_intent(self):
        client = self.client()
        before = self.events()
        choices = client.get(
            "/api/v1/agent-run-sequential-function-tool-composition-options",
            params={"execution_profile": self.document.execution_profile},
        )
        self.assertEqual(choices.status_code, 200, choices.text)
        self.assertIn(
            self.document.model_id, [item["model_id"] for item in choices.json()["model_options"]]
        )
        self.assertTrue(choices.json()["computer_options"])
        response = client.post(PATH, json=self.request_body(client))
        self.assertEqual(response.status_code, 200, response.text)
        created = response.json()["preset"]
        route = PATH + "/" + created["preset_id"]
        self.assertEqual(client.get(route).json(), created)
        self.assertEqual(len(self.events()), len(before) + 1)
        request = self.request_body(client, created) | {
            "display_name": "Revised selected Profile",
            "tool_binding_ids": [],
        }
        response = client.put(route, json=request)
        self.assertEqual(response.status_code, 200, response.text)
        revised = response.json()["preset"]
        self.assertNotEqual(revised["revision"], created["revision"])
        self.assertEqual(revised["function_tool_bindings"], [])
        self.assertEqual(client.put(route, json=request).status_code, 409)
        self.assertEqual(self.client().get(route).json(), revised)
        response = client.request("DELETE", route, json={"expected_revision": revised["revision"]})
        self.assertEqual(response.status_code, 200, response.text)
        deleted = response.json()["preset"]
        self.assertEqual(deleted["status"], "deleted")
        self.assertEqual(client.get(route).json(), deleted)
        self.assertNotIn(deleted, client.get(PATH).json()["presets"])
        self.assertEqual(len(self.events()), len(before) + 3)
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())

    def test_concurrent_revision_commands_commit_only_one_replacement(self):
        first, second = self.client(), self.client()
        route = PATH + "/" + self.preset.preset_id
        current = first.get(route).json()
        requests = (
            self.request_body(first, current) | {"display_name": "First proposal"},
            self.request_body(second, current) | {"display_name": "Second proposal"},
        )
        before = self.events()
        with ThreadPoolExecutor(max_workers=2) as workers:
            calls = [
                workers.submit(client.put, route, json=request)
                for client, request in zip((first, second), requests, strict=True)
            ]
            responses = [call.result(timeout=20) for call in calls]
        self.assertEqual(sorted(response.status_code for response in responses), [200, 409])
        winner = next(
            response.json()["preset"] for response in responses if response.status_code == 200
        )
        self.assertEqual(self.client().get(route).json(), winner)
        self.assertEqual(len(self.events()), len(before) + 1)
        self.assertEqual(self.source.requests(), [])

    def test_unknown_write_acknowledgement_keeps_committed_intent_without_retry(self):
        selected = self.reopen()

        class LostAcknowledgement:
            @contextmanager
            def session(inner, *, readonly=False):
                with selected.session(readonly=readonly) as storage:
                    yield storage
                if not readonly:
                    raise RuntimeError("private acknowledgement failure")

        client = self.client(provider=LostAcknowledgement())
        before = self.events()
        response = client.post(PATH, json=self.request_body(client))
        self.assertEqual(response.status_code, 503, response.text)
        self.assertIn("unknown", response.text.lower())
        self.assertNotIn("private acknowledgement", response.text)
        self.assertEqual(len(self.events()), len(before) + 1)
        listed = self.client().get(PATH).json()["presets"]
        self.assertEqual(len(listed), 2)
        self.assertEqual(self.source.requests(), [])

    def test_projection_failure_rolls_back_the_canonical_event(self):
        selected = self.reopen()

        class FailingProjection:
            @contextmanager
            def session(inner, *, readonly=False):
                with selected.session(readonly=readonly) as storage:
                    if readonly:
                        yield storage
                    else:
                        with patch.object(
                            storage.agent_profile_presets,
                            "create",
                            side_effect=RuntimeError("private projection failure"),
                        ):
                            yield storage

        client = self.client(provider=FailingProjection())
        before = self.events()
        response = client.post(PATH, json=self.request_body(client))
        self.assertEqual(response.status_code, 422, response.text)
        self.assertNotIn("private projection", response.text)
        self.assertEqual(self.events(), before)
        self.assertEqual(len(self.client().get(PATH).json()["presets"]), 1)

    def test_response_conversion_failure_after_commit_requires_refetch(self):
        client = self.client()
        request = self.request_body(client)
        before = self.events()
        with patch.object(
            profile_service, "preset_result", side_effect=RuntimeError("private result failure")
        ):
            response = client.post(PATH, json=request)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertIn("outcome is unknown", response.text)
        self.assertNotIn("private result", response.text)
        self.assertEqual(len(self.events()), len(before) + 1)
        self.assertEqual(len(client.get(PATH).json()["presets"]), 2)
        self.assertEqual(self.source.requests(), [])

    def test_foreign_history_rejects_reads_and_save_before_writes(self):
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.current()
        foreign = replace(history, identity=replace(history.identity, store_id=str(uuid4())))
        client = self.client(expected_history=foreign)
        before = self.events()
        self.assertEqual(client.get(PATH).status_code, 503)
        request = self.request_body(self.client())
        self.assertEqual(client.post(PATH, json=request).status_code, 503)
        self.assertEqual(self.events(), before)
        self.assertEqual(
            client.post(PATH, content="{", headers={"Authorization": "invalid"}).status_code, 401
        )

    def test_mounted_catalog_cannot_save_into_another_working_store(self):
        other = type(self)()
        self.addCleanup(other.doCleanups)
        other.setUp()
        body = self.request_body(self.client())
        before, foreign_before = self.events(), other.events()
        client = self.client(provider=other.reopen())
        query = {key: body[key] for key in ("model_provider_id", "model_id", "execution_profile")}
        self.assertEqual(client.get(OPTIONS, params=query).status_code, 503)
        self.assertEqual(client.post(PATH, json=body).status_code, 503)
        self.assertEqual(self.events(), before)
        self.assertEqual(other.events(), foreign_before)

    def test_cli_reads_and_tombstones_after_mounted_runtime_stops(self):
        asyncio.run(self.mounted.stop())
        provider = self.reopen()

        def run(*arguments):
            output, errors = io.StringIO(), io.StringIO()
            with (
                patch.object(
                    cli,
                    "select_core_storage",
                    return_value=SimpleNamespace(conversation_storage=lambda: provider),
                ),
                patch("sys.stdout", output),
                patch("sys.stderr", errors),
            ):
                code = cli.main(
                    ["agent-runs", "function-tool-presets", *arguments, "--home", str(self.home)]
                )
            self.assertEqual((code, errors.getvalue()), (0, ""))
            self.assertNotIn("arguments_schema_canonical_json", output.getvalue())
            return json.loads(output.getvalue())

        before = self.events()
        self.assertEqual(
            run("list", "--limit", "1")["presets"][0]["preset_id"], self.preset.preset_id
        )
        self.assertEqual(run("show", self.preset.preset_id)["revision"], self.preset.revision)
        self.assertEqual(self.events(), before)
        deleted = run("delete", self.preset.preset_id, "--expected-revision", self.preset.revision)
        self.assertEqual(deleted["preset"]["status"], "deleted")
        self.assertEqual(run("list")["presets"], [])
        self.assertEqual(len(self.events()), len(before) + 1)
        self.assertEqual(self.events()[-1].payload["command_origin"], "local.cli")

    def test_saved_remote_leaf_dependencies_page_without_mounted_catalog(self):
        RemoteExecutionFixture.arrange_profile(self)
        document = self.preset.document
        with self.reopen().session() as storage:
            clone = (
                fixture.preset_service(storage)
                .create(
                    preset_id="preset_" + uuid4().hex,
                    document=replace(document, display_name="Other saved user intent"),
                    timestamp=fixture.TIME,
                    **fixture.ORIGIN,
                )
                .record
            )
        asyncio.run(self.mounted.stop())
        before = self.events()
        client = self.client()
        route = PATH + "/" + self.preset.preset_id + "/tool-leaf-dependents"
        parameters = {
            "expected_revision": self.preset.revision,
            "tool_binding_id": document.function_tool_bindings.bindings[0].payload["binding_id"],
            "limit": 1,
        }
        found = set()
        for _ in range(3):
            response = client.get(route, params=parameters)
            self.assertEqual(response.status_code, 200, response.text)
            page = response.json()
            found.update(item["preset_id"] for item in page["profiles"])
            cursor = page["next_after_preset_id"]
            if cursor is None:
                break
            self.assertNotEqual(parameters.get("after_preset_id"), cursor)
            parameters["after_preset_id"] = cursor
        else:
            self.fail("Bounded dependent pagination did not terminate.")
        self.assertEqual(found, {self.preset.preset_id, clone.preset_id})
        self.assertEqual(self.events(), before)
        self.assertEqual(self.source.requests(), [])


class SQLiteProfileConfigurationTests(SelectedProfileConfigurationContract, unittest.TestCase):
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLProfileConfigurationTests(SelectedProfileConfigurationContract, unittest.TestCase):
    setUp = test_profile.PostgreSQLProfileTests.setUp
    reopen = test_profile.PostgreSQLProfileTests.reopen


@unittest.skipUnless(ORACLE_AVAILABLE or ORACLE_REQUIRED, "Native Oracle fixture not configured.")
class OracleSequentialProfileTests(unittest.TestCase):
    """Real profile owners and acceptance facts; no model or worker authority is simulated."""

    setUp = prepare_sequential

    @staticmethod
    def sequential_service(session, *, full=False, revision_factory=None):
        from tests.integration.substrate.persistence.test_profile_configuration_storage import (
            ProfileConfigurationContract,
        )

        return ProfileConfigurationContract.sequential_service(
            session, full=full, revision_factory=revision_factory
        )

    def sequential(self, *, full=True, preset_id=PRESET):
        with self.storage.session() as session:
            return (
                self.sequential_service(session, full=full)
                .create(
                    preset_id=preset_id,
                    document=document()
                    if full
                    else _document_v5(display_name="Legacy", selection_digit="a"),
                    timestamp=TIME,
                    **ORIGIN,
                )
                .record
            )

    def use(self, session, saved):
        return session.sequential_revision_use.has_nonterminal_for_preset_revision(
            preset_id=saved.preset_id, preset_revision=saved.revision
        )

    def delete(self, session, saved):
        return (
            self.sequential_service(session, full=True)
            .delete(
                preset_id=saved.preset_id,
                expected_revision=saved.revision,
                timestamp=LATER,
                **ORIGIN,
            )
            .record
        )

    @staticmethod
    def sql(session, statement, values=None):
        from branespace.data_layer.oracle.database.statements import execute

        return execute(session.connection, statement, values)

    def test_shared_default_rename_bindings_and_tombstone_survive_reopen(self):
        from tests.integration.substrate.persistence.test_profile_configuration_storage import (
            ProfileConfigurationContract,
        )

        # The shared scenario deliberately begins with the legacy view.
        original = self.sequential
        self.sequential = lambda *, full=False, preset_id="preset_" + "a" * 32: original(
            full=full, preset_id=preset_id
        )
        ProfileConfigurationContract.test_sequential_shared_default_keeps_full_function_tool_configuration(
            self
        )
        with self.storage.session() as session:
            self.assertEqual(session.agent_profile_presets.get(PRESET).status.value, "deleted")

    def test_replace_family_cas_noop_and_deleted_revision(self):
        saved = self.sequential(full=False)
        with self.storage.session() as session:
            service = self.sequential_service(session, full=True)
            self.assertFalse(
                service.create(
                    preset_id=PRESET, document=saved.document, timestamp=TIME, **ORIGIN
                ).changed
            )
            current = service.replace_family(
                preset_id=PRESET,
                expected_revision=saved.revision,
                document=document(),
                timestamp=LATER,
                **ORIGIN,
            ).record
            self.assertEqual(current.document, document())
            with self.assertRaises(SequentialAgentRunCompositionPresetRevisionConflict):
                service.replace_family(
                    preset_id=PRESET,
                    expected_revision=saved.revision,
                    document=saved.document,
                    timestamp=LATER,
                    **ORIGIN,
                )
            self.assertEqual(session.agent_profile_presets.get(PRESET), current)
            deleted = self.delete(session, current)
            self.assertEqual(deleted.document, document())
            with self.assertRaises(SequentialAgentRunCompositionPresetDeleted):
                service.replace(
                    preset_id=PRESET,
                    expected_revision=deleted.revision,
                    document=document(),
                    timestamp=LATER,
                    **ORIGIN,
                )

    def test_child_write_failure_restores_parent_and_bindings_inside_caught_transaction(self):
        saved = self.sequential()
        for operation in ("replace", "mark_deleted"):
            with (
                self.subTest(operation=operation),
                self.storage.session() as session,
                session.transaction(),
            ):
                store = session.agent_profile_presets
                args = dict(preset_id=PRESET, revision="rev_" + "d" * 32, timestamp=LATER)
                if operation == "replace":
                    args["document"] = replace(saved.document, display_name="Changed")
                with (
                    patch.object(
                        store, "_insert_bindings", side_effect=RuntimeError("injected child write")
                    ),
                    self.assertRaises(RuntimeError),
                ):
                    getattr(store, operation)(**args)
                self.assertEqual(store.get(PRESET), saved)
        with self.storage.session() as session:
            self.assertEqual(session.agent_profile_presets.get(PRESET), saved)

    def test_live_exact_revision_blocks_delete_and_projection_substitution_fails(self):
        saved = self.sequential()
        turn = queue_profile_turn(self, saved)
        with self.storage.session() as session:
            self.assertTrue(self.use(session, saved))
            self.assertFalse(self.use(session, replace(saved, revision="rev_" + "f" * 32)))
            with self.assertRaises(SequentialAgentRunCompositionPresetRevisionConflict):
                self.delete(session, saved)
        with self.storage.session() as session, session.transaction():
            self.sql(
                session,
                "UPDATE conversation_agent_turns SET preset_revision=:revision WHERE turn_id=:turn_id",
                {"revision": "rev_" + "e" * 32, "turn_id": turn.turn_id},
            )
        with self.storage.session() as session, self.assertRaises(ValueError):
            self.use(session, saved)

    def test_terminal_facts_release_exact_revision_after_projection_removal(self):
        saved = self.sequential()
        turn = queue_profile_turn(self, saved)
        with self.storage.session() as session, session.transaction():
            cancel_profile_turn(session, turn)
            self.sql(
                session,
                "DELETE FROM conversation_agent_turns WHERE turn_id=:turn_id",
                {"turn_id": turn.turn_id},
            )
        with self.storage.session() as session:
            self.assertFalse(self.use(session, saved))
            deleted = self.delete(session, saved)
            self.assertEqual(session.agent_profile_presets.get(PRESET), deleted)

    def test_terminal_shape_never_releases_missing_turn_without_complete_authorized_facts(self):
        for index, fault in enumerate(
            ("wrong_source", "wrong_actor", "wrong_revision", "incomplete", "no_dispatch"), 3
        ):
            with self.subTest(fault=fault):
                saved = self.sequential(preset_id="preset_" + str(index) * 32)
                turn = queue_profile_turn(self, saved)
                with self.storage.session() as session, session.transaction():
                    cancel_profile_turn(session, turn, fault=fault)
                    self.sql(
                        session,
                        "DELETE FROM conversation_agent_turns WHERE turn_id=:turn_id",
                        {"turn_id": turn.turn_id},
                    )
                with self.storage.session() as session:
                    with self.assertRaises(ValueError):
                        self.use(session, saved)
                    with self.assertRaises(ValueError):
                        self.delete(session, saved)
                    self.assertEqual(session.agent_profile_presets.get(saved.preset_id), saved)

    def test_binding_corruption_and_missing_default_or_projection_fail_closed(self):
        saved = self.sequential()
        with self.storage.session() as session:
            self.sequential_service(session, full=True).set_default(
                preset_id=PRESET, expected_revision=saved.revision, timestamp=TIME, **ORIGIN
            )
        with self.storage.session() as session, session.transaction():
            self.sql(
                session,
                "UPDATE agent_run_function_tool_preset_bindings SET binding_digest=:digest",
                {"digest": "sha256:" + "f" * 64},
            )
        with self.storage.session() as session, self.assertRaises(ValueError):
            session.agent_profile_presets.get(PRESET)
        with self.storage.session() as session, session.transaction():
            self.sql(session, "DELETE FROM agent_run_sequential_composition_preset_default")
        with self.storage.session() as session, self.assertRaises(ValueError):
            session.agent_profile_presets.get_default()
        with self.storage.session() as session, session.transaction():
            self.sql(session, "DELETE FROM agent_run_sequential_composition_presets")
        with self.storage.session() as session, self.assertRaises(ValueError):
            session.agent_profile_presets.list_records(
                limit=1, after_preset_id=None, include_deleted=False
            )

    def test_foreign_connections_and_readonly_mutations_are_rejected(self):
        saved = self.sequential()
        with self.storage.session() as session, self.storage.session() as foreign:
            store = session.agent_profile_presets
            with (
                patch.object(store, "_connection", foreign.connection),
                self.assertRaises(TransactionScopeError),
            ):
                store.get(PRESET)
            with (
                patch.object(session.sequential_revision_use, "_turns", foreign.turns),
                self.assertRaises(TransactionScopeError),
            ):
                self.use(session, saved)
            for method, args in (
                (
                    store.create,
                    dict(
                        preset_id=LEGACY,
                        document=document(),
                        revision="rev_" + "a" * 32,
                        timestamp=TIME,
                    ),
                ),
                (
                    store.replace,
                    dict(
                        preset_id=PRESET,
                        document=document(),
                        revision="rev_" + "b" * 32,
                        timestamp=LATER,
                    ),
                ),
                (
                    store.replace_family,
                    dict(
                        preset_id=PRESET,
                        expected_revision=saved.revision,
                        document=document(),
                        revision="rev_" + "b" * 32,
                        timestamp=LATER,
                    ),
                ),
                (
                    store.mark_deleted,
                    dict(preset_id=PRESET, revision="rev_" + "c" * 32, timestamp=LATER),
                ),
                (
                    store.set_default,
                    dict(preset_id=PRESET, preset_revision=saved.revision, timestamp=TIME),
                ),
                (store.clear_default, {}),
            ):
                with self.subTest(method=method.__name__), self.assertRaises(TransactionScopeError):
                    method(**args)
                with (
                    self.subTest(readonly=method.__name__),
                    session.read_snapshot(),
                    self.assertRaises(TransactionScopeError),
                ):
                    method(**args)

    def test_malformed_inventory_ids_are_rejected_before_cursor_or_limit(self):
        from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
            sequential_preset_snapshot_payload,
        )

        saved = self.sequential()
        for invalid in ("!", None, 1, [PRESET], PRESET + "suffix"):
            with (
                self.subTest(invalid=invalid),
                self.storage.session() as session,
                self.assertRaisesRegex(RuntimeError, "discard malformed probe"),
                session.transaction(),
            ):
                event = session.events.append(
                    event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
                    source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                    actor_id="local.node.operator",
                    payload=sequential_preset_snapshot_payload(saved, command_origin="local.http")
                    | {"preset_id": invalid},
                )
                for cursor in (None, "preset_" + "f" * 32):
                    with self.assertRaises(ValueError):
                        session.agent_profile_presets.list_records(
                            limit=1, after_preset_id=cursor, include_deleted=False
                        )
                self.assertIsNotNone(event.id)
                raise RuntimeError("discard malformed probe")

    def test_public_port_parameters_and_defaults_match(self):
        import inspect

        from branespace.data_layer.oracle.agents.profiles.revisions import (
            OracleSequentialPresetRevisionUse,
        )
        from branespace.data_layer.oracle.agents.profiles.sequential import (
            OracleSequentialAgentRunCompositionPresetStore,
        )
        from branespace.kernel.ports.agents.sequential_agent_run_composition_presets import (
            SequentialAgentRunCompositionPresetRevisionUse,
            SequentialAgentRunCompositionPresetStore,
        )

        for port, adapter in (
            (
                SequentialAgentRunCompositionPresetStore,
                OracleSequentialAgentRunCompositionPresetStore,
            ),
            (SequentialAgentRunCompositionPresetRevisionUse, OracleSequentialPresetRevisionUse),
        ):
            for name, method in vars(port).items():
                if name.startswith("_") or not callable(method):
                    continue
                expected, actual = (
                    inspect.signature(method).parameters,
                    inspect.signature(getattr(adapter, name)).parameters,
                )
                for key, parameter in expected.items():
                    self.assertEqual(
                        (parameter.kind, parameter.default),
                        (actual[key].kind, actual[key].default),
                        (name, key),
                    )
                for key in actual.keys() - expected.keys():
                    self.assertIsNot(actual[key].default, inspect.Parameter.empty, (name, key))

    def test_read_keeps_fact_parent_and_binding_children_on_one_snapshot(self):
        saved = self.sequential()
        with self.storage.session() as session:
            store = session.agent_profile_presets
            original, changed = store._get_projection, False

            def after_fact(preset_id):
                nonlocal changed
                if not changed:
                    changed = True
                    with self.storage.session() as writer:
                        self.sequential_service(writer, full=True).replace(
                            preset_id=PRESET,
                            expected_revision=saved.revision,
                            document=replace(saved.document, display_name="Concurrent replacement"),
                            timestamp=LATER,
                            **ORIGIN,
                        )
                return original(preset_id)

            with patch.object(store, "_get_projection", side_effect=after_fact):
                self.assertEqual(store.get(PRESET), saved)
            self.assertTrue(changed)
            self.assertEqual(store.get(PRESET).document.display_name, "Concurrent replacement")

    def test_concurrent_replacement_admits_one_revision_and_one_event(self):
        from threading import Barrier

        saved = self.sequential()
        barrier = Barrier(2, timeout=5)
        with self.storage.session() as session:
            before = session.events.head_sequence()

        def change(name):
            with self.storage.session() as writer:
                barrier.wait()
                try:
                    self.sequential_service(writer, full=True).replace(
                        preset_id=PRESET,
                        expected_revision=saved.revision,
                        document=replace(saved.document, display_name=name),
                        timestamp=LATER,
                        **ORIGIN,
                    )
                except SequentialAgentRunCompositionPresetRevisionConflict:
                    return "conflict"
                return "changed"

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(
                tuple(pool.map(change, ("First writer", "Second writer"))), ("changed", "conflict")
            )
        with self.storage.session() as session:
            self.assertEqual(session.events.head_sequence(), before + 1)
            self.assertEqual(
                session.agent_profile_presets.get(PRESET).document.function_tool_bindings,
                saved.document.function_tool_bindings,
            )

    def test_large_unicode_binding_json_and_exact_ordinal_order_survive_reopen(self):
        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
        from branespace.kernel.domain.tools.agent.declarations.arguments import (
            AgentToolArgumentsSchema,
        )
        from branespace.kernel.domain.tools.agent.declarations.bindings import (
            SavedToolBinding,
            SavedToolBindingSet,
        )
        from branespace.kernel.domain.tools.agent.declarations.definitions import (
            AgentToolDefinition,
        )
        from tests.contract.tools.agent.test_binding_authority import typed_binding_payload

        bindings = []
        for ordinal in (1, 2):
            payload = typed_binding_payload() | {
                "binding_id": str(uuid4()),
                "ordinal": ordinal,
                "projection_id": f"fixture.reader.read_{ordinal}",
            }
            definition = AgentToolDefinition.create(
                tool_alias=f"tool_{ordinal:04}",
                public_name="Local café",
                public_description="é" * 1024,
                arguments_schema=AgentToolArgumentsSchema.from_canonical_json(
                    payload["arguments_schema_canonical_json"]
                ),
            )
            payload.update(
                {key: value for key, value in definition.payload.items() if key != "tool_alias"}
            )
            binding = SavedToolBinding(payload)
            self.assertGreater(len(canonical_json_bytes(binding.payload)), 4000)
            bindings.append(binding)
        value = replace(
            document(),
            display_name="é" * 64,
            function_tool_bindings=SavedToolBindingSet(tuple(bindings)),
        )
        with self.storage.session() as session:
            saved = (
                self.sequential_service(session, full=True)
                .create(preset_id=PRESET, document=value, timestamp=TIME, **ORIGIN)
                .record
            )
        with self.storage.session() as session:
            self.assertEqual(session.agent_profile_presets.get(PRESET), saved)
            replacement = (
                self.sequential_service(session, full=True)
                .replace(
                    preset_id=PRESET,
                    expected_revision=saved.revision,
                    document=replace(value, display_name="Renamed"),
                    timestamp=LATER,
                    **ORIGIN,
                )
                .record
            )
        with self.storage.session() as session:
            self.assertEqual(session.agent_profile_presets.get(PRESET), replacement)

    def test_revision_guard_checks_later_corruption_even_after_live_use(self):
        saved = self.sequential()
        turn = queue_profile_turn(self, saved)
        with (
            self.native.without_message_projection_for_corruption(),
            self.storage.session() as session,
            session.transaction(),
        ):
            accepted = session.events.get_event(turn.accepted_event_id)
            last_id = "ffffffff-ffff-4fff-bfff-ffffffffffff"
            self.assertLess(turn.turn_id, last_id)
            session.events.append(
                event_type=accepted.event_type,
                source=accepted.source,
                actor_id=accepted.actor_id,
                payload=dict(accepted.payload) | {"turn_id": last_id},
            )
        with self.storage.session() as session, self.assertRaises(ValueError):
            self.use(session, saved)

    def test_current_families_empty_bindings_and_historical_creation_policy(self):
        from branespace.kernel.domain.agents.presets import sequential_composition_presets as domain

        base = _document_v5(display_name="Native family", selection_digit="a")
        values = {field.name: getattr(base, field.name) for field in fields(base)}
        values["computer_resource_reference"] = str(uuid4())
        constructors = (
            domain.SequentialAgentRunCompositionPresetDocument,
            domain.SequentialAgentRunCompositionPresetDocumentV2,
            domain.SequentialAgentRunCompositionPresetDocumentV3,
            domain.SequentialAgentRunCompositionPresetDocumentV4,
        )
        saved = [self.sequential(full=False)]
        for constructor in constructors:
            value = constructor(**{field.name: values[field.name] for field in fields(constructor)})
            with (
                self.storage.session() as session,
                self.assertRaises(SequentialAgentRunCompositionPresetRevisionConflict),
            ):
                self.sequential_service(session, full=True).create(
                    preset_id="preset_" + uuid4().hex, document=value, timestamp=TIME, **ORIGIN
                )
        with self.storage.session() as session:
            saved.append(
                self.sequential_service(session, full=True)
                .create(
                    preset_id="preset_" + "0" * 32,
                    document=document(empty=True),
                    timestamp=TIME,
                    **ORIGIN,
                )
                .record
            )
        with self.storage.session() as session:
            for record in saved:
                self.assertEqual(session.agent_profile_presets.get(record.preset_id), record)
            self.assertEqual(
                session.agent_profile_presets.list_records(
                    limit=1, after_preset_id=None, include_deleted=False, function_tools_only=True
                ),
                (saved[-1],),
            )
            legacy = session.sequential_presets.list_records(
                limit=5, after_preset_id=None, include_deleted=False
            )
            self.assertCountEqual(legacy, saved[:-1])
