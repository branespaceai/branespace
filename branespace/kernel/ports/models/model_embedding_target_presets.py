from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.models.embedding_presets import (
    ModelEmbeddingTargetPresetDefault,
    ModelEmbeddingTargetPresetDocument,
    ModelEmbeddingTargetPresetRecord,
)


class ModelEmbeddingTargetPresetStore(Protocol):
    def create(
        self,
        *,
        preset_id: str,
        document: ModelEmbeddingTargetPresetDocument,
        revision: str,
        timestamp: str,
    ) -> ModelEmbeddingTargetPresetRecord: ...

    def replace(
        self,
        *,
        preset_id: str,
        document: ModelEmbeddingTargetPresetDocument,
        revision: str,
        timestamp: str,
    ) -> ModelEmbeddingTargetPresetRecord: ...

    def mark_deleted(
        self,
        *,
        preset_id: str,
        revision: str,
        timestamp: str,
    ) -> ModelEmbeddingTargetPresetRecord: ...

    def get(self, preset_id: str) -> ModelEmbeddingTargetPresetRecord | None: ...

    def list_records(
        self,
        *,
        limit: int,
        after_preset_id: str | None,
        include_deleted: bool,
    ) -> tuple[ModelEmbeddingTargetPresetRecord, ...]: ...

    def set_default(
        self,
        *,
        preset_id: str,
        preset_revision: str,
        timestamp: str,
    ) -> ModelEmbeddingTargetPresetDefault: ...

    def get_default(self) -> ModelEmbeddingTargetPresetDefault | None: ...

    def clear_default(self) -> None: ...
