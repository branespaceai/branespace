"""Decode completed spatial turns and build bounded focus pages from native reads."""

from branespace.kernel.ports.relevance.spatial_candidates import SpatialSemanticCandidateRecord


def _record(row) -> SpatialSemanticCandidateRecord:
    return SpatialSemanticCandidateRecord(
        session_id=row["session_id"],
        session_title=row["session_title"],
        session_updated_at=row["session_updated_at"],
        turn_id=row["turn_id"],
        submitted_message_id=row["submitted_message_id"],
        submitted_content_object_id=row["submitted_content_object_id"],
        output_message_id=row["output_message_id"],
        output_content_object_id=row["output_content_object_id"],
        submitted_at=row["submitted_at"],
        output_at=row["output_at"],
        accepted_event_sequence=row["accepted_event_sequence"],
        completed_event_sequence=row["completed_event_sequence"],
    )
