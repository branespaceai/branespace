"""Pure materialization of a proven turn and caller-supplied content projections."""

from branespace.app.services.agents.sessions.contracts.dtos import (
    AgentSessionTurnAttachmentView,
    AgentSessionTurnOutputArtifactView,
    AgentSessionTurnView,
)


def materialize_turn_view(
    *,
    record,
    selection,
    usage,
    submitted_blocks,
    submitted_error,
    output_blocks,
    output_error,
    output_artifacts,
    output_artifacts_error,
    acquired_artifacts,
    acquired_artifacts_error,
    first_versions,
    context_compaction=None,
):
    return AgentSessionTurnView(
        turn_id=record.turn_id,
        session_id=record.conversation_id,
        state=record.state.value,
        revision=record.revision,
        selection=selection,
        submitted_message_id=record.submitted_message_id,
        submitted_text_blocks=submitted_blocks,
        submitted_content_error=submitted_error,
        attachments=tuple(
            AgentSessionTurnAttachmentView(
                position=item.position,
                artifact_id=item.artifact_id,
                artifact_version_id=item.artifact_version_id,
                content_object_id=item.content_object_id,
                display_name=item.display_name,
                media_type=item.media_type,
                size_bytes=item.size_bytes,
                is_first_appearance=(
                    item.artifact_version_id in first_versions
                    if first_versions is not None
                    else None
                ),
            )
            for item in record.attachments
        ),
        attachment_egress_confirmed=record.attachment_egress_confirmed,
        output_message_id=record.output_message_id,
        output_text_blocks=output_blocks,
        output_content_error=output_error,
        output_artifacts=tuple(
            AgentSessionTurnOutputArtifactView(
                position=item.position,
                artifact_id=item.artifact_id,
                artifact_version_id=item.artifact_version_id,
                content_object_id=item.content_object_id,
                display_name=item.display_name,
                media_type=item.media_type,
                size_bytes=item.size_bytes,
            )
            for item in output_artifacts
        ),
        output_artifacts_error=output_artifacts_error,
        acquired_artifacts=tuple(
            AgentSessionTurnAttachmentView(
                position=item.position,
                artifact_id=item.artifact_id,
                artifact_version_id=item.artifact_version_id,
                content_object_id=item.content_object_id,
                display_name=item.display_name,
                media_type=item.media_type,
                size_bytes=item.size_bytes,
            )
            for item in acquired_artifacts
        ),
        acquired_artifacts_error=acquired_artifacts_error,
        token_usage=usage.get(record.agent_run_invocation_id),
        context_compaction=context_compaction,
        agent_run_invocation_id=record.agent_run_invocation_id,
        job_id=record.job_id,
        run_id=record.run_id,
        move_id=record.move_id,
        reason_code=record.reason_code,
        reason=record.reason,
        accepted_event_sequence=record.accepted_event_sequence,
        latest_event_sequence=record.latest_event_sequence,
        created_at=record.created_at,
        updated_at=record.updated_at,
        started_at=record.started_at,
        terminal_at=record.terminal_at,
        execution_profile=record.execution_profile,
    )
