"""Exact application readers of the current, host-checked mounted generation."""

import ast
from pathlib import Path

# Each named reader observes the exact mounted result. A new reader in a
# sibling function or a nested function needs its own review.
OBSERVATION_OWNERS = {
    # ADR-146: inspect only required Basic participants in the same Personal mount.
    "app/services/agents/chat_onboarding/profile.py": {"chat_only_account"},
    # ADR-133/159: inspect native options from the current onboarding mount.
    "app/server/features/onboarding/composition.py": {
        "AppOnboardingReader.list_native_tool_options"
    },
    # ADR-159/160: current connection, OAuth ceremony and native-tool routing.
    "app/server/features/governance/connections/composition.py": {
        "_resolve_mounted_global_default_connection.inspect",
    },
    "app/services/governance/authorizations/ceremony/current.py": {"_read_fixed_current.execute"},
    "app/services/governance/authorizations/ceremony/writer.py": {
        "_run_discovery_attempt.execute.resolve",
    },
    "app/services/governance/connections/catalog/saved_observations.py": {
        "saved_binding_observation"
    },
    "app/services/agents/tools/authority/binding_observation.py": {
        "_BindingObservationTransfer.require_current",
    },
    "app/services/agents/tools/native/compatibility_checks.py": {"check_native_tool_compatibility"},
    "app/services/agents/tools/native/discovery.py": {"discover_native_tool_options"},
    # ADR-170/171/172: the selected channel, routing and scheduling providers.
    "app/services/governance/channel_setup/service.py": {"ChannelSetupService.catalog"},
    "app/services/governance/remote_channels/commands.py": {"_ChannelProviderCalls.__init__"},
    "app/services/agents/routing/inspection.py": {"_runtime"},
    "app/services/agents/routing/setup.py": {"_initialize.commit"},
    "app/services/agents/scheduling/planner.py": {"CalendarPlanner._runtime"},
    # ADR-154/158/175: local record storage and its publication checks.
    "app/services/extensions/domain_records/authority.py": {"core_local_record_storage"},
    "app/services/extensions/domain_records/tool_service.py": {
        "PreparedDomainRecordService.__init__",
        "PreparedDomainRecordService._capture",
    },
    # ADR-016/175: settings inspection through the mounted release's selected store.
    "app/services/extensions/management/update_setup/service.py": {
        "UpdateSetupInspection._settings"
    },
    # ADR-121: Recall, Observe and their retained model lane.
    "app/services/memory/operation_coordination/profiles/metadata.py": {"_require_host_runtime"},
    "app/services/memory/operation_invocations/observe_context_values.py": {
        "_inspect_current_participant",
    },
    "app/services/memory/operation_invocations/recall_context.py": {"_inspect_current_participant"},
    "app/services/memory/operation_invocations/observe_outcomes.py": {"_retention_inference_child"},
    "app/services/memory/operation_invocations/recall_outcomes.py": {
        "_revalidate_memory_recall_profile_lane",
    },
    # ADR-121/175: preparation and revalidation of the bound embedding operation.
    "app/services/models/embedding/bound_invocations.py": {
        "_invoke_current_model_embedding.child_current"
    },
    "app/services/models/embedding/bound_operation.py": {
        "_sealed_parent_operation_inputs.phase.inspect",
        "invoke_owned_embedding",
    },
    "app/services/models/embedding/bound_storage.py": {"revalidate_owned_embedding_inputs"},
    "app/services/models/embedding/currentness.py": {"_prepare_published_embedding_inputs"},
}


def unreviewed_host_reads(path: Path, owners: set[str]) -> list[str]:
    """Only direct calls with both host coordinates at the reviewed sites count."""
    symbol = "loading_result_for_host"
    source = path.read_text(encoding="utf-8")
    remaining = {
        number: line.count(symbol)
        for number, line in enumerate(source.splitlines(), start=1)
        if symbol in line
    }
    observed = set()

    def visit(node: ast.AST, scope: str) -> None:
        if (
            scope in owners
            and isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == symbol
            and not node.args
            and len(node.keywords) == 2
            and {key.arg for key in node.keywords} == {"app_home", "source_roots"}
        ):
            observed.add(scope)
            remaining[node.func.end_lineno] -= 1
        # A definition's decorators and default values run in its enclosing
        # scope. Only its body belongs to the reviewed reader.
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body_scope = f"{scope}.{node.name}" if scope else node.name
            for child in ast.iter_child_nodes(node):
                visit(child, body_scope if child in node.body else scope)
            return
        for child in ast.iter_child_nodes(node):
            visit(child, scope)

    visit(ast.parse(source), "")
    return [
        f"{path} references {symbol} on line {n}" for n, count in remaining.items() if count
    ] + [f"{path} has no reviewed host read in {owner}" for owner in sorted(owners - observed)]
