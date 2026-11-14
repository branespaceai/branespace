"""Install synthetic scenario inputs on the original fixed business-history seed.

Existing integration fixtures generate provider source only. Their empty home,
Jobs, grants and conversations are never transplanted into the measured home.
All selection and grants below use the ordinary application owners before the
complete fixed snapshot is captured. Nothing here opens a user's home.
"""

import asyncio
import json
import shutil
from contextlib import ExitStack
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as preparation,
)
from tests.integration.agents.function_tool_preparation.submissions.test_web_controls import (
    FunctionToolWebHttpWorkerTests,
)
from tests.integration.agents.routing.runtime_fixture import (
    MODEL_ID as ROUTER_MODEL,
)
from tests.integration.agents.routing.runtime_fixture import (
    MODEL_PLUGIN as ROUTER_MODEL_PLUGIN,
)
from tests.integration.agents.routing.runtime_fixture import (
    MODEL_PROVIDER as ROUTER_MODEL_PROVIDER,
)
from tests.integration.agents.routing.runtime_fixture import (
    ROUTER_PLUGIN,
    ROUTER_PROVIDER,
)
from tests.integration.models.context.test_basic_runtime import COMPACTOR
from tests.support.plugins.lifecycle import install_enable_activate_plugin


def _handler(work, path):
    return f"""def handle(request, context):
    import http.client
    import json
    from pathlib import Path
    if context.model_request_prepared:
        context.consume_prepared_model_request(request.payload)
    port = json.loads(Path({str(work / "transport.json")!r}).read_text())["port"]
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        body = json.dumps(dict(request.payload),
            default=lambda value: dict(value) if hasattr(value, "items") else list(value))
        connection.request("POST", {path!r}, body, {{"Content-Type": "application/json"}})
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError("Synthetic provider rejected the request")
        return json.loads(response.read())
    finally:
        connection.close()

"""


def _sources(work, *, role_set):
    """Copy inert generated source, then stage it under its final fixed paths."""
    from branespace.kernel.services.extensions.plugins.activation_current import (
        ACTIVATION_EVENT_TYPES,
    )
    from tests.integration.agents.function_tools.profiles.test_tool_options import MODEL_PLUGIN
    from tools.development.prompt_visit_routing import install_router

    fixture = FunctionToolWebHttpWorkerTests()
    original = preparation.FunctionToolProfilePreparationTests.harness

    def generated(owner, **options):
        if role_set == "full":
            options["native"] = True
        harness = original(owner, **options)
        install_router(harness)
        return harness

    try:
        with patch.object(preparation.FunctionToolProfilePreparationTests, "harness", generated):
            fixture.setUp(tool_names=("metadata",), with_memory=role_set == "full")
        harness = fixture.h
        if role_set == "full":
            # This inert fixture availability flag is read by native options;
            # it is not a home, grant, history or runtime-generated output.
            availability = work / harness.native_control.relative_to(harness.directory)
            availability.parent.mkdir(parents=True, exist_ok=True)
            availability.write_bytes(harness.native_control.read_bytes())
        plugins = work / "plugins"
        existing = {json.loads(p.read_text())["id"] for p in plugins.glob("*/plugin.json")}
        for source in harness.root.iterdir():
            if not source.is_dir() or not (source / "plugin.json").exists():
                continue
            plugin_id = json.loads((source / "plugin.json").read_text())["id"]
            if plugin_id in existing:
                continue
            destination = plugins / source.name
            shutil.copytree(source, destination, ignore=shutil.ignore_patterns("__pycache__"))
            for code in destination.rglob("*.py"):
                text = code.read_text().replace(str(harness.directory), str(work))
                text = text.replace(str(harness.control), str(work / "tool-model.json"))
                if (
                    plugin_id in (MODEL_PLUGIN, ROUTER_MODEL_PLUGIN)
                    and "def handle(request, context):" in text
                ):
                    start = text.index("def handle(request, context):")
                    following = text.index("\ndef ", start + 4)
                    path = "/tools" if plugin_id == MODEL_PLUGIN else "/route"
                    text = text[:start] + _handler(work, path) + text[following:]
                    text = text.replace(
                        'data_egress_class="none"', 'data_egress_class="local_network"'
                    )
                    for limit in (4000, 32000):
                        text = text.replace(
                            f"ModelContextFacts('fixture', {limit})",
                            "ModelContextFacts('fixture', 65536)",
                        )
                code.write_text(text)
        # The Memory fixture reactivates its worker after adding new required
        # contracts. Install each final source at its last activation position,
        # after those providers, rather than its earlier no-Memory position.
        activations = harness.events.list_events_by_type(
            event_types=tuple(ACTIVATION_EVENT_TYPES)
        )
        order = tuple(reversed(tuple(
            dict.fromkeys(
                event.payload["plugin_id"]
                for event in reversed(activations)
            )
        )))
        return fixture.f.roles.profile.record.document, tuple(
            identity for identity in order if identity not in existing
        )
    finally:
        fixture.doCleanups()


