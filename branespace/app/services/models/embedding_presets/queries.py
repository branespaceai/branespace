from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.memory.embedding_target_presets import (
    ModelEmbeddingTargetPresetReadError,
    read_model_embedding_target_preset,
    read_model_embedding_target_preset_default,
    read_model_embedding_target_presets,
)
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


class ModelEmbeddingTargetPresetQueryError(RuntimeError):
    pass


class ModelEmbeddingTargetPresetQueryNotFound(ModelEmbeddingTargetPresetQueryError):
    pass


def get_model_embedding_target_preset(
    *,
    home: Path | None,
    preset_id: str,
) -> ModelEmbeddingTargetPresetResult:
    path = database_path(resolve_home(home))
    if not path.is_file():
        raise ModelEmbeddingTargetPresetQueryError(
            "Branespace home is not initialized; run `branespace init` first."
        )
    try:
        record = read_model_embedding_target_preset(path, preset_id=preset_id)
    except (ModelEmbeddingTargetPresetReadError, ValueError) as exc:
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
) -> ModelEmbeddingTargetPresetListResult:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ModelEmbeddingTargetPresetQueryError("limit must be between 1 and 100.")
    path = database_path(resolve_home(home))
    if not path.is_file():
        raise ModelEmbeddingTargetPresetQueryError(
            "Branespace home is not initialized; run `branespace init` first."
        )
    try:
        records = read_model_embedding_target_presets(
            path,
            limit=limit + 1,
            after_preset_id=after_preset_id,
        )
        default = read_model_embedding_target_preset_default(path)
    except (ModelEmbeddingTargetPresetReadError, ValueError) as exc:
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
