"""Real mounted native candidates and one-use HTTP compatibility checks.

Only provider I/O is a deterministic local fixture. Lifecycle, exact runtime,
contracts, command admission, canonical receipts and option readback are real.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Event
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.features.onboarding.composition import AppOnboardingReader
from branespace.app.services.agents.runs.sequential.callbacks.native.preparation import (
    NativeToolCompatibilityReviewRequired,
    prepare_sequential_native_tool,
)
from branespace.app.services.agents.tools.native.check_scope import (
    native_tool_check_route,
    native_tool_check_scope,
)
from branespace.app.services.agents.tools.native.provider_options import (
    read_agent_tool_candidates,
    resolve_agent_tool_provider_option,
    select_agent_tool_provider_route,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.connections.lifecycle.commands import (
    create_connection,
    disable_connection,
    set_global_default_connection,
    update_connection,
)
from branespace.app.services.governance.connections.lifecycle.queries import (
    resolve_global_default_connection,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CONTRACT_DIGEST
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CONTRACT_DIGEST,
    IMAGE_GENERATE_CONTRACT_ID,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_CONTRACT_DIGEST,
    WEB_SEARCH_CONTRACT_ID,
)
from tests.integration.onboarding.test_http_onboarding import _app
from tests.support.extensions.contract_sidecars import base_manifest_data
from tests.support.substrate.home import sqlite_storage_provider
from tools.repository.repository_paths import REPOSITORY_ROOT

PLUGIN = "ai.fixture.native_checks"
CATALOG = PLUGIN + ".models"
CONNECTION = PLUGIN + ".connection"
MODEL = "future-model-2099-09"
API = "/api/v1/onboarding/native-tool-options"
HEADERS = {"Authorization": "Bearer test"}
PRIVATE_OUTPUT = "PRIVATE_COMPATIBILITY_PROVIDER_RESPONSE"


class NativeToolCompatibilityHttpTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name).resolve()
        self.home = ensure_home(self.directory / "home")
        self.initialize_storage()
        self.root = self.directory / "plugins"
        for plugin in ("core.models", "core.tools"):
            shutil.copytree(REPOSITORY_ROOT / "plugins" / plugin, self.root / plugin)
            # These fixture catalogs declare contract packages and have no runtime entrypoint.
            values = dict(
                home=self.home,
                plugin_id="ai.branespace." + plugin,
                plugin_source_roots=(self.root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=self.provider,
            )
            install_plugin(**values)
            enable_plugin(**values)
        self.control = self.directory / "provider-control.json"
        self.calls = self.directory / "paid-calls.jsonl"
        self.catalog_calls = self.directory / "catalog-calls"
        self.option_calls = self.directory / "option-calls"
        self.release = self.directory / "release-handler"
        self.configure()
        self.install_provider()
        created = create_connection(
            storage_provider=self.provider,
            home=self.home,
            plugin_source_roots=(self.root,),
            connection_type_id=CONNECTION,
            display_name="Test account",
            settings={"account": "first"},
            secret_refs={},
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        self.connection_id = created.connection_id
        set_global_default_connection(
            storage_provider=self.provider,
            home=self.home,
            connection_type_id=CONNECTION,
            connection_id=self.connection_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        self.mounted = None
        self.client = None
        self.addCleanup(self.close)
        self.restart()

    def initialize_storage(self):
        initialize_selected_core(self.home)
        self.provider = sqlite_storage_provider(self.home)

    def onboarding_context(self):
        return None

    def activate(self, plugin_id):
        values = dict(
            home=self.home,
            plugin_id=plugin_id,
            plugin_source_roots=(self.root,),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            storage_provider=self.provider,
        )
        install_plugin(**values)
        enable_plugin(**values)
        result = activate_plugin(**values)
        self.assertTrue(result.activated, result)

    def install(self, root, home, plugin_id, manifest, source):
        folder = root / plugin_id
        folder.mkdir(parents=True)
        (folder / "plugin.json").write_text(json.dumps(manifest))
        (folder / "runtime.py").write_text(source)
        self.activate(plugin_id)

    def configure(self, mode="supported", *, models=(MODEL,)):
        self.control.write_text(json.dumps({"mode": mode, "models": list(models)}))

    def install_provider(self):
        claims = {
            "model.infer": {
                "steward_plugin_id": "ai.branespace.core.models",
                "contract_id": "model.infer.v1",
                "contract_digest": MODEL_INFER_CONTRACT_DIGEST,
            },
            "image.generate": {
                "steward_plugin_id": "ai.branespace.core.tools",
                "contract_id": IMAGE_GENERATE_CONTRACT_ID,
                "contract_digest": IMAGE_GENERATE_CONTRACT_DIGEST,
            },
            "web.search": {
                "steward_plugin_id": "ai.branespace.core.tools",
                "contract_id": WEB_SEARCH_CONTRACT_ID,
                "contract_digest": WEB_SEARCH_CONTRACT_DIGEST,
            },
        }
        manifest = base_manifest_data(
            plugin_id=PLUGIN,
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [
                    {"name": name, "risk_class": "high", "contract_references": [claim]}
                    for name, claim in claims.items()
                ],
                "requires": [],
            },
        )
        manifest["runtime_artifacts"] = ["runtime.py"]
        manifest["connection_types"] = [
            {
                "id": CONNECTION,
                "display_name": "Fixture account",
                "aliases": [],
                "settings_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"account": {"type": "string"}},
                    "required": ["account"],
                },
                "secret_requirements": {},
                "advertised_roles": ["model.infer"],
                "default_recommended": True,
            }
        ]
        self.install(
            self.root,
            self.home,
            PLUGIN,
            manifest,
            f"""
