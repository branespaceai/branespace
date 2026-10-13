"""Real HTTP choices use exact function contracts without granting or executing."""

from __future__ import annotations

import asyncio
import json
import shutil
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools import (
    AppFunctionToolPresetEndpoint,
)
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    AgentRunSequentialRuntimeRequirementDescriptor,
    agent_run_sequential_contract_digest,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.function_tools.profiles import test_http_presets as http
from tests.integration.agents.function_tools.profiles import test_preset_commands as profiles
from tests.integration.agents.function_tools.profiles import test_tool_options as tools
from tests.support.extensions.contract_sidecars import base_manifest_data
from tests.support.http.fakes import FakeAuthorityVerifier
from tests.support.substrate.home import sqlite_storage_provider
from tools.repository.repository_paths import REPOSITORY_ROOT

PATH = "/api/v1/agent-run-sequential-function-tool-composition-options"
AGENT = "ai.branespace.fixture.choices_agent"
PROVIDER = AGENT + ".default"


def install_agent(f):
    requirement = AgentRunSequentialRuntimeRequirementDescriptor(
        provider_id=PROVIDER, provider_plugin_id=AGENT, execution_profile=FUNCTION_TOOLS_PROFILE
    )
    agent_ref = dict(
        steward_plugin_id="ai.branespace.core.agent_runtime",
        contract_id=FUNCTION_TOOLS_PROFILE,
        contract_digest=agent_run_sequential_contract_digest(FUNCTION_TOOLS_PROFILE),
    )
    model_ref = dict(
        steward_plugin_id="ai.branespace.core.models",
        contract_id=requirement.payload["model_contract_id"],
        contract_digest=requirement.payload["model_contract_digest"],
    )
    shutil.copytree(
        REPOSITORY_ROOT / "plugins" / "core.agent_runtime", f.root / "core.agent_runtime"
    )
    manifest = base_manifest_data(
        plugin_id=AGENT,
        plugin_type="provider",
        entrypoints={"python": "runtime:register"},
        capabilities={
            "provides": [
                {"name": "agent.run", "risk_class": "high", "contract_references": [agent_ref]}
            ],
            "requires": ["model.infer"],
            "contract_requirements": [{"name": "model.infer", "accepts": [model_ref]}],
        },
    )
    manifest["runtime_artifacts"] = ["runtime.py", "worker.py"]
    tools._install(
        f.root,
        f.home,
        AGENT,
        manifest,
        f"""
def register(context):
    context.provide_capability(provider_id={PROVIDER!r}, capability_name="agent.run", risk_class="high")
    context.declare_provider_contract(provider_id={PROVIDER!r}, **{agent_ref!r})
    context.declare_agent_run_worker_handler(provider_id={PROVIDER!r},
        execution_profile={FUNCTION_TOOLS_PROFILE!r}, staged_module_name="worker",
        handler_name="handle", host_derived_tool_leaf_requirements=True)
""",
        extra_files={
            "worker.py": (
                "def handle(request, context):\n"
                '    raise AssertionError("Choices must never launch a worker.")\n'
            )
        },
    )
    asyncio.run(f.mounted.stop())
    f.mounted = mount_plugin_runtime(
        home=f.home,
        source_roots=(f.root,),
        loading_result=load_plugin_runtime_providers(home=f.home, plugin_source_roots=(f.root,)),
    )


class FunctionProfileChoicesTests(unittest.TestCase):
    def setUp(self):
        self.f = profiles.FunctionToolPresetCommandTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        install_agent(self.f)
        self.endpoint = AppFunctionToolPresetEndpoint(
            storage_provider=sqlite_storage_provider(self.f.home),
            app_home=self.f.home,
            plugin_source_roots=(self.f.root,),
            mounted_runtime=self.f.mounted,
        )
        self.addCleanup(self.endpoint.close)
        self.client = self.http()

    def http(self, *, allowed=True):
        client = TestClient(
            create_asgi_app(
                services=http.services(
                    self.endpoint, verifier=FakeAuthorityVerifier(allowed=allowed)
                )
            ),
            headers=http.AUTHORIZATION,
        )
        self.addCleanup(client.close)
        return client

    def query(self, profile=FUNCTION_TOOLS_PROFILE):
        return self.client.get(PATH, params={"execution_profile": profile})

    def test_explicit_contract_choices_are_readonly_and_computer_reference_is_current(self):
        before = self.f.events()
        with patch("socket.getaddrinfo", side_effect=AssertionError("choices did DNS")):
            response = self.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        values = response.json()
        self.assertEqual(values["execution_profile"], FUNCTION_TOOLS_PROFILE)
        self.assertEqual(
            values["agent_options"], [{"provider_id": PROVIDER, "provider_plugin_id": AGENT}]
        )
        self.assertEqual(
            [(item["provider_id"], item["model_id"]) for item in values["model_options"]],
            [(tools.MODEL_PROVIDER, tools.MODEL_ID)],
        )
        self.assertEqual(len(values["computer_options"]), 1)
        computer = values["computer_options"][0]
        current = self.f.mounted.computer_resources.inspection_records(
            durable_quarantined_physical_resource_lock_ids=()
        )[0].descriptor
        self.assertEqual(computer["resource_reference"], current.resource_reference)
        self.assertEqual(computer["display_label"], current.display_label)
        contextual = self.query(CONTEXTUAL_FUNCTION_TOOLS_PROFILE)
        self.assertEqual(contextual.status_code, 200, contextual.text)
        self.assertEqual(contextual.json()["agent_options"], [])
        self.assertEqual(self.f.events(), before)
        self.assertFalse(self.f.computer_calls.exists())

    def test_authority_and_closed_query_precede_runtime_reads(self):
        with patch.object(
            self.endpoint, "composition_choices", side_effect=AssertionError("read runtime")
        ):
            denied = self.http(allowed=False).get(PATH + "?bad=1")
            self.assertEqual(denied.status_code, 401)
            for query in (
                {},
                {"execution_profile": "agent.run.sequential.trusted_host.v1"},
                {"execution_profile": FUNCTION_TOOLS_PROFILE, "extra": "private"},
                [("execution_profile", FUNCTION_TOOLS_PROFILE)] * 2,
            ):
                response = self.client.get(PATH, params=query)
                self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(self.client.request("GET", PATH, content="private").status_code, 422)

    def test_source_change_and_closed_host_never_reuse_old_choices(self):
        self.assertEqual(self.query().status_code, 200)
        path = self.f.root / AGENT / "worker.py"
        path.write_text(path.read_text() + "\n# changed source\n")
        # Unstaged development edits do not replace the mounted artifact.
        self.assertEqual(self.query().json()["agent_options"][0]["provider_id"], PROVIDER)
        path = self.f.root / AGENT / "plugin.json"
        manifest = json.loads(path.read_text())
        manifest["version"] = "0.0.99"
        path.write_text(json.dumps(manifest))
        response = self.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["agent_options"][0]["provider_id"], PROVIDER)
        disable_plugin(
            home=self.f.home,
            plugin_source_roots=(self.f.root,),
            plugin_id=AGENT,
            command_origin="local.cli",
            storage_provider=sqlite_storage_provider(self.f.home),
        )
        response = self.query()
        self.assertIn(response.status_code, (200, 503), response.text)
        self.assertEqual(response.json().get("agent_options", []), [])
        asyncio.run(self.f.mounted.stop())
        response = self.query()
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("changed source", response.text)
