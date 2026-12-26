"""OAuth ceremony, saved typed selection and the actual finite Agent worker."""

import asyncio
import json
import shutil
import unittest
from unittest.mock import patch

from branespace.app.runtime.oauth import resource_http as oauth_resource_http
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.tools.preparation.options import FunctionToolOptionsCatalog
from branespace.app.services.agents.tools.preparation.profile import (
    prepare_function_tool_profile,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.connections.catalog.sources import (
    CustomRemoteSourceCommands,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_coordinator as coordinator,
)
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_typed_coordinator as typed_fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as profiles
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_authority as authority,
)
from tests.integration.agents.function_tools.profiles import test_tool_options
from tests.integration.agents.function_tools.profiles.test_tool_options import QUERY
from tests.integration.extensions.authorization.discovery import test_typed_source as oauth
from tests.integration.extensions.runtime_agents import (
    test_function_tool_contributions as contributions,
)
from tests.integration.models.context.agent_fixture import (
    with_context_install,
    with_context_profile,
)
from tests.support.extensions.mcp_gateway import public_dns
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.unit.connections.test_oauth_metadata_http import FakeTlsSocket, response


class TypedOAuthCoordinatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The two real typed providers have independent stewards and authority.
        cls.template = type("TypedRunOAuthTemplate", (oauth.TypedOAuthSourceTests,), {})
        cls.template.addClassCleanup = cls.addClassCleanup
        with (
            patch.object(oauth, "STEWARD", "ai.branespace.fixture.oauth_documents"),
            patch.object(contributions, "STEWARD", "ai.branespace.fixture.oauth_documents"),
        ):
            cls.template.setUpClass()

    def setUp(self):
        with (
            patch.object(
                authority.RemoteFunctionToolAuthorityTests,
                "setUp",
                lambda owner: self.setup_authority(owner),
            ),
            patch.object(
                profiles.FunctionToolProfilePreparationTests,
                "harness",
                with_context_profile(profiles.FunctionToolProfilePreparationTests.harness),
            ),
            patch.object(
                test_tool_options,
                "_install",
                with_context_install(
                    test_tool_options._install,
                    expand_tool_result=False,
                ),
            ),
        ):
            coordinator.FunctionToolCoordinatorTests.setUp(self, public_submission=True)
        self.responses[0]["proposal"]["arguments_json"] = (
            '{"document_id":"approved-oauth-document"}'
        )

    def setup_authority(self, owner):
        owner.harness = h = profiles.FunctionToolProfilePreparationTests.harness(owner)
        asyncio.run(h.mounted.stop())
        for source in self.template.roots[0].iterdir():
            path = source / "plugin.json"
            if not path.is_file():
                continue
            target = h.root / source.name
            shutil.copytree(source, target)
            plugin_id = json.loads(path.read_text())["id"]
            install_enable_activate_plugin(h.home, plugin_id, h.root)
        runtime = load_plugin_runtime_providers(home=h.home, plugin_source_roots=(h.root,))
        h.mounted = mount_plugin_runtime(
            home=h.home, source_roots=(h.root,), loading_result=runtime
        )
        asyncio.run(h.mounted.start())
        h.computer_reference = h.mounted.computer_resources.inspection_records(
            durable_quarantined_physical_resource_lock_ids=(),
        )[0].descriptor.resource_reference
        base = self.oauth = self.template()
        coordinator.own_case(self, base)
        base.home, base.roots, base.runtime = h.home, (h.root,), runtime
        base.storage_provider = runtime._publication_metadata.storage_provider
        base.connection = base.new_connection()
        base.commands = CustomRemoteSourceCommands(
            storage_provider=base.storage_provider,
            home=h.home,
            plugin_source_roots=(h.root,),
            mounted_runtime=h.mounted,
        )
        self.vault = base.prepare_resource_call(
            expires_in=110 if "refresh" in self._testMethodName else 3600,
            allow_refresh="refresh" in self._testMethodName,
        )
        options = FunctionToolOptionsCatalog(
            home=h.home, plugin_source_roots=(h.root,), mounted_runtime=h.mounted
        )
        self.addCleanup(options.close)
        snapshot = options.issue(**QUERY)
        choices = [
            item.binding_id for item in snapshot.options if item.provider_id == base.source_id
        ]
        self.assertEqual(len(choices), 1)
        bindings = options.resolve(
            **QUERY, tool_options_snapshot_id=snapshot.tool_options_snapshot_id, binding_ids=choices
        )
        profiles.FunctionToolProfilePreparationTests.replace_profile(
            self, h, function_tool_bindings=bindings
        )
        owner.profile = prepare_function_tool_profile(
            **profiles.FunctionToolProfilePreparationTests.arguments(self, h)
        )
        owner.computer = profiles.FunctionToolProfilePreparationTests.computer(owner, h)
        owner.clock = 100.0
        owner.grants = FunctionToolProfileAuthority(
            profile=owner.profile, computer=owner.computer, monotonic=lambda: owner.clock
        )
        owner.addCleanup(owner.grants.close)

    execute = typed_fixture.TypedFunctionToolCoordinatorTests.execute

    def invoke_resource(self, *, text="Typed OAuth worker result"):
        body = {"schema_version": 1, "text": text, "private_trace": "private provider detail"}
        wire = FakeTlsSocket(response(json.dumps(body).encode()))
        with (
            patch("socket.getaddrinfo", side_effect=public_dns),
            patch.object(oauth_resource_http, "open_oauth_pinned_connection", return_value=wire),
            patch(
                "branespace.app.services.agents.runs.function_tools.execution.coordinator.default_secret_vault_registry",
                return_value=self.vault,
            ),
        ):
            result = self.execute()
        return result, wire

    def test_refresh_preserves_typed_authority_and_uses_the_new_credential_in_the_actual_worker(
        self,
    ):
        before = self.oauth.inspect()
        with self.oauth.network(
            (
                {
                    "access_token": "typed.synthetic.renewed",
                    "refresh_token": "typed.synthetic.rotated",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
            )
        ):
            result, wire = self.invoke_resource()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 3)
        self.assertEqual(len(self.oauth.sockets), 1)
        self.assertEqual(len(wire.sent), 1)
        self.assertIn(b"Bearer typed.synthetic.renewed", wire.sent[0])
        after = self.oauth.inspect()
        self.assertEqual(after.binding, before.binding)
        self.assertEqual(after.pointer["bundle_revision"], before.pointer["bundle_revision"] + 1)

    def test_unknown_refresh_preserves_credential_uncertainty_and_continues_without_a_tool_move(
        self,
    ):
        before = self.oauth.inspect()
        with self.oauth.network(({"access_token": "incomplete.rotation.fixture"},)):
            result, wire = self.invoke_resource()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 2)
        self.assertEqual(len(self.oauth.sockets), 1)
        self.assertEqual(len(wire.sent), 0)
        after = self.oauth.inspect()
        self.assertEqual(after.pointer, before.pointer)
        self.assertEqual(after.lifecycle.state, "outcome_unknown")
        self.assertTrue(after.lease.unresolved)
        self.assertIn(
            "authorization_reconciliation_required",
            canonical_json_bytes(self.f.owner.harness.requests()).decode(),
        )

    def test_oauth_typed_read_uses_exact_context_and_guarded_result_in_the_actual_worker(self):
        result, wire = self.invoke_resource()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 3)
        self.assertEqual(len(wire.sent), 1)
        self.assertIn(b"Bearer typed.synthetic.access", wire.sent[0])
        requests = self.f.owner.harness.requests()
        self.assertEqual(len(requests), 2)
        rendered = canonical_json_bytes(requests).decode()
        self.assertIn("Typed OAuth worker result", rendered)
        self.assertNotIn("private provider detail", rendered)
        self.assertNotIn("typed.synthetic.access", rendered)
        self.assertIn("https://mcp.example/mcp", self.displays[0].decode())
