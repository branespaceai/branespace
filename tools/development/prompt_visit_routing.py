"""Disposable real router composition for the prompt visit rehearsal."""

import asyncio
import shutil
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from tests.integration.agents.routing.runtime_fixture import (
    MODEL_ID,
    MODEL_PLUGIN,
    MODEL_PROVIDER,
    ROUTER_PLUGIN,
    ROUTER_PROVIDER,
    ROUTER_SOURCE,
    RuntimeFixture,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin


def install_router(harness):
    """Install the real router beside the fixture's existing destination roles."""
    from branespace.app.services.extensions.management.settings.commands import (
        replace_plugin_settings,
    )

    shutil.copytree(ROUTER_SOURCE, harness.root / "profile.router")
    generated = SimpleNamespace(
        root=harness.root,
        control=harness.home / "router-control.json",
        calls=harness.home / "router-calls.jsonl",
    )
    RuntimeFixture.configure(generated, alias="agent")
    RuntimeFixture._write_model(generated, True)
    for plugin in (MODEL_PLUGIN, ROUTER_PLUGIN):
        install_enable_activate_plugin(harness.home, plugin, harness.root)
    replace_plugin_settings(
        home=harness.home,
        plugin_source_roots=(harness.root,),
        plugin_id=ROUTER_PLUGIN,
        settings={
            "classifier_model": {"provider_id": MODEL_PROVIDER, "model_id": MODEL_ID},
            "routing_guidance": "Select the sole complete-task candidate.",
        },
        expected_revision=None,
        command_origin="local.cli",
        storage_provider=harness.mounted.loading_result._publication_metadata.storage_provider,
    )
    asyncio.run(harness.mounted.stop())
    harness.mounted = mount_plugin_runtime(
        home=harness.home,
        source_roots=(harness.root,),
        loading_result=load_plugin_runtime_providers(
            home=harness.home, plugin_source_roots=(harness.root,)
        ),
    )


def routing_submitter(fixture):
    """Submit through ASGI; retain ordinary routing, authority and target acceptance."""
    from branespace.app.server.features.agents.agent_sessions.routing import (
        AppRoutingSessionEndpoint,
    )
    from branespace.app.services.agents.routing_profiles.reviews import RoutingProfileReviews
    from branespace.app.services.agents.routing_profiles.service import RoutingProfiles
    from branespace.app.services.agents.sessions.personal.storage import (
        select_personal_execution_storage,
    )
    from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileCandidate
    from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
        sequential_preset_family,
    )
    from branespace.surfaces.http.features.agents.agent_sessions.schemas import (
        AgentSessionTurnSubmissionResponse,
    )
    from tests.integration.models.context.test_basic_runtime import COMPACTOR

    services = fixture.client.app.state.services
    tools = services.function_tool_web_endpoint
    mounted = fixture.f.roles.profile.mounted_runtime
    profiles = RoutingProfiles(
        home=fixture.h.home,
        storage_provider=mounted.loading_result._publication_metadata.storage_provider,
        plugin_source_roots=fixture.f.roles.profile.source_roots,
        mounted_runtime=mounted,
    )
    target = fixture.f.roles.profile.record
    profile, _ = profiles.mutate(
        operation="create",
        command_origin="local.cli",
        idempotency_key=str(uuid4()),
        display_name="Disposable visit router",
        router_provider_id=ROUTER_PROVIDER,
        candidates=(
            RoutingProfileCandidate(
                "agent",
                sequential_preset_family(target.document),
                target.preset_id,
                target.revision,
                "Complete the supplied task.",
            ),
        ),
        fallback_alias="agent",
        context_strategy="compact",
        recent_context_tokens=20000,
        compaction_provider_id=COMPACTOR + ".default",
        compaction_provider_plugin_id=COMPACTOR,
    )
    reviews = RoutingProfileReviews(
        profiles, require_presenter=lambda mutation, **surface: tools.require_surface(**surface)
    )
    fixture.addCleanup(reviews.close)
    review = reviews.inspect(
        profile_id=profile.profile_id, expected_revision=profile.revision, **fixture.surface
    )
    reviews.authorize(
        profile_id=profile.profile_id,
        expected_revision=profile.revision,
        review_id=review.review_id,
        idempotency_key=str(uuid4()),
        **fixture.surface,
    )
    execution = select_personal_execution_storage(fixture.h.home, profiles.storage_provider)
    fixture.addCleanup(execution.close)
    routing = AppRoutingSessionEndpoint(
        app_home=fixture.h.home,
        plugin_source_roots=fixture.f.roles.profile.source_roots,
        mounted_runtime=mounted,
        session_endpoint=services.agent_session_endpoint,
        function_tool_endpoint=tools,
        remote_catalog=fixture.f.f.f.catalog,
        execution=execution,
    )
    fixture.addCleanup(routing.close)
    fixture.client.app.state.services = replace(services, routing_submission_endpoint=routing)

    def submit(*, text_blocks, idempotency_key):
        headers = fixture.endpoint.headers(
            dict(fixture.surface, idempotency_key=idempotency_key), mutation=True
        )
        path = f"/api/v1/agent-sessions/{fixture.f.f.session_id}/routing-turns"
        accepted = fixture.client.post(
            path,
            headers=headers,
            json=dict(
                router_profile_id=profile.profile_id,
                expected_revision=profile.revision,
                goal=[{"type": "text", "text": value} for value in text_blocks],
                computer_allowance=1,
                delegation_lifetime_seconds=600,
            ),
        )
        fixture.assertEqual(accepted.status_code, 202, accepted.text)
        # Wait for the owner instead of adding a synthetic high-frequency poller.
        with routing._lock:
            owners = tuple(routing._owners.values())
        for _, thread, _ in owners:
            thread.join(30)
            fixture.assertFalse(thread.is_alive(), "Disposable routing did not settle")
        response = fixture.client.get(path + "/submission", headers=headers)
        fixture.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        fixture.assertEqual(result["state"], "submitted", result)
        return AgentSessionTurnSubmissionResponse.model_validate(result["submission"])

    return submit