import base64
import hashlib
import json
from pathlib import Path
from time import monotonic, sleep
from branespace.plugin_api.runtime.provider_failure_v1 import CapabilityProviderFailure, CapabilityProviderFailureCode
CONTROL = Path({str(self.control)!r})
CALLS = Path({str(self.calls)!r})
CATALOG_CALLS = Path({str(self.catalog_calls)!r})
OPTION_CALLS = Path({str(self.option_calls)!r})
RELEASE = Path({str(self.release)!r})
def catalog(query, context):
    context.require_bound_connection()
    with CATALOG_CALLS.open("a") as log:
        log.write("catalog\\n")
    return {{"schema_id": "model.provider_account_catalog.v1", "provider_id": {CATALOG!r},
        "capability_name": "model.infer", "models": [{{"model_id": model, "classification": "account_available",
        "owned_by": None, "created_at": None}} for model in json.loads(CONTROL.read_text())["models"]]}}
def model_handler(request, context):
    raise AssertionError("Inference must never run for catalog or native checks")
def handler(request, context):
    context.require_default_connection({CONNECTION!r})
    control = json.loads(CONTROL.read_text())
    with CALLS.open("a") as log:
        log.write(json.dumps({{"capability": request.capability_name,
            "model": request.payload["model"]["requested_model_id"]}}) + "\\n")
    mode = control["mode"]
    if mode == "blocked":
        end = monotonic() + 5
        while not RELEASE.exists() and monotonic() < end:
            sleep(0.005)
        if not RELEASE.exists():
            raise TimeoutError("fixture release missing")
    if mode == "plaintext":
        return {PRIVATE_OUTPUT!r}
    if mode == "malformed":
        return {{"schema_version": 1, "answer": {PRIVATE_OUTPUT!r}, "sources": [], "provider_trace": {{}}}}
    if mode in ("authentication_failed", "rate_or_quota_limited", "timeout", "transport_failed"):
        return CapabilityProviderFailure(CapabilityProviderFailureCode(mode))
    capability = request.capability_name
    provider = {PLUGIN!r} + "." + capability.replace(".", "_")
    if mode == "wrong_trace":
        provider = "ai.fixture.foreign.provider"
    if capability == "image.generate":
        data = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aVxkAAAAASUVORK5CYII=")
        return {{"schema_version": 2, "image": {{"display_name": request.payload["display_name"],
            "media_type": "image/png", "encoding": "base64_chunks",
            "data_base64_chunks": [base64.b64encode(data).decode()],
            "size_bytes": len(data), "sha256": "sha256:" + hashlib.sha256(data).hexdigest()}},
            "provider_trace": {{"provider_id": provider, "provider_plugin_id": {PLUGIN!r},
            "request_schema": "image.generate.request.v2", "response_schema": "image.generate.response.v2"}}}}
    return {{"schema_version": 1, "answer": {PRIVATE_OUTPUT!r},
        "sources": [{{"url": "https://www.w3.org/", "title": "W3C"}}],
        "provider_trace": {{"provider_id": provider, "provider_plugin_id": {PLUGIN!r},
        "request_schema": "web.search.request.v1", "response_schema": "web.search.response.v1"}}}}
