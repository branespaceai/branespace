"""Run-local correlation for existing callback results, without effect authority."""

from collections.abc import Mapping
from threading import get_ident
from uuid import uuid4

from branespace.app.services.agents.tools.unified_execution.diagnostics import (
    report_proposal_rejection,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.models.model_inference_tools import (
    UnifiedOperationArgumentsSchema,
    unified_tool_definition_set_digest,
    validate_unified_tool_definitions,
    validate_unified_tool_exchange,
)
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    parse_bounded_json,
)
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    ImageGenerationContractValidationError,
    ImageGenerationRequest,
)

IPC_OPERATIONS = {
    "computer_execution": "computer.execute",
    "image_generation": "image.generate",
    "web_search": "web.search",
    "computer_artifact_acquisition": "computer.acquire_artifact",
    "skill_read": "skill.read",
}
_MOVE_TYPES = {
    "computer.execute": "agent.run.computer_execution.v1",
    "image.generate": "agent.run.image_generation.v1",
    "web.search": "agent.run.web_search.v1",
    "computer.acquire_artifact": "agent.run.computer_artifact_acquisition.v1",
}


def operation_arguments(operation, payload):
    if operation in {"computer_execution", "computer_artifact_acquisition"}:
        if not isinstance(payload, Mapping) or set(payload) != {"request"}:
            raise ValueError("bound_operation_arguments_invalid")
        return payload["request"]
    return payload


