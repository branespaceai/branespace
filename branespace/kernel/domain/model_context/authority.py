"""Exact saved-Profile authority to retain and reduce model-facing context."""

from dataclasses import asdict, dataclass

from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.substrate.json_values import freeze_json_like

from .budgets import identifier


@dataclass(frozen=True, slots=True)
class ContextCompactionAuthorityScope:
    preset_id: str
    preset_revision: str
    provider_id: str
    provider_plugin_id: str
    provider_revision: str
    model_scope_schema_id: str
    model_scope_digest: str
    source_policy: str = "canonical_messages_and_settled_tool_exchanges.v1"
    strategy: str = "compact"

    def __post_init__(self):
        for name, value in asdict(self).items():
            identifier(value, name)
        if self.strategy not in {"compact", "recent"} or self.source_policy not in {
            "canonical_messages_and_settled_tool_exchanges.v1",
            "canonical_messages.v1",
        }:
            raise ValueError("invalid context source or strategy authority")

    @property
    def schema_id(self):
        return "context.compact.authority_scope.v1"

    @property
    def payload(self):
        return freeze_json_like(
            {
                "schema_version": 1,
                **asdict(self),
                "retention": "private_conversation_selected_database",
            }
        )

    @property
    def digest(self):
        return scoped_authority_scope_digest(self.payload)