def prepare(work, *, role_set="tools"):
    from branespace.app.services.extensions.management.settings.commands import (
        replace_plugin_settings,
    )

    work = Path(work)
    if role_set not in {"tools", "full"}:
        raise ValueError("Unknown fixed Profile role set.")
    metadata = json.loads((work / "case.json").read_text())
    if "scenarios" in metadata:
        if metadata["scenarios"].get("role_set", "tools") != role_set:
            raise ValueError("Fixed Profile roles differ from the requested recipe.")
        return metadata
    home, root = work / metadata["home"], work / "plugins"
    # The original Basic seed predates hosted namespace admission. Pin its
    # unchanged synthetic worker through ordinary lifecycle commands; retain
    # every historical Job/event and renew only this fixture's current grants.
    path = root / "history_agent/plugin.json"
    manifest = json.loads(path.read_text())
    manifest["runtime_artifacts"] = ["history_agent_runtime.py"]
    manifest["version"] = "0.2.0"
    path.write_text(json.dumps(manifest) + "\n")
    install_enable_activate_plugin(home, manifest["id"], root, require_activated=True)
    document, plugins = _sources(work, role_set=role_set)
    manifests = {
        value["id"]: value
        for path in root.glob("*/plugin.json")
        for value in (json.loads(path.read_text()),)
    }
    for identity in plugins:
        install_enable_activate_plugin(
            home, identity, root, require_activated=bool(manifests[identity]["entrypoints"])
        )
    from branespace.app.runtime.storage.selection import select_core_storage

    with select_core_storage(home) as selected:
        replace_plugin_settings(
            home=home,
            storage_provider=selected.conversation_storage(),
            plugin_source_roots=(root,),
            plugin_id=ROUTER_PLUGIN,
            settings={
                "classifier_model": {
                    "provider_id": ROUTER_MODEL_PROVIDER,
                    "model_id": ROUTER_MODEL,
                },
                "routing_guidance": "Select the sole complete-task candidate.",
            },
            expected_revision=None,
            command_origin="local.cli",
        )
        if role_set == "full":
            from tests.integration.agents.function_tool_preparation.coordinators import test_memory

            replace_plugin_settings(
                home=home, storage_provider=selected.conversation_storage(),
                plugin_source_roots=(root,), plugin_id=test_memory.memory.PROVIDER_ONE_PLUGIN_ID,
                expected_revision=None, command_origin="local.cli",
                settings={
                    "retention_target": {
                        "provider_id": test_memory.dependencies.MODEL_INFER_PROVIDER_ID,
                        "model_id": test_memory.dependencies.RETENTION_MODEL_ID,
                    },
                    "embedding_target": {
                        "provider_id": test_memory.dependencies.MODEL_EMBED_PROVIDER_ID,
                        "model_id": test_memory.dependencies.MODEL_ID,
                    },
                },
            )
    with ExitStack() as stack:
        mounted = mount_plugin_runtime(
            home=home,
            source_roots=(root,),
            loading_result=load_plugin_runtime_providers(home=home, plugin_source_roots=(root,)),
        )
        stack.callback(lambda: asyncio.run(mounted.stop()))
        provider = mounted.loading_result._publication_metadata.storage_provider
        if role_set == "full":
            test_memory._seed_memory_generation(
                SimpleNamespace(home=home, root=root), mounted.loading_result, storage_provider=provider,
            )
        _grant_basic(home, root, metadata, mounted.loading_result, provider)
        catalog, authority = _catalog(stack, home, root, mounted)
        bindings, remote_query, observed = _bindings(stack, home, root, mounted, catalog, authority, document)
        resources = mounted.computer_resources.inspection_records(
            durable_quarantined_physical_resource_lock_ids=()
        )
        if len(resources) != 1:
            raise RuntimeError("Fixed tool fixture requires exactly one synthetic computer.")
        selection = mounted.computer_resources.resolve_current_selection_id_for_resource_reference(
            resource_reference=resources[0].descriptor.resource_reference,
            durable_quarantined_physical_resource_lock_ids=(),
        )
        document = replace(
            document, function_tool_bindings=bindings, computer_selection_id=selection
        )
        record = _save_profile(provider, document)
        features = dict(
            memory_mode=record.document.memory_mode.value,
            web_enabled=record.document.web_search_provider_id is not None,
            image_enabled=record.document.image_generation_provider_id is not None,
        )
        expected = dict(memory_mode="bound" if role_set == "full" else "disabled",
                        web_enabled=role_set == "full", image_enabled=role_set == "full")
        if features != expected:
            raise RuntimeError("Fixed Profile does not contain its requested roles.")
        metadata["scenarios"] = dict(
            role_set=role_set,
            profile_features=features,
            tool_preset_id=record.preset_id,
            tool_revision=record.revision,
            tool_alias=bindings.bindings[0].definition.payload["tool_alias"],
            remote_catalog_query=remote_query,
        )
        _grant_profiles(stack, work, metadata, mounted, catalog)
        _seed_expired_catalog(provider, observed)
    (work / "case.json").write_text(json.dumps(metadata, indent=2) + "\n")
    return metadata