def options(capability, provider):
    def resolve(query, context):
        with OPTION_CALLS.open("a") as log:
            log.write(capability + "\\n")
        control = json.loads(CONTROL.read_text())
        if control["mode"] == "invalid_options":
            return {{"invalid": True}}
        availability = "unavailable" if control["mode"] == "unavailable_options" else "unverified"
        models = control["models"]
        requested = query["requested_model_id"]
        return {{"schema_id": "agent.tool.provider_options.v2", "schema_version": 2,
            "provider_id": provider, "provider_plugin_id": {PLUGIN!r}, "capability_name": capability,
            "options": [{{"model_id": model, "availability": availability}} for model in models
                        if requested is None or model == requested]}}
    return resolve
def register(context):
    context.provide_capability(provider_id={CATALOG!r}, capability_name="model.infer",
        risk_class="high", handler=model_handler)
    context.declare_provider_contract(provider_id={CATALOG!r}, **{claims["model.infer"]!r})
    context.declare_model_inference_authority(provider_id={CATALOG!r}, provider_class="deterministic_test",
        data_egress_class="none", connection_type_id={CONNECTION!r})
    context.declare_model_provider_account_catalog(provider_id={CATALOG!r}, resolver=catalog)
    for capability in ("image.generate", "web.search"):
        provider = {PLUGIN!r} + "." + capability.replace(".", "_")
        context.provide_capability(provider_id=provider, capability_name=capability, risk_class="high", handler=handler)
        context.declare_provider_contract(provider_id=provider, **{claims!r}[capability])
        context.declare_agent_tool_authority(provider_id=provider, capability_name=capability,
            provider_class="deterministic_test", data_egress_class="none", connection_type_id={CONNECTION!r})
        context.declare_agent_tool_provider_options(provider_id=provider, capability_name=capability,
            resolver=options(capability, provider), catalog_provider_id={CATALOG!r})
