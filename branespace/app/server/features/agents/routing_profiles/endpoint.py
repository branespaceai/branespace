"""Authenticated Shell projection of routing Profile configuration services."""

from contextlib import contextmanager
from dataclasses import asdict

from branespace.app.services.agents.routing_profiles import errors
from branespace.app.services.agents.routing_profiles.reviews import (
    RoutingProfileReviews,
    routing_profile_readiness,
)
from branespace.app.services.agents.routing_profiles.service import RoutingProfiles
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
)
from branespace.kernel.domain.agents.presets.routing_presets import ROUTING_PROFILE_FAMILY
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
)
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.surfaces.http.features.agents.routing_profiles import contracts


class AppRoutingProfilesEndpoint:
    def __init__(
        self,
        *,
        home,
        storage_provider,
        plugin_source_roots=(),
        mounted_runtime,
        presenter_registry,
        shell_origin,
    ):
        self._profiles = RoutingProfiles(
            home=home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            storage_provider=storage_provider,
        )
        self._registry, self._origin, self._mounted = (
            presenter_registry,
            shell_origin,
            mounted_runtime,
        )
        self._reviews = RoutingProfileReviews(
            self._profiles, require_presenter=self.require_surface
        )

    def require_surface(
        self,
        *,
        authority_scope,
        shell_origin,
        presenter_session_id,
        mutation=False,
        _storage_session=None,
    ):
        with _boundary():
            if authority_scope != f"app_home:{self._profiles.home}" or (
                shell_origin != self._origin
                if mutation
                else shell_origin is not None and shell_origin != self._origin
            ):
                raise errors.RoutingProfileUnavailable("routing_surface_unavailable")
            require_correlation_id(presenter_session_id)
            if (
                self._registry.resolve_active_successor(
                    preliminary=True,
                    storage_session=_storage_session,
                    presenter_session_id=presenter_session_id,
                    shell_origin=self._origin,
                    actor_id="local.node.operator",
                    authority_scope=authority_scope,
                    host_generation_id=self._mounted.computer_resources.host_generation_id,
                )
                is None
            ):
                raise errors.RoutingProfileUnavailable("routing_surface_unavailable")

    def get(self, *, profile_id, **surface):
        self.require_surface(**surface)
        with _boundary():
            return _profile(self._profiles.get(profile_id))

    def list_profiles(self, *, limit=50, after_profile_id=None, **surface):
        self.require_surface(**surface)
        with _boundary():
            records, after = self._profiles.list(limit=limit, after_profile_id=after_profile_id)
            return dict(
                profiles=[_profile(record) for record in records],
                limit=limit,
                returned_count=len(records),
                next_after_profile_id=after,
            )

    def choices(self, **surface):
        self.require_surface(**surface)
        with _boundary():
            bindings, destinations = self._profiles.choices()
            routers = []
            for binding in bindings:
                child = binding.classifier
                routers.append(
                    dict(
                        router_provider_id=binding.provider_id,
                        router_plugin_id=binding.plugin_id,
                        display_name=binding.display_name,
                        router_manifest_digest=binding.manifest_digest,
                        router_runtime_artifact_revision=binding.runtime_artifact_revision,
                        router_settings_revision=binding.settings_revision,
                        classifier=None
                        if child is None
                        else dict(
                            provider_id=child.provider_id,
                            provider_plugin_id=child.provider_plugin_id,
                            model_id=child.model_id,
                            data_egress_class=child.authority_scope.payload["data_egress"]["class"],
                        ),
                    )
                )
            from branespace.app.services.models.context.provider import compaction_binding

            compactors = []
            if bindings:
                runtime = bindings[0].runtime
                for provider in runtime.active_capabilities.descriptors_for("context.compact"):
                    try:
                        compaction_binding(
                            runtime, provider.provider_id, provider.provider_plugin_id
                        )
                    except ValueError:
                        continue
                    compactors.append(
                        dict(
                            provider_id=provider.provider_id,
                            provider_plugin_id=provider.provider_plugin_id,
                        )
                    )
            return dict(
                compaction_providers=compactors,
                routers=routers,
                destinations=[
                    dict(
                        family=family,
                        preset_id=record.preset_id,
                        preset_revision=record.revision,
                        display_name=record.document.display_name,
                        model_id=record.document.model_id,
                    )
                    for family, record in destinations
                ],
            )

    def mutate(self, *, authority_scope, shell_origin, presenter_session_id, **values):
        self.require_surface(
            authority_scope=authority_scope,
            shell_origin=shell_origin,
            presenter_session_id=presenter_session_id,
            mutation=True,
        )
        with _boundary():
            record, changed = self._profiles.mutate(command_origin="local.http", **values)
            return dict(profile=_profile(record), changed=changed)

    def availability(self, *, profile_id, expected_revision, **surface):
        self.require_surface(**surface)
        with _boundary():
            record = self._profiles.get(profile_id)
            if record.status.value != "active" or record.revision != expected_revision:
                raise errors.RoutingProfileConflict("routing_profile_revision_changed")
            state, changed = routing_profile_readiness(self._profiles, record)
            self.require_surface(**surface)
            result = dict(profile_id=profile_id, revision=record.revision, state=state)
            if changed:
                result["affected_destinations"] = [item.display_name for item in changed]
                result["repair_plugin_ids"] = sorted({item.repair_plugin_id for item in changed})
            return result

    def review(self, *, profile_id, expected_revision, **surface):
        with _boundary():
            review = self._reviews.inspect(
                profile_id=profile_id, expected_revision=expected_revision, **surface
            )
            requirements = []
            for (role, request, destination, egress), (record, revision), (
                owner_id,
                owner_name,
            ) in zip(review.requests, review.states, review.request_profiles, strict=True):
                requirements.append(
                    dict(
                        role=role,
                        profile_id=owner_id,
                        profile_display_name=owner_name,
                        **asdict(request.grant),
                        grant_status="missing" if record is None else record.status.value,
                        grant_revision=revision,
                        destination=destination,
                        data_egress_class=egress,
                    )
                )
            destinations = []
            for position, destination in enumerate(review.destinations, start=1):
                candidate = destination.candidate
                destinations.append(
                    dict(
                        alias=candidate.alias,
                        family=candidate.family,
                        preset_id=candidate.preset_id,
                        preset_revision=candidate.preset_revision,
                        display_name=destination.display_name or f"Destination {position}",
                        state="unavailable" if destination.reason else "current",
                        reason=destination.reason,
                        permission_review_path=(
                            "/api/v1/agent-run-composition-presets/"
                            if candidate.family == AGENT_RUN_COMPOSITION_PRESET_FAMILY
                            else "/api/v1/agent-run-sequential-composition-presets/"
                            if candidate.family == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5
                            else "/api/v1/agent-run-sequential-function-tool-composition-presets/"
                        )
                        + candidate.preset_id,
                    )
                )
            return dict(
                profile=_profile(review.record),
                review_id=review.review_id,
                expires_in_seconds=60,
                requirements=requirements,
                destinations=destinations,
            )

    def authorize(self, *, profile_id, expected_revision, **values):
        with _boundary():
            duplicate = self._reviews.authorize(
                profile_id=profile_id, expected_revision=expected_revision, **values
            )
            return dict(
                profile_id=profile_id,
                revision=expected_revision,
                authorized=True,
                duplicate=duplicate,
            )

    def close(self):
        self._reviews.close()


def _profile(record):
    return dict(
        family=ROUTING_PROFILE_FAMILY,
        profile_id=record.profile_id,
        revision=record.revision,
        status=record.status.value,
        **record.document.payload,
        created_at=record.created_at,
        updated_at=record.updated_at,
        deleted_at=record.deleted_at,
    )


@contextmanager
def _boundary():
    try:
        yield
    except contracts.RoutingProfileUnavailable:
        raise
    except errors.RoutingProfileNotFound:
        raise contracts.RoutingProfileNotFound from None
    except errors.RoutingProfileConflict as exc:
        code = exc.args[0] if len(exc.args) == 1 else None
        raise contracts.RoutingProfileRejected(code) from None
    except ValueError, TypeError:
        raise contracts.RoutingProfileRejected from None
    except errors.RoutingProfileOutcomeUnknown, TransactionOutcomeUnknownError:
        raise contracts.RoutingProfileOutcomeUnknown from None
    except Exception:
        raise contracts.RoutingProfileUnavailable from None
