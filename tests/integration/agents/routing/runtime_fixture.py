"""Disposable mounted router and structured leaf; no live providers or homes."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
from dataclasses import asdict
from pathlib import Path
from threading import Event
from time import monotonic_ns
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.composition_presets import create_agent_run_composition_preset
from branespace.app.services.agents.routing.inspection import inspect_router_binding
from branespace.app.services.agents.routing.invocation import invoke_profile_route
from branespace.app.services.agents.routing_profiles.authority import routing_profile_grant_requests
from branespace.app.services.agents.routing_profiles.reviews import RoutingProfileReviews
from branespace.app.services.agents.routing_profiles.service import RoutingProfiles
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.management.settings.commands import replace_plugin_settings
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
)
from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileCandidate
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
    MODEL_INFER_STRUCTURED_CONTRACT_ID,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.support.plugins.lifecycle import initialized_home
from tools.repository.repository_paths import REPOSITORY_ROOT

ROUTER_PLUGIN = "ai.branespace.profile.router"
ROUTER_PROVIDER = ROUTER_PLUGIN + ".default"
MODEL_PLUGIN = "ai.example.routing_classifier"
MODEL_PROVIDER = MODEL_PLUGIN + ".default"
MODEL_ID = "synthetic-exact-model"
ROUTER_SOURCE = Path(
    os.environ.get(
        "BRANESPACE_PROFILE_ROUTER_SOURCE",
        str(REPOSITORY_ROOT.parent / "branespace_plugins" / "profile.router"),
    )
)
ROUTER_AVAILABLE = (ROUTER_SOURCE / "plugin.json").is_file()


class RuntimeFixture:
    def __init__(
        self,
        *,
        classifier=True,
        router_behavior=None,
        structured=True,
        second_selector=False,
        router_settings=None,
        storage_provider=None,
        optional_classifier=False,
        save_settings=True,
        router_schema=None,
        router_plugin_id=ROUTER_PLUGIN,
        model_options=False,
        summary_contract=False,
    ):
        self.temporary = tempfile.TemporaryDirectory(prefix="routing-runtime-")
        self.directory = Path(self.temporary.name)
        self.home = (
            initialized_home(self.directory)
            if storage_provider is None
            else ensure_home(self.directory / ".branespace")
        )
        self._selected_storage = (
            select_core_storage(self.home) if storage_provider is None else None
        )
        self.storage_provider = (
            self._selected_storage.conversation_storage()
            if self._selected_storage is not None
            else storage_provider
        )
        self.root = self.directory / "plugins"
        self.root.mkdir()
        self.mounted = None
        self.reviews = None
        self.profile = None
        self.router_plugin_id = router_plugin_id
        self.router_provider_id = router_plugin_id + ".default"
        self.control = self.directory / "model-control.json"
        self.calls = self.directory / "model-calls.jsonl"
        self.configure()
        for name in (
            "core.tools",
            "core.models",
            "core.conversations",
            "core.artifacts",
            "core.context_assembly",
        ):
            shutil.copytree(REPOSITORY_ROOT / "plugins" / name, self.root / name)
        shutil.copytree(ROUTER_SOURCE, self.root / "profile.router")
        shutil.copytree(
            ROUTER_SOURCE.parent / "context.compaction", self.root / "context.compaction"
        )
        if (
            second_selector
            or optional_classifier
            or router_schema is not None
            or router_plugin_id != ROUTER_PLUGIN
        ):
            path = self.root / "profile.router" / "plugin.json"
            manifest = json.loads(path.read_text())
            manifest["id"] = router_plugin_id
            if router_schema is not None:
                manifest["settings_schema"] = router_schema
            properties = manifest["settings_schema"]["properties"]
            if second_selector:
                properties["other_classifier"] = dict(properties["classifier_model"])
            if optional_classifier:
                # The generic contract also allows deterministic routers. This
                # deliberate fixture variant is not the official model router.
                manifest["settings_schema"]["required"] = []
            path.write_text(json.dumps(manifest), encoding="utf-8")
            source = self.root / "profile.router" / "router_runtime" / "runtime.py"
            source.write_text(source.read_text().replace(ROUTER_PLUGIN, router_plugin_id))
        if router_behavior is not None:
            self._adversarial_router(router_behavior)
        self._write_model(
            structured, model_options=model_options, summary_contract=summary_contract
        )
        for plugin_id in (MODEL_PLUGIN, "ai.branespace.context.compaction", router_plugin_id):
            install_plugin(
                home=self.home,
                plugin_id=plugin_id,
                plugin_source_roots=(self.root,),
                command_origin="local.cli",
                storage_provider=self.storage_provider,
            )
            enable_plugin(
                home=self.home,
                plugin_id=plugin_id,
                command_origin="local.cli",
                storage_provider=self.storage_provider,
            )
            activated = activate_plugin(
                home=self.home,
                plugin_id=plugin_id,
                plugin_source_roots=(self.root,),
                command_origin="local.cli",
                storage_provider=self.storage_provider,
            )
            if not activated.activated:
                raise AssertionError(activated.failure_code)
        settings = {"routing_guidance": "Use the explicit complete-task candidate."}
        if classifier:
            settings["classifier_model"] = {"provider_id": MODEL_PROVIDER, "model_id": MODEL_ID}
        settings.update(router_settings or {})
        self.settings = (
            replace_plugin_settings(
                home=self.home,
                plugin_source_roots=(self.root,),
                plugin_id=router_plugin_id,
                settings=settings,
                expected_revision=None,
                command_origin="local.cli",
                storage_provider=self.storage_provider,
            )
            if save_settings
            else None
        )
        self.runtime = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(self.root,), storage_provider=self.storage_provider
        )
        self.mounted = mount_plugin_runtime(
            home=self.home,
            source_roots=(self.root,),
            loading_result=self.runtime,
        )
        self.profiles = RoutingProfiles(
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            storage_provider=self.storage_provider,
        )

    def close(self):
        if self.reviews is not None:
            self.reviews.close()
        if self.mounted is not None:
            asyncio.run(self.mounted.stop())
        if self._selected_storage is not None:
            self._selected_storage.close()
        self.temporary.cleanup()

    def binding(self):
        return inspect_router_binding(
            self.home,
            self.router_provider_id,
            (self.root,),
            self.mounted,
            storage_provider=self.storage_provider,
        )

    def configure(self, mode="selected", alias="act"):
        self.control.write_text(json.dumps({"mode": mode, "alias": alias}), encoding="utf-8")

    def model_calls(self):
        if not self.calls.exists():
            return []
        return [json.loads(line) for line in self.calls.read_text().splitlines()]

    def model_events(self):
        with self.storage_provider.session(readonly=True) as session, session.read_snapshot():
            return tuple(
                event
                for event in session.events.list_events()
                if event.event_type.startswith("kernel.model.")
            )

    def create_profile(
        self,
        *,
        authorize=True,
        fallback_alias="answer",
        context_strategy="compact",
        recent_context_tokens=20000,
    ):
        candidates = []
        for alias, description in (
            ("answer", "Explain supplied facts without taking external actions."),
            ("act", "Complete authorized tool actions and all dependent task steps."),
        ):
            preset = create_agent_run_composition_preset(
                home=self.home,
                display_name=alias,
                agent_provider_id="ai.example.destination.default",
                agent_provider_plugin_id="ai.example.destination",
                model_provider_id=MODEL_PROVIDER,
                model_provider_plugin_id=MODEL_PLUGIN,
                model_id=MODEL_ID,
                command_origin="local.cli",
                storage_provider=self.storage_provider,
            ).preset
            candidates.append(
                RoutingProfileCandidate(
                    alias,
                    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
                    preset.preset_id,
                    preset.revision,
                    description,
                )
            )
        self.profile, _ = self.profiles.mutate(
            operation="create",
            command_origin="local.cli",
            idempotency_key=str(uuid4()),
            display_name="Synthetic routing profile",
            router_provider_id=self.router_provider_id,
            candidates=tuple(candidates),
            fallback_alias=fallback_alias,
            context_strategy=context_strategy,
            recent_context_tokens=recent_context_tokens,
            compaction_provider_id="ai.branespace.context.compaction.default",
            compaction_provider_plugin_id="ai.branespace.context.compaction",
        )
        if authorize:
            self.authorize()
        return self.profile

    def authorize(self):
        def presenter(**surface):
            if surface["presenter_session_id"] != "synthetic-presenter":
                raise ValueError("Invalid test presenter")

        self.reviews = RoutingProfileReviews(self.profiles, require_presenter=presenter)
        surface = {
            "authority_scope": "local_operator",
            "shell_origin": "http://localhost",
            "presenter_session_id": "synthetic-presenter",
        }
        review = self.reviews.inspect(
            profile_id=self.profile.profile_id,
            expected_revision=self.profile.revision,
            **surface,
        )
        self.reviews.authorize(
            profile_id=self.profile.profile_id,
            expected_revision=self.profile.revision,
            review_id=review.review_id,
            idempotency_key=str(uuid4()),
            **surface,
        )

    def context_source(self, blocks):
        from hashlib import sha256

        from branespace.app.services.agents.conversations.messages.message_graph import (
            record_text_blocks_message_for_conversation,
        )
        from branespace.app.services.agents.routing.context import RoutingContextOwner
        from branespace.app.services.agents.routing.storage import routing_session
        from branespace.app.services.agents.runs.core.context import (
            AgentRunConversationHistorySource,
            AgentRunConversationHistorySourceMessage,
        )
        from branespace.app.services.agents.sessions import AgentSessionService
        from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
            require_personal_scope,
        )
        from branespace.kernel.domain.agents.routing.attempts import RoutingAttempt
        from tests.support.agents.runs.session_service import AUTHORITY_SCOPE

        if self.binding().classifier is None:
            return None
        service = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=(self.root,),
            storage_provider=self.storage_provider,
        )
        conversation = service.create_session(
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key=str(uuid4()),
        ).session.session_id
        messages = []
        for text in blocks:
            item = record_text_blocks_message_for_conversation(
                app_home=self.home,
                storage_provider=self.storage_provider,
                conversation_id=conversation,
                text_blocks=(text,),
                actor_id=None,
            )
            messages.append(
                AgentRunConversationHistorySourceMessage(
                    item.message_id, "user", (text,), content_object_id=item.content_object_id
                )
            )
        with routing_session(service._execution) as (store, context):
            attempt = RoutingAttempt(
                str(uuid4()),
                conversation,
                self.profile.profile_id,
                self.profile.revision,
                "sha256:" + sha256(str(uuid4()).encode()).hexdigest(),
                "sha256:" + "b" * 64,
                "c" * 64,
            )
            store.reserve(attempt)
            principal = require_personal_scope(context.session)
        owner = RoutingContextOwner(
            self.storage_provider,
            principal,
            conversation,
            attempt.attempt_id,
            self.profile,
            self.binding(),
            str(uuid4()),
        )
        return AgentRunConversationHistorySource(tuple(messages), False, context_owner=owner)

    def invoke(self, **changes):
        args = dict(
            app_home=self.home,
            mounted_runtime=self.mounted,
            storage_provider=self.storage_provider,
            profile=self.profile,
            task_text_blocks=("Complete that action, then explain the result.",),
            context_source=self.context_source(
                changes.pop("context_text_blocks", ("Earlier authorized context.",))
            ),
            previous_target_alias="answer",
            attachments=({"media_type": "text/plain", "size_bytes": 12},),
            deadline_ns=monotonic_ns() + 10_000_000_000,
            cancellation=Event(),
            invocation_id=str(uuid4()),
            plugin_source_roots=(self.root,),
        )
        return invoke_profile_route(**(args | changes))

    def revoke(self, purpose):
        (request,) = (
            item[1]
            for item in routing_profile_grant_requests(record=self.profile, binding=self.binding())
            if item[0] == purpose
        )
        with self.storage_provider.session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).revoke(**asdict(request.grant), actor_id="synthetic-operator")

    def _write_model(self, structured, *, model_options=False, summary_contract=False):
        folder = self.root / "routing_classifier"
        folder.mkdir()
        contract = MODEL_INFER_STRUCTURED_CONTRACT_ID if structured else MODEL_INFER_CONTRACT_ID
        digest = (
            MODEL_INFER_STRUCTURED_CONTRACT_DIGEST if structured else MODEL_INFER_CONTRACT_DIGEST
        )
        manifest = {
            "id": MODEL_PLUGIN,
            "name": "Synthetic routing leaf",
            "version": "0.1.0",
            "type": "model_provider",
            "entrypoints": {"python": "classifier_leaf:register"},
            "runtime_artifacts": ["classifier_leaf.py"],
            "capabilities": {
                "provides": [
                    {
                        "name": "model.infer",
                        "risk_class": "high",
                        "contract_references": [
                            {
                                "steward_plugin_id": "ai.branespace.core.models",
                                "contract_id": contract,
                                "contract_digest": digest,
                            }
                        ],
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
        if structured and summary_contract:
            manifest["capabilities"]["provides"][0]["contract_references"].append(
                {
                    "steward_plugin_id": "ai.branespace.core.models",
                    "contract_id": MODEL_INFER_CONTRACT_ID,
                    "contract_digest": MODEL_INFER_CONTRACT_DIGEST,
                }
            )
        (folder / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
        (folder / "classifier_leaf.py").write_text(
            f"""