class RunOperationCustody:
    """Only the owning host can add settled callback data to the model exchange.

    The catalogue commits the full admitted Run binding, including native role
    bindings. Model egress still rechecks that binding through the existing
    currentness owner. This object neither creates Moves nor grants permissions.
    """

    def __init__(
        self,
        *,
        saved_bindings,
        run_binding_digest,
        operations,
        image_model_id=None,
        app_definitions=(),
    ):
        self._thread = get_ident()
        self._closed = False
        self._entries = []
        self._document_read_ids = set()
        self._pending = None
        self._staged = None
        self._image_model_id = image_model_id
        self._operations = {
            definition["tool_alias"]: (operation, definition)
            for operation, definition in operations
        }
        if any(operation == "image.generate" for operation, _ in operations) and (
            type(image_model_id) is not str or not image_model_id
        ):
            raise ValueError("bound_image_model_unavailable")
        definitions = [item.definition.payload for item in saved_bindings.bindings]
        definitions.extend(app_definitions)
        definitions.extend(definition for _, definition in operations)
        # Aliases are presentation identities; never infer a provider from one.
        definitions.sort(key=lambda value: value["tool_alias"])
        self.definitions = validate_unified_tool_definitions(definitions)
        self.digest = unified_tool_definition_set_digest(
            saved_bindings.digest, run_binding_digest, self.definitions
        )

    def _check(self):
        if self._closed or get_ident() != self._thread:
            raise ValueError("bound_operation_custody_unavailable")

    def contains(self, alias):
        self._check()
        return alias in self._operations

    def admit(self, *, proposal, source_model_move_id, selected_entry_count):
        stage = "admission_state"
        try:
            self._check()
            if self._pending is not None or self._staged is not None:
                raise ValueError("bound_operation_pending")
            require_correlation_id(source_model_move_id)
            operation, definition = self._operations[proposal.tool_alias]
            stage = "catalogue_schema"
            schema = UnifiedOperationArgumentsSchema(
                parse_bounded_json(
                    definition["arguments_schema_canonical_json"],
                    maximum_bytes=16384,
                    require_canonical=True,
                )
            )
            stage = "arguments_json"
            arguments = parse_bounded_json(proposal.arguments_json, maximum_bytes=524288)
            stage = "arguments_schema"
            arguments = schema.validate_arguments(arguments)
            if operation == "image.generate":
                # The portable function schema cannot express every owner constraint
                # (NFC basename, UTF-8 size and raster suffix). Reject before custody
                # is pending so the existing no-effect model repair path can handle it.
                stage = "image_owner"
                ImageGenerationRequest.from_payload(
                    {
                        "schema_version": 2,
                        **arguments,
                        "model": {"requested_model_id": self._image_model_id},
                    }
                )
        except (ValueError, TypeError) as error:
            report_proposal_rejection(
                source_model_move_id=source_model_move_id,
                stage=stage,
                reason_code=getattr(error, "reason_code", None)
                if type(error) is ImageGenerationContractValidationError
                else None,
            )
            raise
        canonical = canonical_json_bytes(arguments).decode()
        call_id = str(uuid4())
        entry = {
            "schema_version": 1,
            "kind": "proposal",
            "model_call_id": call_id,
            "tool_alias": proposal.tool_alias,
            "arguments_canonical_json": canonical,
        }
        self._pending = (operation, canonical, entry, source_model_move_id, selected_entry_count)
        return {
            "schema_id": "agent.run.sequential.model_callback_result.v2",
            "schema_version": 2,
            "response_kind": "operation_proposal",
            "transcript_ordinal": 1,
            "model_call_id": call_id,
            "operation": operation,
            "arguments_canonical_json": canonical,
        }

    def require_operation(self, operation, payload):
        self._check()
        expected = IPC_OPERATIONS.get(operation)
        if (
            self._pending is None
            or self._staged is not None
            or expected != self._pending[0]
            or canonical_json_bytes(operation_arguments(operation, payload)).decode()
            != self._pending[1]
        ):
            raise ValueError("bound_operation_proposal_mismatch")

    def stage_result(self, *, operation, payload, result, completed_prefix):
        self.require_operation(operation, payload)
        native_operation, _, proposal, model_move, position = self._pending
        ids = [move.id for move in completed_prefix]
        if model_move not in ids:
            raise ValueError("bound_operation_source_move_unavailable")
        if native_operation != "skill.read" and (
            not completed_prefix
            or completed_prefix[-1].id == model_move
            or completed_prefix[-1].move_type != _MOVE_TYPES[native_operation]
            or ids.index(model_move) >= len(ids) - 1
        ):
            raise ValueError("bound_operation_result_move_unavailable")
        content = bounded_json_value(result, maximum_bytes=3145728)
        response = {
            "schema_version": 1,
            "kind": "success",
            "model_call_id": proposal["model_call_id"],
            "tool_alias": proposal["tool_alias"],
            "settlement": "succeeded",
            "content_class": "canonical_json",
            "canonical_json_content": canonical_json_bytes(content).decode(),
        }
        self._staged = (position, (proposal, response))

    def acknowledge(self):
        self._check()
        if self._pending is None or self._staged is None:
            raise ValueError("bound_operation_result_unsettled")
        self._entries.append(self._staged)
        self._staged = self._pending = None

    def add_app_exchange(self, position, proposal, result, *, document_status):
        self._check()
        validate_unified_tool_exchange((proposal, result), self.definitions)
        if document_status == "described":
            self._document_read_ids.add(proposal["model_call_id"])
        elif document_status == "previewed" and self._document_read_ids:
            # All pages read so far describe the view before this confirmed edit.
            # Keep the edit receipts and unrelated tools in their original order.
            self._entries = [
                (offset, pair)
                for offset, pair in self._entries
                if pair[0]["model_call_id"] not in self._document_read_ids
            ]
            self._document_read_ids.clear()
        self._entries.append((position, (proposal, result)))

    def merge(self, selected_exchange):
        self._check()
        if self._pending is not None or self._staged is not None:
            raise ValueError("bound_operation_result_unsettled")
        result = []
        cursor = 0
        for position, pair in self._entries:
            if not cursor <= position <= len(selected_exchange):
                raise ValueError("bound_operation_exchange_changed")
            result.extend(selected_exchange[cursor:position])
            result.extend(pair)
            cursor = position
        result.extend(selected_exchange[cursor:])
        return validate_unified_tool_exchange(result, self.definitions)

    def close(self):
        self._entries.clear()
        self._document_read_ids.clear()
        self._pending = self._staged = None
        self._operations.clear()
        self._image_model_id = None
        self.definitions = ()
        self._closed = True

    def __reduce_ex__(self, protocol):
        raise TypeError("bound_operation_custody_is_nonserializable")