def _grant_basic(home, root, metadata, runtime, provider):
    from branespace.app.server.features.agents.agent_runs.composition import (
        AppAgentRunModelAuthorityEndpoint,
    )
    from tests.support.plugins.lifecycle import (
        AGENT_PLUGIN_ID,
        AGENT_PROVIDER_ID,
        MODEL_ID,
        MODEL_PLUGIN_ID,
        MODEL_PROVIDER_ID,
    )

    authority = AppAgentRunModelAuthorityEndpoint(
        app_home=home,
        plugin_source_roots=(root,),
        runtime_snapshot=runtime,
        storage_provider=provider,
    )
    selection = dict(
        agent_provider_id=AGENT_PROVIDER_ID,
        expected_agent_provider_plugin_id=AGENT_PLUGIN_ID,
        model_provider_id=MODEL_PROVIDER_ID,
        expected_model_provider_plugin_id=MODEL_PLUGIN_ID,
        model_id=MODEL_ID,
        execution_profile="agent.run.single_move.conversation_history.model_only.v1",
        preset_id=metadata["preset_id"],
        expected_preset_revision=metadata["preset_revision"],
    )
    review = authority.inspect(**selection)
    digest = next(
        item.authority_scope_digest
        for item in review.required_grants
        if item.kind == "context_compaction"
    )
    if not authority.grant(**selection, expected_compaction_scope_digest=digest).conjunction_active:
        raise RuntimeError("Pinned synthetic Basic authority was not granted.")


def _catalog(stack, home, root, mounted):
    from branespace.app.services.governance.connections.catalog.authority import (
        RemoteCatalogAuthority,
    )
    from branespace.app.services.governance.connections.catalog.discovery import (
        RemoteCatalogDiscovery,
    )

    authority = RemoteCatalogAuthority(
        home=home,
        plugin_source_roots=(root,),
        mounted_runtime=mounted,
        storage_provider=mounted.loading_result._publication_metadata.storage_provider,
    )
    stack.callback(authority.close)
    catalog = RemoteCatalogDiscovery(authority=authority)
    stack.callback(catalog.close)
    return catalog, authority


