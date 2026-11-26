"""Content-free selected-definition evidence; no grant or dispatch authority."""

from branespace.kernel.domain.substrate.json_values import FrozenJsonArray
from branespace.kernel.domain.tools.agent.values.json_values import bounded_text, tool_value_digest
from branespace.kernel.domain.tools.agent.values.primitives import (
    AgentToolContractValidationError,
    require_digest,
)


def require_catalog_selection(selected_definitions):
    """One exact, bounded selected set, independently of catalog inventory order."""
    if type(selected_definitions) is not tuple or not 1 <= len(selected_definitions) <= 128:
        raise AgentToolContractValidationError("catalog_selection_invalid")
    names = []
    for item in selected_definitions:
        if type(item) is not tuple or len(item) != 2:
            raise AgentToolContractValidationError("catalog_selection_invalid")
        names.append(bounded_text(item[0], 255, minimum=1))
        require_digest(item[1])
    if names != sorted(set(names)):
        raise AgentToolContractValidationError("catalog_selection_invalid")
    return selected_definitions


def catalog_inventory(definitions):
    # Each definition digest already commits the remote id, name, description
    # and argument schema. Raw ids need not enter durable catalog observations.
    return sorted(item["definition_digest"] for item in definitions)


def require_catalog_inventory(fact):
    items = fact["tool_definition_digests"]
    if (
        not isinstance(items, (list, tuple, FrozenJsonArray))
        or len(items) != fact["accepted_count"]
    ):
        raise AgentToolContractValidationError("catalog_inventory_invalid")
    digests = [require_digest(item) for item in items]
    if len(digests) > 128 or digests != sorted(set(digests)):
        raise AgentToolContractValidationError("catalog_inventory_invalid")
    if require_digest(fact["tool_inventory_digest"]) != tool_value_digest(
        "agent.tool.remote_catalog_inventory.v1", items
    ):
        raise AgentToolContractValidationError("catalog_inventory_digest_mismatch")
    return tuple(digests)


def catalog_selection_matches(observation, selected_definitions, original_catalog_digest=None):
    """Compare replayed evidence. Legacy differing catalogs prove no equivalence."""
    if selected_definitions is None:
        return observation.terminal_fact["catalog_digest"] == original_catalog_digest
    selected = require_catalog_selection(selected_definitions)
    fact = observation.terminal_fact
    if fact["schema_version"] == 2:
        inventory = set(require_catalog_inventory(fact))
        return all(digest in inventory for _, digest in selected)
    return original_catalog_digest is not None and fact["catalog_digest"] == original_catalog_digest