import json

def handle(request, context):
    if context.model_request_prepared:
        context.consume_prepared_model_request(request.payload)
    with open({str(self.control)!r}, encoding="utf-8") as stream:
        control = json.load(stream)
    payload = request.payload
    with open({str(self.calls)!r}, "a", encoding="utf-8") as stream:
        stream.write(json.dumps({{"model": dict(payload["model"]),
            "input": [dict(item) for item in payload["input"]],
            "generation": dict(payload["generation"]),
            "result_schema": dict(payload.get("result_schema", {{}}))}}) + "\\n")
    if "result_schema" not in payload:
        return {{"schema_version":1, "stop_reason":"complete",
            "output":[{{"type":"text", "text":"Retained earlier facts."}}]}}
    if control["mode"] == "failed":
        raise RuntimeError("private synthetic provider error")
    if control["mode"] == "malformed":
        return {{"schema_version": 1, "outcome": "complete", "value_canonical_json": "not-json"}}
    if control["mode"] == "budgeted":
        # A small decision can require more generation than its serialized JSON.
        if payload["generation"].get("max_output_tokens", 1_536) < 1_024:
            return {{"schema_version": 1, "outcome": "max_output_tokens"}}
        control["mode"] = "selected"
    decision = {{"schema_version": 1, "outcome": control["mode"],
        "target_alias": control["alias"] if control["mode"] == "selected" else ""}}
    return {{"schema_version": 1, "outcome": "complete",
        "value_canonical_json": json.dumps(decision, sort_keys=True, separators=(",", ":"))}}