""",
        )

    def close(self):
        self.release.touch()
        if self.client is not None:
            self.client.close()
        if self.mounted is not None:
            asyncio.run(self.mounted.stop())

    def restart(self):
        self.close()
        runtime = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(self.root,), storage_provider=self.provider
        )
        self.assertEqual(
            {item.plugin_id: item.state for item in runtime.plugin_results}[PLUGIN], "loaded"
        )
        self.mounted = mount_plugin_runtime(
            home=self.home, source_roots=(self.root,), loading_result=runtime
        )
        self.reader = AppOnboardingReader(
            app_home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            storage_context=self.onboarding_context(),
        )
        self.client = TestClient(_app(self.reader))

    def candidates(self):
        response = self.client.post(API + "/query", headers=HEADERS, json={})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()["options"]

    def request(self, *, capability="web.search", operation_id=None):
        option = next(item for item in self.candidates() if item["capability_name"] == capability)
        return {
            key: option[key]
            for key in ("capability_name", "provider_id", "provider_plugin_id", "model_id")
        } | {
            "operation_id": operation_id or str(uuid4()),
            "expected_scope_digest": option["check_scope_digest"],
            "allow_billable_check": True,
        }

    def check(self, request):
        response = self.client.post(API + "/check", headers=HEADERS, json=request)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn(PRIVATE_OUTPUT, response.text)
        return response.json()["state"]

    def paid_calls(self):
        return (
            []
            if not self.calls.exists()
            else [json.loads(line) for line in self.calls.read_text().splitlines()]
        )

    def pagination_fixture(self):
        """Two real mounted catalogues; a full first provider cannot hide the next."""
        self.configure(models=tuple(f"model-{index:03}" for index in range(256)))
        plugin = PLUGIN + "_z"
        control = self.directory / "later-provider-control.json"
        control.write_text(json.dumps({"mode": "supported", "models": [MODEL]}))
        original = self.root / PLUGIN
        manifest = json.loads((original / "plugin.json").read_text().replace(PLUGIN, plugin))
        source = (original / "runtime.py").read_text().replace(PLUGIN, plugin)
        source = source.replace(repr(str(self.control)), repr(str(control)))
        self.install(self.root, self.home, plugin, manifest, source)
        connection_type = CONNECTION.replace(PLUGIN, plugin)
        connection = create_connection(
            storage_provider=self.provider,
            home=self.home,
            plugin_source_roots=(self.root,),
            connection_type_id=connection_type,
            display_name="Later provider",
            settings={"account": "later"},
            secret_refs={},
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        set_global_default_connection(
            storage_provider=self.provider,
            home=self.home,
            connection_type_id=connection_type,
            connection_id=connection.connection_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        self.restart()
        return plugin

    def test_native_catalog_pages_reach_later_provider_without_effects(self):
        later = self.pagination_fixture()
        first = self.client.post(API + "/query", headers=HEADERS, json={})
        self.assertEqual(first.status_code, 200, first.text)
        first = first.json()
        self.assertEqual(len(first["options"]), 512)
        self.assertEqual({item["provider_plugin_id"] for item in first["options"]}, {PLUGIN})
        self.assertEqual(first["next_cursor"], first["catalog_digest"] + ":256")
        second = self.client.post(
            API + "/query", headers=HEADERS, json={"cursor": first["next_cursor"]}
        )
        self.assertEqual(second.status_code, 200, second.text)
        second = second.json()
        self.assertEqual(second["catalog_digest"], first["catalog_digest"])
        self.assertIsNone(second["next_cursor"])
        self.assertEqual(len(second["options"]), 2)
        self.assertEqual({item["provider_plugin_id"] for item in second["options"]}, {later})
        self.assertTrue(all(item["compatibility"] == "unverified" for item in second["options"]))
        self.assertEqual(self.paid_calls(), [])

    def test_catalog_change_rejects_continuation_instead_of_skipping_model(self):
        self.pagination_fixture()
        first = self.client.post(API + "/query", headers=HEADERS, json={}).json()
        # Removing an earlier model would shift the later provider onto page one.
        self.configure(models=tuple(f"model-{index:03}" for index in range(255)))
        stale = self.client.post(
            API + "/query", headers=HEADERS, json={"cursor": first["next_cursor"]}
        )
        self.assertEqual(stale.status_code, 503)
        refreshed = self.client.post(API + "/query", headers=HEADERS, json={})
        self.assertEqual(refreshed.status_code, 200, refreshed.text)
        self.assertNotEqual(refreshed.json()["catalog_digest"], first["catalog_digest"])
        self.assertIsNone(refreshed.json()["next_cursor"])
        self.assertEqual(self.paid_calls(), [])

    def test_connection_revision_change_rejects_catalog_continuation(self):
        self.pagination_fixture()
        first = self.client.post(API + "/query", headers=HEADERS, json={}).json()
        update_connection(
            storage_provider=self.provider,
            home=self.home,
            plugin_source_roots=(self.root,),
            connection_id=self.connection_id,
            display_name="Same targets, changed account",
            settings={"account": "changed"},
            secret_refs={},
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        stale = self.client.post(
            API + "/query", headers=HEADERS, json={"cursor": first["next_cursor"]}
        )
        self.assertEqual(stale.status_code, 503)
        self.assertEqual(self.paid_calls(), [])

    def test_invalid_catalog_cursor_never_reaches_provider(self):
        for cursor in ("bad", "sha256:" + "a" * 64 + ":1", "sha256:" + "a" * 64 + ":2147483648"):
            response = self.client.post(API + "/query", headers=HEADERS, json={"cursor": cursor})
            self.assertEqual(response.status_code, 422, response.text)
        self.assertFalse(self.catalog_calls.exists())
        self.assertEqual(self.paid_calls(), [])

    def test_connectionless_legacy_options_remain_visible_without_catalog_io(self):
        from branespace.app.services.extensions.runtime.facets.agent_tool_facets import (
            AgentToolProviderOption,
        )

        def legacy_route(**arguments):
            route = select_agent_tool_provider_route(**arguments)
            return replace(
                route,
                authority=replace(route.authority, connection_type_id=None),
                resolver=replace(route.resolver, catalog_provider_id=None),
            )

        module = "branespace.app.services.agents.tools.native.discovery."
        with (
            patch(module + "select_agent_tool_provider_route", side_effect=legacy_route),
            patch(
                module + "read_agent_tool_candidates",
                return_value=(AgentToolProviderOption(MODEL, "available"),),
            ),
            patch(module + "account_models", side_effect=AssertionError("No legacy catalog")),
        ):
            response = self.client.post(API + "/query", headers=HEADERS, json={})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(response.json()["next_cursor"])
        self.assertEqual(len(response.json()["options"]), 2)
        self.assertTrue(
            all(item["compatibility"] == "supported" for item in response.json()["options"])
        )
        self.assertTrue(
            all(item["check_scope_digest"] is None for item in response.json()["options"])
        )
        self.assertFalse(self.catalog_calls.exists())
        self.assertEqual(self.paid_calls(), [])

    def resolve(self, capability="web.search"):
        return resolve_agent_tool_provider_option(
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            capability_name=capability,
            provider_id=PLUGIN + "." + capability.replace(".", "_"),
            provider_plugin_id=PLUGIN,
            model_id=MODEL,
        )

    def prepare_native(self, capability="web.search", **overrides):
        return prepare_sequential_native_tool(
            **{
                "home": self.home,
                "plugin_source_roots": (self.root,),
                "mounted_runtime": self.mounted,
                "capability_name": capability,
                "provider_id": PLUGIN + "." + capability.replace(".", "_"),
                "provider_plugin_id": PLUGIN,
                "model_id": MODEL,
            }
            | overrides
        )

    def activate_new_release(self):
        source = self.root / PLUGIN / "runtime.py"
        source.write_text(source.read_text() + "\n# New prepared release.\n")
        manifest_path = self.root / PLUGIN / "plugin.json"
        manifest = json.loads(manifest_path.read_text())
        manifest_path.write_text(json.dumps(dict(manifest, version="0.1.1")))
        for command in (disable_plugin, install_plugin, enable_plugin, activate_plugin):
            result = command(
                home=self.home,
                storage_provider=self.provider,
                plugin_id=PLUGIN,
                plugin_source_roots=(self.root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
        self.assertTrue(result.activated, result)

    def test_saved_native_selection_requires_review_after_upgrade_without_automatic_probe(self):
        capabilities = ("web.search", "image.generate")
        for capability in capabilities:
            self.assertEqual(self.check(self.request(capability=capability)), "supported")
            self.assertIsNotNone(self.prepare_native(capability))
        self.activate_new_release()
        self.restart()
        for capability in capabilities:
            with self.subTest(capability=capability):
                option_count = len(self.option_calls.read_text().splitlines())
                catalog_count = len(self.catalog_calls.read_text().splitlines())
                paid_count = len(self.paid_calls())
                with self.assertRaises(NativeToolCompatibilityReviewRequired):
                    self.prepare_native(capability)
                self.assertEqual(len(self.option_calls.read_text().splitlines()), option_count + 1)
                self.assertEqual(len(self.catalog_calls.read_text().splitlines()), catalog_count)
                self.assertEqual(len(self.paid_calls()), paid_count)
                self.assertIsNone(self.resolve(capability))
                self.assertEqual(self.check(self.request(capability=capability)), "supported")
                self.assertIsNotNone(self.prepare_native(capability))
                self.assertEqual(len(self.paid_calls()), paid_count + 1)

    def test_native_unavailable_routes_do_not_report_compatibility_review(self):
        self.assertIsNone(self.prepare_native(provider_id="ai.fixture.missing.provider"))
        for mode in ("invalid_options", "unavailable_options"):
            with self.subTest(mode=mode):
                self.configure(mode)
                self.assertIsNone(self.prepare_native())
        self.configure()
        disable_connection(
            storage_provider=self.provider,
            home=self.home,
            connection_id=self.connection_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        self.assertIsNone(self.prepare_native())
        asyncio.run(self.mounted.stop())
        self.assertIsNone(self.prepare_native())
        self.assertEqual(self.paid_calls(), [])
        self.assertFalse(self.catalog_calls.exists())

    def test_release_change_during_options_cannot_report_current_compatibility_review(self):
        def change_release(**arguments):
            result = read_agent_tool_candidates(**arguments)
            self.activate_new_release()
            return result

        with patch(
            "branespace.app.services.agents.tools.native.provider_options.read_agent_tool_candidates",
            side_effect=change_release,
        ):
            self.assertIsNone(self.prepare_native())
        self.assertEqual(self.option_calls.read_text().splitlines(), ["web.search"])
        self.assertEqual(self.paid_calls(), [])
        self.assertFalse(self.catalog_calls.exists())

    def test_future_account_model_requires_typed_check_and_survives_new_reader_and_mount(self):
        with patch("socket.getaddrinfo", side_effect=AssertionError("No real network in fixture")):
            candidates = self.candidates()
            self.assertEqual(len(candidates), 2)
            self.assertEqual({item["compatibility"] for item in candidates}, {"unverified"})
            self.assertEqual({item["model_id"] for item in candidates}, {MODEL})
            self.assertEqual(self.catalog_calls.read_text().splitlines(), ["catalog"])
            self.assertIsNone(self.resolve())
            self.assertEqual(self.paid_calls(), [])
            for capability in ("web.search", "image.generate"):
                request = self.request(capability=capability)
                self.assertEqual(self.check(request), "supported")
                self.assertEqual(self.check(request), "supported")
                self.assertIsNotNone(self.resolve(capability))
            self.assertEqual(len(self.paid_calls()), 2)
            self.restart()
            self.assertEqual({item["compatibility"] for item in self.candidates()}, {"supported"})
            self.assertIsNotNone(self.resolve())
            self.assertEqual(len(self.paid_calls()), 2)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            events = session.events.list_events()
            self.assertNotIn(SCOPED_PERMISSION_GRANTED_EVENT_TYPE, {e.event_type for e in events})
            self.assertNotIn(
                PRIVATE_OUTPUT, " ".join(json.dumps(to_json_compatible(e.payload)) for e in events)
            )

    @contextmanager
    def receipt_transaction_fault(self, *, operation="reserve", after_commit=False):
        """Interrupt one receipt transition around the real native transaction."""
        provider_type = type(self.provider)
        original_session = provider_type.session

        @contextmanager
        def faulty_session(provider, **arguments):
            with original_session(provider, **arguments) as session:
                if arguments.get("readonly"):
                    yield session
                    return
                original_transaction = session.transaction
                original_operation = getattr(session.native_tool_checks, operation)
                attempted = False

                def write(*args, **kwargs):
                    nonlocal attempted
                    result = original_operation(*args, **kwargs)
                    attempted = True
                    if not after_commit:
                        raise RuntimeError("synthetic interruption before commit")
                    return result

                @contextmanager
                def transaction():
                    with original_transaction() as scope:
                        yield scope
                    if attempted:
                        raise RuntimeError("synthetic lost commit acknowledgement")

                with (
                    patch.object(session.native_tool_checks, operation, side_effect=write),
                    patch.object(session, "transaction", transaction),
                ):
                    yield session

        with patch.object(provider_type, "session", faulty_session):
            yield

    def test_lost_reservation_acknowledgement_never_dispatches_or_replays(self):
        request = self.request()
        with self.receipt_transaction_fault(after_commit=True):
            self.assertEqual(self.check(request), "outcome_unknown")
        self.assertEqual(self.check(request), "outcome_unknown")
        self.assertEqual(self.paid_calls(), [])
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            record = session.native_tool_checks.get(request["operation_id"])
            self.assertEqual(record["state"], "outcome_unknown")

    def test_failed_reservation_transaction_leaves_no_partial_receipt_or_effect(self):
        request = self.request()
        with self.receipt_transaction_fault():
            self.assertEqual(self.check(request), "outcome_unknown")
        self.assertEqual(self.paid_calls(), [])
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.native_tool_checks.get(request["operation_id"]))
            self.assertIsNone(session.branes.get_brane(request["operation_id"]))

    def test_lost_settlement_acknowledgement_can_be_inspected_without_repeating_effect(self):
        request = self.request()
        with self.receipt_transaction_fault(operation="settle", after_commit=True):
            self.assertEqual(self.check(request), "outcome_unknown")
        self.assertEqual(len(self.paid_calls()), 1)
        self.assertEqual(self.check(request), "supported")
        self.assertEqual(len(self.paid_calls()), 1)

    def test_foreign_runtime_history_cannot_disclose_a_completed_check_or_discover(self):
        request = self.request()
        self.assertEqual(self.check(request), "supported")
        runtime = self.mounted.loading_result
        publication = runtime._publication_metadata
        foreign_history = replace(
            publication.history,
            identity=replace(publication.history.identity, store_id=str(uuid4())),
        )
        foreign_runtime = replace(
            runtime, _publication_metadata=replace(publication, history=foreign_history)
        )
        before = self.catalog_calls.read_text()
        with patch.object(self.mounted, "loading_result_for_host", return_value=foreign_runtime):
            self.assertEqual(self.check(request), "unavailable")
            response = self.client.post(API + "/query", headers=HEADERS, json={})
            self.assertEqual(response.status_code, 503)
        self.assertEqual(self.catalog_calls.read_text(), before)
        self.assertEqual(len(self.paid_calls()), 1)

    def test_receipt_participant_must_belong_to_the_exact_native_session(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with self.provider.session() as first, self.provider.session() as second:
            first.native_tool_checks = second.native_tool_checks
            with self.assertRaises(TransactionScopeError), first.transaction():
                self.fail("foreign participant was admitted")
            with self.assertRaises(TransactionScopeError), first.read_snapshot():
                self.fail("foreign participant was disclosed")

    def test_no_explicit_consent_never_reserves_or_dispatches(self):
        request = self.request()
        denied = {**request, "allow_billable_check": False}
        response = self.client.post(API + "/check", headers=HEADERS, json=denied)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            self.reader.check_native_tool_compatibility(**denied).state, "access_denied"
        )
        self.assertEqual(self.paid_calls(), [])
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.native_tool_checks.get(request["operation_id"]))

    def test_concurrent_duplicate_and_restart_pending_never_repeat_paid_handler(self):
        request = self.request()
        self.configure("blocked")
        self.release.unlink(missing_ok=True)
        with ThreadPoolExecutor(2) as pool:
            future = pool.submit(self.check, request)
            try:
                deadline = monotonic() + 3
                while not self.paid_calls() and monotonic() < deadline:
                    Event().wait(0.01)
                self.assertEqual(len(self.paid_calls()), 1)
                self.assertEqual(self.check(request), "outcome_unknown")
            finally:
                self.release.touch()
            self.assertEqual(future.result(timeout=3), "supported")
        self.assertEqual(len(self.paid_calls()), 1)
        pending = self.request()
        runtime = self.mounted.loading_result
        route = select_agent_tool_provider_route(
            app_home=self.home,
            source_roots=(self.root,),
            runtime=runtime,
            capability_name="web.search",
            provider_id=pending["provider_id"],
            provider_plugin_id=PLUGIN,
        )
        scope = native_tool_check_scope(
            native_tool_check_route(
                storage_provider=self.provider,
                app_home=self.home,
                plugin_source_roots=(self.root,),
                resolved=route,
            ),
            MODEL,
        )
        self.assertEqual(scoped_authority_scope_digest(scope), pending["expected_scope_digest"])
        with self.provider.session() as session, session.transaction() as transaction_scope:
            consumed, _ = session.native_tool_checks.reserve(
                pending["operation_id"], scope, transaction_scope=transaction_scope
            )
        self.assertTrue(consumed)
        self.restart()
        self.assertEqual(self.check(pending), "outcome_unknown")
        self.assertEqual(len(self.paid_calls()), 1)

    def test_connection_revision_change_and_disabled_release_reject_old_scope_without_effect(self):
        request = self.request()
        self.assertEqual(self.check(request), "supported")
        self.assertIsNotNone(self.resolve())
        request = self.request()
        update_connection(
            storage_provider=self.provider,
            home=self.home,
            plugin_source_roots=(self.root,),
            connection_id=self.connection_id,
            display_name="Updated",
            settings={"account": "second"},
            secret_refs={},
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        self.assertEqual(self.check(request), "unavailable")
        fresh = self.request()
        self.assertNotEqual(fresh["expected_scope_digest"], request["expected_scope_digest"])
        self.assertIsNone(self.resolve())
        disable_plugin(
            home=self.home,
            storage_provider=self.provider,
            plugin_id=PLUGIN,
            plugin_source_roots=(self.root,),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        self.assertEqual(self.check(fresh), "unavailable")
        self.assertEqual(len(self.paid_calls()), 1)

    def test_invalid_results_and_operational_failures_never_mean_supported_or_unsupported(self):
        for mode, expected in (
            ("plaintext", "not_confirmed"),
            ("malformed", "not_confirmed"),
            ("wrong_trace", "not_confirmed"),
            ("authentication_failed", "access_denied"),
            ("rate_or_quota_limited", "not_confirmed"),
            ("timeout", "outcome_unknown"),
            ("transport_failed", "outcome_unknown"),
        ):
            with self.subTest(mode=mode):
                self.configure(mode)
                request = self.request()
                self.assertEqual(self.check(request), expected)
                self.assertEqual(self.check(request), expected)
                self.assertIsNone(self.resolve())
                self.assertEqual(
                    {item["compatibility"] for item in self.candidates()}, {"unverified"}
                )
        self.assertEqual(len(self.paid_calls()), 7)

    def test_removed_account_model_cannot_be_checked_or_bound(self):
        request = self.request()
        self.configure(models=())
        self.assertEqual(self.candidates(), [])
        self.assertEqual(self.check(request), "unavailable")
        self.assertIsNone(self.resolve())
        self.assertEqual(self.paid_calls(), [])

    def test_captured_foreign_default_is_rejected_for_catalog_and_paid_handler(self):
        foreign = create_connection(
            storage_provider=self.provider,
            home=self.home,
            plugin_source_roots=(self.root,),
            connection_type_id=CONNECTION,
            display_name="Other account",
            settings={"account": "foreign"},
            secret_refs={},
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        defaults = []
        for connection_id in (foreign.connection_id, self.connection_id):
            set_global_default_connection(
                storage_provider=self.provider,
                home=self.home,
                connection_type_id=CONNECTION,
                connection_id=connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            defaults.append(
                resolve_global_default_connection(
                    storage_provider=self.provider,
                    home=self.home,
                    plugin_source_roots=(self.root,),
                    connection_type_id=CONNECTION,
                )
            )
        foreign_default, expected_default = defaults
        request = self.request()
        # The operation guards read canonical A. Simulate a context resolver
        # retaining B after a default A -> B -> A race; it must reject actual B.
        target = (
            "branespace.app.services.governance.connection_context.queries."
            "resolve_global_default_connection"
        )
        with patch(target, return_value=foreign_default):
            response = self.client.post(API + "/query", headers=HEADERS, json={})
            self.assertEqual(response.status_code, 503)
            self.assertEqual(self.check(request), "unavailable")
        with patch(target, side_effect=[expected_default, foreign_default]):
            self.assertEqual(self.check(request), "outcome_unknown")
        self.assertEqual(self.paid_calls(), [])
        self.assertIsNone(self.resolve())

    def test_new_canonical_release_rejects_retained_mount_and_previous_supported_receipt(self):
        request = self.request()
        source = self.root / PLUGIN / "runtime.py"
        source.write_text(source.read_text() + "\n# New staged release.\n")
        # Editing a development catalog does not replace the active artifact.
        self.assertEqual(self.check(request), "supported")
        self.assertIsNotNone(self.resolve())
        pending = self.request()
        manifest_path = self.root / PLUGIN / "plugin.json"
        manifest = json.loads(manifest_path.read_text())
        manifest_path.write_text(json.dumps(dict(manifest, version="0.1.1")))
        for command in (disable_plugin, install_plugin, enable_plugin, activate_plugin):
            result = command(
                home=self.home,
                storage_provider=self.provider,
                plugin_id=PLUGIN,
                plugin_source_roots=(self.root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
        self.assertTrue(result.activated, result)
        self.assertEqual(self.check(pending), "unavailable")
        response = self.client.post(API + "/query", headers=HEADERS, json={})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(len(self.paid_calls()), 1)
        self.restart()
        fresh = self.request()
        self.assertNotEqual(fresh["expected_scope_digest"], request["expected_scope_digest"])
        self.assertEqual({item["compatibility"] for item in self.candidates()}, {"unverified"})
        self.assertIsNone(self.resolve())
        self.assertEqual(len(self.paid_calls()), 1)

    def test_http_authority_and_closed_requests_precede_any_catalog_or_effect(self):
        for path in (API + "/query", API + "/check"):
            self.assertEqual(self.client.post(path, content="invalid").status_code, 401)
            self.assertEqual(
                self.client.post(path, headers=HEADERS, json={"unknown": "PRIVATE"}).status_code,
                422,
            )
            self.assertEqual(
                self.client.post(path + "?unexpected=1", headers=HEADERS, json={}).status_code, 422
            )
        self.assertFalse(self.catalog_calls.exists())
        self.assertEqual(self.paid_calls(), [])


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLNativeToolCompatibilityHttpTests(NativeToolCompatibilityHttpTests):
    def initialize_storage(self):
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from tests.integration.substrate.persistence.test_conversation_storage import (
            PostgreSQLConversationStorageTests,
        )

        home = self.home
        PostgreSQLConversationStorageTests.setUp(self)
        self.home = home
        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)

    from tests.integration.substrate.persistence.test_conversation_storage import (
        PostgreSQLConversationStorageTests as _native,
    )

    reopen = _native.reopen

    def onboarding_context(self):
        from branespace.app.services.onboarding.storage import OnboardingStorage

        # Explicit R&D composition; normal startup eligibility is unchanged.
        return OnboardingStorage(self.provider, _full_apply_allowed=True)
