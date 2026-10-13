from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.artifacts import (
    ArtifactImportError,
    ArtifactImportOutcomeUnknown,
    ArtifactImportResult,
    import_artifact_from_local_http,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.surfaces.http.features.artifacts.contracts import (
    ArtifactImportProjection,
    ArtifactImportRecordProjection,
    ArtifactImportRejected,
    ArtifactImportUnavailable,
)


class AppArtifactImportEndpoint:
    def __init__(
        self,
        *,
        app_home: Path | None,
        plugin_source_roots: Iterable[Path],
        storage_provider: ConversationStorageProvider | None = None,
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._storage_provider = storage_provider

    def import_artifact(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        content: bytes,
        display_name: str,
        media_type: str | None,
    ) -> ArtifactImportProjection:
        try:
            result = import_artifact_from_local_http(
                home=self._app_home,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                plugin_source_roots=self._plugin_source_roots,
                content=content,
                display_name=display_name,
                media_type=media_type,
                actor_id="local.node.operator",
                storage_provider=self._storage_provider,
            )
        except ArtifactImportOutcomeUnknown as exc:
            raise ArtifactImportUnavailable(str(exc)) from None
        except ArtifactImportError as exc:
            raise ArtifactImportRejected(str(exc)) from None
        return ArtifactImportProjection(
            command_name=result.command_name,
            command_origin=result.command_origin,
            result_state=result.result_state,
            result_reason=result.result_reason,
            idempotency_state=result.idempotency_state,
            idempotency_reason=result.idempotency_reason,
            idempotency_record_state=result.idempotency_record_state,
            idempotency_failure_category=result.idempotency_failure_category,
            idempotency_failure_reason=result.idempotency_failure_reason,
            artifact_id=result.artifact_id,
            artifact=(
                artifact_projection(result.artifact)
                if isinstance(result.artifact, ArtifactImportResult)
                else None
            ),
        )


def artifact_projection(result: ArtifactImportResult) -> ArtifactImportRecordProjection:
    return ArtifactImportRecordProjection(
        artifact_id=result.artifact_id,
        version_id=result.version_id,
        content_object_id=result.content_object_id,
        content_size_bytes=result.content_size_bytes,
        artifact_version_relation_id=result.artifact_version_relation_id,
        version_content_relation_id=result.version_content_relation_id,
        display_name=result.display_name,
        media_type=result.media_type,
    )
