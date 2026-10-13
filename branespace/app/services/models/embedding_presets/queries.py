from __future__ import annotations

from pathlib import Path

from branespace.kernel.domain.models.embedding_presets import (
    MODEL_EMBEDDING_TARGET_PRESET_FAMILY,
    ModelEmbeddingTargetPresetDefault,
    ModelEmbeddingTargetPresetRecord,
)

from .dtos import (
    ModelEmbeddingTargetPresetDefaultResult,
    ModelEmbeddingTargetPresetListResult,
    ModelEmbeddingTargetPresetResult,
)
from .storage import EMBEDDING_PRESET_STORAGE_ERRORS, embedding_preset_read_session


class ModelEmbeddingTargetPresetQueryError(RuntimeError):
    pass


class ModelEmbeddingTargetPresetQueryNotFound(ModelEmbeddingTargetPresetQueryError):
    pass


def get_model_embedding_target_preset(
    *,
    home: Path | None,
    preset_id: str,
    storage_provider=None,
) -> ModelEmbeddingTargetPresetResult:
    try:
        with embedding_preset_read_session(home, storage_provider) as session:
            record = session.embedding_presets.get(preset_id)
    except (*EMBEDDING_PRESET_STORAGE_ERRORS, ValueError) as exc:
        raise ModelEmbeddingTargetPresetQueryError(
            "embedding preset registry is unavailable."
        ) from exc
    if record is None:
        raise ModelEmbeddingTargetPresetQueryNotFound("embedding preset was not found.")
    return preset_result(record)


def list_model_embedding_target_presets(
    *,
    home: Path | None,
    limit: int = 50,
    after_preset_id: str | None = None,
    storage_provider=None,
) -> ModelEmbeddingTargetPresetListResult:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ModelEmbeddingTargetPresetQueryError("limit must be between 1 and 100.")
    try:
        with embedding_preset_read_session(home, storage_provider) as session:
            records = session.embedding_presets.list_records(
                limit=limit + 1,
                after_preset_id=after_preset_id,
                include_deleted=False,
            )
            default = session.embedding_presets.get_default()
    except (*EMBEDDING_PRESET_STORAGE_ERRORS, ValueError) as exc:
        raise ModelEmbeddingTargetPresetQueryError(
            "embedding preset registry is unavailable."
        ) from exc
    has_more = len(records) > limit
    page = records[:limit]
    return ModelEmbeddingTargetPresetListResult(
        family=MODEL_EMBEDDING_TARGET_PRESET_FAMILY,
        limit=limit,
        returned_count=len(page),
        next_after_preset_id=page[-1].preset_id if has_more and page else None,
        default=None if default is None else default_result(default),
        presets=tuple(preset_result(record) for record in page),
    )


def preset_result(
    record: ModelEmbeddingTargetPresetRecord,
) -> ModelEmbeddingTargetPresetResult:
    document = record.document
    return ModelEmbeddingTargetPresetResult(
        family=MODEL_EMBEDDING_TARGET_PRESET_FAMILY,
        preset_id=record.preset_id,
        display_name=document.display_name,
        embedding_provider_id=document.embedding_provider_id,
        embedding_provider_plugin_id=document.embedding_provider_plugin_id,
        embedding_model_id=document.embedding_model_id,
        revision=record.revision,
        status=record.status.value,
        created_at=record.created_at,
        updated_at=record.updated_at,
        deleted_at=record.deleted_at,
    )


def default_result(
    default: ModelEmbeddingTargetPresetDefault,
) -> ModelEmbeddingTargetPresetDefaultResult:
    return ModelEmbeddingTargetPresetDefaultResult(
        preset_id=default.preset_id,
        preset_revision=default.preset_revision,
        set_at=default.set_at,
    )
