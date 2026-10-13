"""Derive exact computer policy and compare detached Profile grant facts."""

from contextlib import ExitStack, contextmanager

from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    prepare_function_tool_channel_grants,
)
from branespace.app.services.agents.tools.preparation.profile import prepare_function_tool_profile
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.computer_executions.direct.queries import (
    durable_quarantined_computer_resource_lock_ids,
)
from branespace.app.services.governance.computer_delegation_policy import (
    inspect_computer_delegation_policy,
)
from branespace.app.services.governance.connections.catalog.authority import RemoteCatalogAuthority
from branespace.app.services.governance.connections.catalog.discovery import RemoteCatalogDiscovery
from branespace.app.services.governance.remote_channels.setup import _ChannelGrantReview
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.governance.remote_channels import ChannelHostPolicy

from .reviews import ChannelSetupUnavailable, value


@contextmanager
def catalog(calls):
    with ExitStack() as resources:
        authority = RemoteCatalogAuthority(
            storage_provider=runtime_storage_provider(calls.home, calls.runtime),
            home=calls.home,
            plugin_source_roots=calls.roots,
            mounted_runtime=calls.mounted,
        )
        resources.callback(authority.close)
        discovery = RemoteCatalogDiscovery(
            authority=authority, vault=default_secret_vault_registry()
        )
        resources.callback(discovery.close)
        yield discovery


def derive_policy(calls, profile_id, revision, remote_catalog):
    profile = prepare_function_tool_profile(
        home=calls.home,
        plugin_source_roots=calls.roots,
        mounted_runtime=calls.mounted,
        preset_id=profile_id,
        expected_revision=revision,
        remote_catalog=remote_catalog,
    )
    records = calls.mounted.computer_resources.inspection_records(
        durable_quarantined_physical_resource_lock_ids=(
            durable_quarantined_computer_resource_lock_ids(
                home=calls.home,
                storage_provider=runtime_storage_provider(calls.home, calls.runtime),
            )
        )
    )
    selected = [
        item
        for item in records
        if item.execution_ready
        and item.descriptor.resource_reference == profile.computer_resource_reference
    ]
    if len(selected) != 1 or not selected[0].descriptor.shell_profiles:
        raise ChannelSetupUnavailable("channel_profile_advertised_shell_unavailable")
    # The descriptor order is the provider's declared choice order, not a path guess.
    shell = selected[0].descriptor.shell_profiles[0]
    ceiling = inspect_computer_delegation_policy(
        storage_provider=runtime_storage_provider(calls.home, calls.runtime)
    ).policy
    policy = ChannelHostPolicy(
        (
            {
                "schema_id": "computer.execute.predicate.run_delegated.v1",
                "schema_version": 1,
                "predicate_ordinal": 1,
                "approval_requirement": "per_operation",
                "predicate_kind": "advertised_shell",
                "shell_profile_id": shell.shell_profile_id,
                "executable": shell.executable,
                "executable_revision": shell.executable_revision,
                "dialect_id": shell.dialect_id,
                "arbitrary_shell_script": True,
            },
        ),
        min(16, ceiling.maximum_computer_allowance),
        min(900, ceiling.maximum_delegation_lifetime_seconds),
    )
    return policy, profile.record.document.display_name, selected[0].descriptor.display_label


@contextmanager
def prepared_grants(calls, route, surface):
    policy = route.configuration.host_policy
    if policy is None:
        raise ChannelSetupUnavailable("channel_host_policy_missing")
    review = _ChannelGrantReview(
        calls, route.configuration.route_id, command_origin="local.http", surface=surface
    )
    with (
        catalog(calls) as remote,
        prepare_function_tool_channel_grants(
            review=review,
            home=calls.home,
            plugin_source_roots=calls.roots,
            mounted_runtime=calls.mounted,
            preset_id=route.configuration.profile_id,
            expected_revision=route.configuration.profile_revision,
            predicate_count=len(policy.computer_predicates),
            computer_allowance=policy.computer_allowance,
            delegation_lifetime_seconds=policy.lifetime_seconds,
            remote_catalog=remote,
        ) as roles,
    ):
        authority = FunctionToolProfileAuthority.from_prepared_roles(roles)
        try:
            snapshot = authority.inspect()
            facts = value(snapshot)
            facts.pop("grant_requirements_snapshot_id")
            facts.pop("expires_in_seconds")
            for requirement in facts["requirements"]:
                requirement.pop("requirement_id")
            yield authority, snapshot, facts
        finally:
            authority.close()
