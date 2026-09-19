"""Closed request metadata shared by the two concrete conversation runtimes."""

from __future__ import annotations

from branespace.app.services.agents.runs.core.context import AgentRunConversationHistorySource
from branespace.app.services.agents.sessions.context.operation_workspace import (
    MAX_WORKSPACE_OUTPUT_AGGREGATE_BYTES,
    MAX_WORKSPACE_OUTPUT_FILE_BYTES,
    MAX_WORKSPACE_OUTPUT_FILES,
    AgentSessionOperationWorkspace,
)


def turn_binding(claimed):
    return {
        "schema_version": 1,
        "turn_id": claimed.turn_id,
        "conversation_id": claimed.conversation_id,
        "preset_id": claimed.selection.preset_id,
        "preset_revision": claimed.selection.preset_revision,
        "conversation_authority_agent_provider_id": claimed.conversation_authority_agent_provider_id,
        "conversation_authority_agent_provider_plugin_id": (
            claimed.conversation_authority_agent_provider_plugin_id
        ),
        "accepted_event_id": claimed.accepted_event_id,
        "claimed_generation_id": claimed.claimed_generation_id,
    }


def conversation_context(source):
    if type(source) is not AgentRunConversationHistorySource:
        raise TypeError("conversation history source is invalid")
    return {
        "schema_version": 1,
        "truncated": source.truncated,
        "messages": [
            {
                "role": message.role,
                "content": [{"type": "text", "text": text} for text in message.text_blocks],
            }
            for message in source.messages
        ],
    }


def operation_workspace(workspace):
    if type(workspace) is not AgentSessionOperationWorkspace:
        raise TypeError("operation workspace is invalid")
    return {
        "schema_version": 1,
        "working_directory": str(workspace.work),
        "input_directory": str(workspace.inputs),
        "output_directory": str(workspace.outputs),
        "input_files": [path.name for path in sorted(workspace.inputs.iterdir())],
        "output_limits": {
            "max_files": MAX_WORKSPACE_OUTPUT_FILES,
            "max_file_bytes": MAX_WORKSPACE_OUTPUT_FILE_BYTES,
            "max_aggregate_bytes": MAX_WORKSPACE_OUTPUT_AGGREGATE_BYTES,
        },
    }
