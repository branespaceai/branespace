"""Prepare model-facing schemas for one verified workspace release on demand."""

from dataclasses import dataclass

from branespace.app.services.extensions.views.catalog import (
    PluginViewCatalogUnavailable,
    _activated_manifest_for_view,
    resolve_activated_plugin_view_type,
)
from branespace.kernel.domain.capabilities.contract_manifests import capability_contract_digest
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.declarations.definitions import AgentToolDefinition


@dataclass(frozen=True, slots=True, repr=False)
class AppDocumentTool:
    """The selected capability's schema and identity. Preparing it grants no access."""

    operation: str
    contract_id: str
    contract_digest: str
    description: str
    request: AgentToolArgumentsSchema
    response: AgentToolArgumentsSchema

    def accepts_arguments(self, encoded: str) -> bool:
        try:
            self.request.parse_arguments(encoded)
        except (TypeError, ValueError):
            return False
        return True

    def model_definition(self, alias: str) -> AgentToolDefinition:
        return AgentToolDefinition.create(
            tool_alias=alias,
            public_name=f"app.{self.operation}",
            public_description=self.description,
            arguments_schema=self.request,
        )


def prepare_app_document_tools(*, app_home, plugin_source_roots, storage_provider, coordinate):
    """Resolve app-owned contracts using the same active release that supplied the view bytes."""
    sources = tuple(plugin_source_roots)
    storage = dict(
        app_home=app_home, plugin_source_roots=sources, storage_provider=storage_provider
    )
    view = resolve_activated_plugin_view_type(**storage, **coordinate)
    if view.bridge_version != 6 or view.agent_access is None:
        raise PluginViewCatalogUnavailable("This workspace does not declare live document tools.")
    plugin = _activated_manifest_for_view(**storage, view=view)
    packages = {item.contract_id: item for item in plugin.manifest.capabilities.contracts}
    tools = []
    for operation, identity in view.agent_access.manifest_value().items():
        package = packages[identity]
        tools.append(
            AppDocumentTool(
                operation=operation,
                contract_id=identity,
                contract_digest=capability_contract_digest(
                    steward_plugin_id=plugin.plugin_id, package=package
                ),
                description=package.semantic_profile.document,
                request=AgentToolArgumentsSchema(package.request_schema.schema),
                response=AgentToolArgumentsSchema(package.response_schema.schema),
            )
        )
    if resolve_activated_plugin_view_type(**storage, **coordinate) != view:
        raise PluginViewCatalogUnavailable("The workspace changed during tool preparation.")
    return tuple(tools)