def _bindings(stack, home, root, mounted, catalog, authority, document):
    from branespace.app.services.agents.tools.preparation.options import FunctionToolOptionsCatalog
    from branespace.app.services.governance.connections import create_connection
    from tests.integration.agents.function_tool_preparation.profiles.test_remote_preparation import (
        catalog_grant_command,
    )
    from tests.support.extensions.mcp_gateway import (
        fault_server,
        reply,
        save_client_selection,
        tool,
    )

    connection = create_connection(
        home=home,
        plugin_source_roots=(root,),
        storage_provider=mounted.loading_result._publication_metadata.storage_provider,
        connection_type_id="ai.branespace.integration.mcp.public",
        display_name="Fixed synthetic MCP",
        settings={"endpoint": "https://mcp.example/endpoint"},
        secret_refs={},
        command_origin="local.cli",
        actor_id="local.node.operator",
    )
    query = dict(
        source_id="ai.branespace.integration.mcp.source.public",
        connection_id=connection.connection_id,
    )
    save_client_selection(authority, query=query, options=authority.client_options(**query))
    inspection = authority.inspect_saved(**query)
    catalog_grant_command(
        authority, action="authorize", authority_requirement_id=inspection.authority_requirement_id
    )
    with fault_server(
        gateway_http(mounted), lambda body, _: reply(body, {"tools": [tool("metadata")]})
    ):
        observed = catalog.discover(
            authority_requirement_id=inspection.authority_requirement_id, command_origin="local.cli"
        )
    if observed.status != "observed":
        raise RuntimeError("Synthetic MCP catalog was not observed.")
    options = FunctionToolOptionsCatalog(
        home=home, plugin_source_roots=(root,), mounted_runtime=mounted, remote_catalog=catalog
    )
    stack.callback(options.close)
    query = dict(
        model_provider_id=document.model_provider_id,
        model_id=document.model_id,
        model_contract_id="model.infer.tools.v1",
    )
    snapshot = options.issue(**query, remote_catalog_operation_ids=(observed.operation_id,))
    bindings = options.resolve(
        **query,
        tool_options_snapshot_id=snapshot.tool_options_snapshot_id,
        binding_ids=[
            item.binding_id for item in snapshot.options if item.source_class == "remote_mcp"
        ],
    )
    return bindings, dict(source_id="ai.branespace.integration.mcp.source.public",
                          connection_id=connection.connection_id), observed


def _seed_expired_catalog(provider, observed):
    """Write valid synthetic expired history once, before the byte snapshot.

    The ordinary storage writers validate every transition. Neither a runtime
    clock nor a measured production function is replaced. Fresh runs perform
    ordinary discovery; restored runs exercise Send-time refresh themselves.
    """
    from branespace.kernel.domain.tools.remote.operations import CatalogOperationRecord

    with provider.session() as storage, storage.transaction() as scope:
        store = storage.catalog_operations
        original = store.get(observed.operation_id)
        issued = original.record.payload["issued_at_epoch_ms"] - 600_000
        record = CatalogOperationRecord({**original.record.payload,
            "operation_id": str(uuid4()), "nonce": str(uuid4()),
            "issued_at_epoch_ms": issued, "deadline_epoch_ms": issued + 60_000})
        reserved = store.reserve(scope=scope, record=record)
        dispatched = store.mark_dispatch_started(
            scope=scope, expected=reserved, dispatched_at_epoch_ms=issued + 1)
        store.observe(scope=scope, expected=dispatched, response=observed.response,
            observed_at_epoch_ms=issued + 2,
            response_admission_digest=original.terminal_fact["response_admission_digest"])


def gateway_http(mounted):
    handler = next(
        item.handler
        for item in mounted.loading_result.provider_handlers
        if item.capability_name == "mcp.catalog.read"
    )
    return handler.__wrapped__.__globals__["http"]


