"""Disposable provider and local storage for native-tool compatibility tests."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.governance.connections.lifecycle.commands import (
    create_connection,
    set_global_default_connection,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CONTRACT_DIGEST
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CONTRACT_DIGEST,
    IMAGE_GENERATE_CONTRACT_ID,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_CONTRACT_DIGEST,
    WEB_SEARCH_CONTRACT_ID,
)
from tests.support.extensions.contract_sidecars import base_manifest_data
from tests.support.substrate.home import sqlite_storage_provider
from tools.repository.repository_paths import REPOSITORY_ROOT

PLUGIN = "ai.fixture.native_checks"
CATALOG = PLUGIN + ".models"
CONNECTION = PLUGIN + ".connection"
MODEL = "future-model-2099-09"
PRIVATE_OUTPUT = "PRIVATE_COMPATIBILITY_PROVIDER_RESPONSE"


class NativeToolProviderFixture:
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
        self.reader = None
        self.addCleanup(self.close)
        self.restart()

    def initialize_storage(self):
        initialize_selected_core(self.home)
        with (
            sqlite_storage_provider(self.home).session(readonly=True) as session,
            session.read_snapshot(),
        ):
            history = session.history.current()
        self.provider = sqlite_storage_provider(self.home, expected_history=history)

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
    if mode in tuple(code.value for code in CapabilityProviderFailureCode):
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
                        if (requested is None and model == models[0]) or model == requested]}}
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
