"""HTTP review, one guarded inference, canonical receipt and exact Profile eligibility."""

import json
from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from io import BytesIO
from unittest import TestCase
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image

from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools import (
    AppFunctionToolPresetEndpoint,
)
from branespace.app.services.agents.tools.native.model_checks import reviewed_model_choices
from branespace.app.services.agents.tools.preparation.model import prepare_function_tool_model
from branespace.app.services.agents.tools.preparation.tools import (
    resolve_model_tool_contract_compatibility,
)
from branespace.app.services.governance.connections.lifecycle.commands import (
    create_connection,
    set_global_default_connection,
    update_connection,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.tools.agent.authority.scopes import FUNCTION_TOOLS_PROFILE
from branespace.kernel.domain.tools.agent.declarations.facets import model_tool_package_digest
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError
from branespace.kernel.domain.tools.capabilities.model_compatibility_check import (
    model_check_request,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.function_tools.profiles.test_saved_presets import document
from tests.integration.onboarding import test_native_tool_checks as native_http
from tests.support.extensions.native_tool_provider import (
    CATALOG,
    CONNECTION,
    MODEL,
    PLUGIN,
    NativeToolProviderFixture,
)
from tests.support.http.agent_presets import services

API = "/api/v1/onboarding/function-models"
PACKAGES = ("model.infer.tools.v1", *(f"model.infer.contextual_tools.v{i}" for i in range(1, 5)))

_MODEL = """
from branespace.plugin_api.model_context import ModelContextFacts, prepared_native_model_request

def model_options(query, context):
    return {"schema_id":"model.provider_options.v1", "provider_id":CATALOG, "capability_name":"model.infer",
            "options":[{"model_id":query.requested_model_id,"availability":"available","resolved_target":None}]}

def prepare(request, context):
    context.require_default_connection(CONNECTION)
    return prepared_native_model_request(
        core_request=request.payload, native_request={"model": request.payload["model"]["requested_model_id"]},
        facts=ModelContextFacts("fixture", context_window_tokens=8192), input_tokens=91,
        kind="measured", method="fixture-native",
    )

def model_handler(request, context):
    context.require_default_connection(CONNECTION)
    native = context.consume_prepared_model_request(request.payload)
    with CALLS.open("a") as f:
        f.write(json.dumps({"model": native["model"]}) + chr(10))
    mode = json.loads(CONTROL.read_text())["mode"]
    version = 2 if request.payload["schema_version"] == 4 else 1
    if mode == "ambiguous":
        raise TimeoutError("no response")
    if mode == "assistant":
        return {"schema_version":version,"response_kind":"assistant","assistant_text":"ok","stop_reason":"complete"}
    return {"schema_version":version, "response_kind":"tool_proposal",
            "proposal":{"tool_alias":"tool_0001", "arguments_json":'{"value":"confirmed"}'}}
"""


class FunctionModelCompatibilityHttpTests(NativeToolProviderFixture, TestCase):
    close = native_http.NativeToolCompatibilityHttpTests.close
    restart = native_http.NativeToolCompatibilityHttpTests.restart

    def install(self, root, home, plugin_id, manifest, source):
        references = manifest["capabilities"]["provides"][0]["contract_references"]
        for contract_id in PACKAGES:
            package = dict(
                steward_plugin_id="ai.branespace.core.models",
                contract_id=contract_id,
                contract_digest=model_tool_package_digest(contract_id),
            )
            references.append(package)
            source += (
                "\n    context.declare_provider_contract(provider_id="
                + repr(CATALOG)
                + ", **"
                + repr(package)
                + ")"
            )
        source = source.replace(
            'risk_class="high", handler=model_handler)',
            'risk_class="high", handler=model_handler, model_request_preparer=prepare)',
        )
        source += (
            f"\n    context.declare_model_provider_options(provider_id={CATALOG!r}, resolver=model_options)"
            "\n    from branespace.plugin_api.runtime.agent_tool_contributions_v1 import ModelToolContractCompatibility"
            "\n    context.declare_model_tool_contract_compatibility(facet=ModelToolContractCompatibility({"
            "'schema_id':'model.infer.tool_contract_compatibility.v1','schema_version':1,"
            f"'provider_id':{CATALOG!r},'model_id':'declared','contract_id':{PACKAGES[0]!r},"
            "'contract_steward_plugin_id':'ai.branespace.core.models',"
            f"'contract_digest':{model_tool_package_digest(PACKAGES[0])!r}}}))"
            f"\nCATALOG = {CATALOG!r}\n"
        )
        super().install(
            root, home, plugin_id, manifest, source + f"\nCONNECTION = {CONNECTION!r}\n" + _MODEL
        )

    @property
    def runtime(self):
        return self.mounted.loading_result_for_host(app_home=self.home, source_roots=(self.root,))

    def request(self, contract=PACKAGES[0]):
        target = dict(
            provider_id=CATALOG, provider_plugin_id=PLUGIN, model_id=MODEL, contract_id=contract
        )
        response = self.client.post(API + "/review", json=target, headers=native_http.HEADERS)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json()["connection_id"], self.connection_id)
        return dict(
            **target,
            expected_scope_digest=response.json()["scope_digest"],
            operation_id=str(uuid4()),
            allow_billable_check=True,
        )

    def check(self, body):
        result = self.client.post(API + "/check", json=body, headers=native_http.HEADERS)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()["state"]

    def resolve(self, contract=PACKAGES[0], model=MODEL):
        return resolve_model_tool_contract_compatibility(
            self.runtime, provider_id=CATALOG, model_id=model, contract_id=contract
        )[1].digest

    def test_each_package_requires_its_own_native_proposal_and_never_invokes_it(self):
        for contract in PACKAGES:
            with self.subTest(contract=contract):
                with self.assertRaises(AgentToolContractValidationError):
                    self.resolve(contract)
                before = len(self.paid_calls())
                body = self.request(contract)
                self.assertEqual(len(self.paid_calls()), before)
                self.assertEqual(self.check(body), "supported")
                self.assertEqual(self.resolve(contract), body["expected_scope_digest"])
                self.assertIn((CATALOG, MODEL), reviewed_model_choices(self.runtime, contract))
                self.assertEqual(self.check(body), "supported")
                self.assertEqual(len(self.paid_calls()), before + 1)
        self.assertFalse(self.catalog_calls.exists())
        self.assertFalse(self.option_calls.exists())
        self.restart()
        self.assertEqual(self.resolve(PACKAGES[-1]), body["expected_scope_digest"])
        with self.assertRaises(AgentToolContractValidationError):
            self.resolve(model="other")
        self.assertEqual(len(self.paid_calls()), len(PACKAGES))

    def test_required_file_check_sends_a_valid_png(self):
        block = model_check_request(PACKAGES[1], MODEL).payload["input"][1]
        with Image.open(BytesIO(b64decode(block["data"], validate=True))) as image:
            self.assertEqual(image.format, "PNG")
            image.verify()

    def test_checked_and_declared_choices_share_one_ordered_http_response(self):
        self.assertEqual(self.check(self.request()), "supported")
        endpoint = AppFunctionToolPresetEndpoint(
            storage_provider=self.provider,
            app_home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
        )
        self.addCleanup(endpoint.close)
        with TestClient(create_asgi_app(services=services(endpoint))) as client:
            response = client.get(
                "/api/v1/agent-run-sequential-function-tool-composition-options",
                params={"execution_profile": FUNCTION_TOOLS_PROFILE},
                headers=native_http.HEADERS,
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            [m["model_id"] for m in response.json()["model_options"]], ["declared", MODEL]
        )
        self.assertEqual(len(self.paid_calls()), 1)

    def test_consent_rejection_uncertain_outcome_and_stale_scope(self):
        target = self.request()
        no_consent = self.client.post(
            API + "/check",
            headers=native_http.HEADERS,
            json=target | {"allow_billable_check": False},
        )
        self.assertEqual(no_consent.status_code, 422)
        self.assertIn(self.client.post(API + "/check", json=target).status_code, (401, 403))
        self.assertEqual(self.paid_calls(), [])
        self.configure("assistant")
        self.assertEqual(self.check(target), "not_confirmed")
        self.assertEqual(self.check(target), "not_confirmed")
        with self.assertRaises(AgentToolContractValidationError):
            self.resolve()
        self.configure("ambiguous")
        unknown = self.request()
        self.assertEqual(self.check(unknown), "outcome_unknown")
        self.assertEqual(self.check(unknown), "outcome_unknown")
        self.assertEqual(len(self.paid_calls()), 2)
        self.configure()
        accepted = self.request()
        self.assertEqual(self.check(accepted), "supported")
        selected = replace(
            document(empty=True),
            model_provider_id=CATALOG,
            model_provider_plugin_id=PLUGIN,
            model_id=MODEL,
        )
        prepared = prepare_function_tool_model(
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            document=selected,
        )
        self.assertEqual(prepared.model_compatibility_digest, accepted["expected_scope_digest"])
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            prepared._require_loaded_route(selected, session=session)
        old = self.request()
        update_connection(
            storage_provider=self.provider,
            home=self.home,
            plugin_source_roots=(self.root,),
            connection_id=self.connection_id,
            settings={"account": "changed"},
            display_name="Test account",
            secret_refs={},
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        self.assertEqual(self.check(old), "unavailable")
        with self.assertRaises(AgentToolContractValidationError):
            self.resolve()
        with self.assertRaises(ValueError):
            prepared._require_loaded_route(selected)
        self.assertEqual(len(self.paid_calls()), 3)

    def test_upgraded_provider_reopens_review_for_checked_model_without_sending(self):
        from branespace.app.services.agents.tools.preparation.model import (
            FunctionToolModelToolsChanged,
            FunctionToolModelUnavailable,
        )
        from branespace.kernel.domain.tools.agent.declarations.bindings import (
            SavedToolBinding,
            SavedToolBindingSet,
        )

        def prepare(selected):
            return prepare_function_tool_model(
                home=self.home,
                plugin_source_roots=(self.root,),
                mounted_runtime=self.mounted,
                document=selected,
            )

        self.assertEqual(self.check(self.request()), "supported")
        selected = replace(
            document(empty=True),
            model_provider_id=CATALOG,
            model_provider_plugin_id=PLUGIN,
            model_id=MODEL,
        )
        model = prepare(selected)
        binding = SavedToolBinding(
            dict(
                document().function_tool_bindings.bindings[0].payload,
                model_tool_compatibility_digest=model.model_compatibility_digest,
                model_options_observation_digest=model.model_options_observation_digest,
            )
        )
        saved = replace(selected, function_tool_bindings=SavedToolBindingSet((binding,)))
        prepare(saved)
        self.close()
        package = self.root / PLUGIN
        manifest = package / "plugin.json"
        manifest.write_text(json.dumps(json.loads(manifest.read_text()) | {"version": "0.2.0"}))
        with (package / "runtime.py").open("a") as source:
            source.write("\n# Updated provider\n")
        self.activate(PLUGIN)
        self.restart()
        with self.assertRaisesRegex(FunctionToolModelToolsChanged, "^profile_tools_changed$"):
            prepare(saved)
        with self.assertRaisesRegex(
            FunctionToolModelUnavailable, "^function_tool_model_unavailable$"
        ):
            prepare(selected)
        with self.assertRaises(AgentToolContractValidationError):
            self.resolve()
        self.assertEqual(len(self.paid_calls()), 1)

    def test_wrong_alias_duplicate_extra_and_arbitrary_check_payloads_are_rejected(self):
        from branespace.kernel.domain.tools.capabilities.model_compatibility_check import (
            confirms_model_check,
        )

        for package in PACKAGES:
            for alias, arguments in (
                ("tool_0002", '{"value":"confirmed"}'),
                ("tool_0001", '{"value":"declined"}'),
                ("tool_0001", '{"value":"declined","value":"confirmed"}'),
                ("tool_0001", '{"value":"confirmed","extra":true}'),
            ):
                response = {
                    "schema_version": 2 if package == PACKAGES[-1] else 1,
                    "response_kind": "tool_proposal",
                    "proposal": {"tool_alias": alias, "arguments_json": arguments},
                }
                self.assertFalse(confirms_model_check(package, response))
        target = self.request()
        for changes in (
            {"input": "user data"},
            {"model_id": "*"},
            {"contract_id": "model.infer.v1"},
        ):
            refused = self.client.post(
                API + "/check", json=target | changes, headers=native_http.HEADERS
            )
            self.assertEqual(refused.status_code, 422)
        self.assertEqual(self.paid_calls(), [])

    def test_concurrent_submit_default_reselection_and_release_change(self):
        target = self.request()
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = tuple(pool.map(self.check, (target, target)))
        self.assertIn("supported", outcomes)
        self.assertTrue(set(outcomes) <= {"supported", "outcome_unknown"})
        self.assertEqual(len(self.paid_calls()), 1)
        other = create_connection(
            storage_provider=self.provider,
            home=self.home,
            plugin_source_roots=(self.root,),
            connection_type_id=CONNECTION,
            display_name="Other",
            settings={"account": "other"},
            secret_refs={},
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        for connection_id in (other.connection_id, self.connection_id):
            set_global_default_connection(
                storage_provider=self.provider,
                home=self.home,
                connection_type_id=CONNECTION,
                connection_id=connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            with self.assertRaises(AgentToolContractValidationError):
                self.resolve()
        new = self.request()
        self.assertNotEqual(new["expected_scope_digest"], target["expected_scope_digest"])
        self.assertEqual(self.check(new), "supported")
        self.assertEqual(len(self.paid_calls()), 2)
        native_http.NativeToolCompatibilityHttpTests.activate_new_release(self)
        self.restart()
        with self.assertRaises(AgentToolContractValidationError):
            self.resolve()
        self.assertEqual(len(self.paid_calls()), 2)