def _save_profile(provider, document):
    from branespace.kernel.services.composition_presets.sequential_agent_run import (
        SequentialAgentRunCompositionPresetService,
    )

    with provider.session() as session:
        service = SequentialAgentRunCompositionPresetService(
            presets=session.agent_profile_presets,
            events=session.events,
            transactions=session.transactions,
            revision_use=session.sequential_revision_use,
        )
        return service.create(
            preset_id="preset_" + uuid4().hex,
            document=document,
            timestamp=datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            command_origin="local.cli",
            actor_id="local.node.operator",
        ).record


def _grant_profiles(stack, work, metadata, mounted, catalog):
    from branespace.app.services.agents.routing_profiles.reviews import RoutingProfileReviews
    from branespace.app.services.agents.routing_profiles.service import RoutingProfiles
    from branespace.app.services.agents.sequential_presets.function_tool_authority import (
        FunctionToolProfileAuthority,
    )
    from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
        prepare_function_tool_web_roles,
    )
    from branespace.kernel.domain.agents.presets.composition_presets import (
        AGENT_RUN_COMPOSITION_PRESET_FAMILY,
    )
    from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileCandidate
    from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
        sequential_preset_family,
    )

    from .hosted import compose

    fixture = stack.enter_context(compose(work, metadata, mounted=mounted, catalog=catalog))
    roles = stack.enter_context(
        prepare_function_tool_web_roles(
            home=fixture.home,
            plugin_source_roots=(work / "plugins",),
            mounted_runtime=mounted,
            preset_id=metadata["scenarios"]["tool_preset_id"],
            expected_revision=metadata["scenarios"]["tool_revision"],
            remote_catalog=catalog,
            verified_authority_scope=fixture.surface["authority_scope"],
            shell_origin=fixture.surface["shell_origin"],
            presenter_registry=fixture.registry,
            presenter_session_id=fixture.surface["presenter_session_id"],
            predicate_count=1,
            computer_allowance=1,
            delegation_lifetime_seconds=600,
        )
    )
    grants = FunctionToolProfileAuthority(
        profile=roles.profile, computer=roles.computer, memory=roles.memory
    )
    stack.callback(grants.close)
    review = grants.inspect()
    grants.authorize_all(
        grant_requirements_snapshot_id=review.grant_requirements_snapshot_id,
        expected_preset_revision=review.preset_revision,
        idempotency_key=str(uuid4()),
        command_origin="local.http",
    )
    profiles = RoutingProfiles(
        home=fixture.home,
        storage_provider=fixture.provider,
        plugin_source_roots=(work / "plugins",),
        mounted_runtime=mounted,
    )
    reviews = RoutingProfileReviews(
        profiles,
        require_presenter=lambda mutation, **surface: fixture.tools.require_surface(**surface),
    )
    stack.callback(reviews.close)
    for scenario, family, identity, revision in (
        (
            "routed_plain",
            AGENT_RUN_COMPOSITION_PRESET_FAMILY,
            metadata["preset_id"],
            metadata["preset_revision"],
        ),
        (
            "routed_mcp",
            sequential_preset_family(roles.profile.record.document),
            roles.profile.record.preset_id,
            roles.profile.record.revision,
        ),
    ):
        record, _ = profiles.mutate(
            operation="create",
            command_origin="local.cli",
            idempotency_key=str(uuid4()),
            display_name="Fixed " + scenario,
            router_provider_id=ROUTER_PROVIDER,
            candidates=(
                RoutingProfileCandidate("agent", family, identity, revision, "Complete the task."),
            ),
            fallback_alias="agent",
            context_strategy="compact",
            recent_context_tokens=20000,
            compaction_provider_id=COMPACTOR + ".default",
            compaction_provider_plugin_id=COMPACTOR,
        )
        inspected = reviews.inspect(
            profile_id=record.profile_id, expected_revision=record.revision, **fixture.surface
        )
        reviews.authorize(
            profile_id=record.profile_id,
            expected_revision=record.revision,
            review_id=inspected.review_id,
            idempotency_key=str(uuid4()),
            **fixture.surface,
        )
        metadata["scenarios"][scenario] = dict(
            profile_id=record.profile_id, revision=record.revision
        )