def register(context):
    context.provide_capability(provider_id={MODEL_PROVIDER!r}, capability_name="model.infer",
        risk_class="high", handler=handle, model_request_preparer=prepare)
    context.declare_provider_contract(provider_id={MODEL_PROVIDER!r},
        steward_plugin_id="ai.branespace.core.models", contract_id={contract!r},
        contract_digest={digest!r})
    if {summary_contract!r} and {structured!r}:
        context.declare_provider_contract(provider_id={MODEL_PROVIDER!r},
            steward_plugin_id="ai.branespace.core.models", contract_id={MODEL_INFER_CONTRACT_ID!r},
            contract_digest={MODEL_INFER_CONTRACT_DIGEST!r})
    context.declare_model_inference_authority(provider_id={MODEL_PROVIDER!r},
        provider_class="deterministic_test", data_egress_class="none", connection_type_id=None)
    if {model_options!r}:
        context.declare_model_provider_options(provider_id={MODEL_PROVIDER!r}, resolver=options)

def prepare(request, context):
    from branespace.plugin_api.model_context import (
        ModelContextFacts, native_request_bytes, prepared_native_model_request)
    return prepared_native_model_request(core_request=request.payload, native_request=request.payload,
        facts=ModelContextFacts('fixture', 32000), input_tokens=len(native_request_bytes(request.payload)),
        kind='measured', method='fixture-native')

