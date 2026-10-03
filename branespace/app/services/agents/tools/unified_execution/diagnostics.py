"""Closed, content-free diagnostics for proposal parsing and admission."""

import logging
from contextlib import suppress

from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id

_LOGGER = logging.getLogger(__name__)
_STAGES = frozenset(
    {
        "provider_response",
        "function_proposal_conversion",
        "admission_state",
        "catalogue_schema",
        "arguments_json",
        "arguments_schema",
        "image_owner",
    }
)
_IMAGE_OWNER_REASONS = frozenset(
    {
        "filename_type",
        "filename_empty",
        "filename_not_nfc",
        "filename_padded",
        "filename_not_basename",
        "filename_non_printable",
        "filename_raster_suffix",
        "filename_utf8_limit",
    }
)


def report_proposal_rejection(*, source_model_move_id, stage, reason_code=None):
    """Never retain model arguments, aliases, native data or exception messages."""
    if type(source_model_move_id) is not str or type(stage) is not str or stage not in _STAGES:
        return
    # Observability must not change the existing rejection or settlement result.
    with suppress(Exception):
        require_correlation_id(source_model_move_id)
        if stage == "image_owner":
            reason = (
                reason_code
                if type(reason_code) is str and reason_code in _IMAGE_OWNER_REASONS
                else "image_request_invalid"
            )
            _LOGGER.warning(
                "agent_tool_proposal_rejected model_move=%s stage=%s reason=%s",
                source_model_move_id,
                stage,
                reason,
            )
            return
        _LOGGER.warning(
            "agent_tool_proposal_rejected model_move=%s stage=%s",
            source_model_move_id,
            stage,
        )