def options(query, context):
    selected = query.requested_model_id or {MODEL_ID!r}
    return {{"schema_id": "model.provider_options.v1", "provider_id": {MODEL_PROVIDER!r},
        "capability_name": "model.infer", "options": [] if selected == "unavailable" else [
            {{"model_id": selected, "availability": "available", "resolved_target": None}}
        ]}}
""",
            encoding="utf-8",
        )

    def _adversarial_router(self, behavior):
        source = self.root / "profile.router" / "router_runtime" / "classifier.py"
        body = {
            "catch_failure": """try:
        context.invoke_bound_classifier('Synthetic classification',
        layout=(request.history_handle, request.task_handle))
    except Exception:
        pass""",
            "double": """context.invoke_bound_classifier('First classification',
        layout=(request.history_handle, request.task_handle))
    try:
        context.invoke_bound_classifier('Forbidden second classification',
        layout=(request.history_handle, request.task_handle))
    except Exception:
        pass""",
            "invalid_prompt": """try:
        context.invoke_bound_classifier('', layout=(request.history_handle, request.task_handle))
    except Exception:
        pass""",
        }[behavior]
        with source.open("a", encoding="utf-8") as stream:
            stream.write(
                "\n\ndef route_profile(request, context):\n    "
                + body
                + "\n    return {'schema_version': 1, 'outcome': 'uncertain', 'target_alias': ''}\n"
            )
