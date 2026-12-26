from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.models.embedding_presets import (
    ModelEmbeddingTargetPresetDocument,
    ModelEmbeddingTargetPresetValidationError,
    new_embedding_preset_id,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.composition_presets.embedding_target import (
    ModelEmbeddingTargetPresetError,
    ModelEmbeddingTargetPresetRevisionConflict,
)

from .dtos import (
    ModelEmbeddingTargetPresetDefaultMutationResult,
    ModelEmbeddingTargetPresetMutationResult,
)
from .queries import default_result, preset_result
from .storage import EMBEDDING_PRESET_STORAGE_ERRORS
from .storage import embedding_preset_composition as _composition

CREATE_MODEL_EMBEDDING_TARGET_PRESET_COMMAND = "kernel.model.embedding_target_presets.create"
REPLACE_MODEL_EMBEDDING_TARGET_PRESET_COMMAND = "kernel.model.embedding_target_presets.replace"
DELETE_MODEL_EMBEDDING_TARGET_PRESET_COMMAND = "kernel.model.embedding_target_presets.delete"
SET_DEFAULT_MODEL_EMBEDDING_TARGET_PRESET_COMMAND = (
    "kernel.model.embedding_target_presets.default_set"
)
CLEAR_DEFAULT_MODEL_EMBEDDING_TARGET_PRESET_COMMAND = (
    "kernel.model.embedding_target_presets.default_clear"
)

_ALLOWED_ORIGINS = (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN)
MODEL_EMBEDDING_TARGET_PRESET_COMMAND_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor(name=name, allowed_origins=_ALLOWED_ORIGINS)
        for name in (
            CREATE_MODEL_EMBEDDING_TARGET_PRESET_COMMAND,
            REPLACE_MODEL_EMBEDDING_TARGET_PRESET_COMMAND,
            DELETE_MODEL_EMBEDDING_TARGET_PRESET_COMMAND,
            SET_DEFAULT_MODEL_EMBEDDING_TARGET_PRESET_COMMAND,
            CLEAR_DEFAULT_MODEL_EMBEDDING_TARGET_PRESET_COMMAND,
        )
    )
)


class ModelEmbeddingTargetPresetCommandError(RuntimeError):
    pass


class ModelEmbeddingTargetPresetCommandConflict(ModelEmbeddingTargetPresetCommandError):
    pass


class ModelEmbeddingTargetPresetCommandUnavailable(ModelEmbeddingTargetPresetCommandError):
    pass


class ModelEmbeddingTargetPresetCommandOutcomeUnknown(ModelEmbeddingTargetPresetCommandUnavailable):
    pass


def _utc_now() -> datetime:
    return datetime.now(UTC)


def create_model_embedding_target_preset(
    *,
    home: Path | None,
    display_name: str,
    embedding_provider_id: str,
    embedding_provider_plugin_id: str,
    embedding_model_id: str,
    command_origin: str | None,
    actor_id: str | None = None,
    preset_id_factory: Callable[[], str] = new_embedding_preset_id,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> ModelEmbeddingTargetPresetMutationResult:
    _require_command(
        CREATE_MODEL_EMBEDDING_TARGET_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    document = _document(
        display_name=display_name,
        embedding_provider_id=embedding_provider_id,
        embedding_provider_plugin_id=embedding_provider_plugin_id,
        embedding_model_id=embedding_model_id,
    )
    with _write(home, storage_provider) as service:
        result = service.create(
            preset_id=preset_id_factory(),
            document=document,
            timestamp=_timestamp(clock),
            command_origin=command_origin,
            actor_id=actor_id,
        )
    return _mutation_result(result)


def replace_model_embedding_target_preset(
    *,
    home: Path | None,
    preset_id: str,
    expected_revision: str,
    display_name: str,
    embedding_provider_id: str,
    embedding_provider_plugin_id: str,
    embedding_model_id: str,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> ModelEmbeddingTargetPresetMutationResult:
    _require_command(
        REPLACE_MODEL_EMBEDDING_TARGET_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    document = _document(
        display_name=display_name,
        embedding_provider_id=embedding_provider_id,
        embedding_provider_plugin_id=embedding_provider_plugin_id,
        embedding_model_id=embedding_model_id,
    )
    with _write(home, storage_provider) as service:
        result = service.replace(
            preset_id=preset_id,
            expected_revision=expected_revision,
            document=document,
            timestamp=_timestamp(clock),
            command_origin=command_origin,
            actor_id=actor_id,
        )
    return _mutation_result(result)


def delete_model_embedding_target_preset(
    *,
    home: Path | None,
    preset_id: str,
    expected_revision: str,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> ModelEmbeddingTargetPresetMutationResult:
    _require_command(
        DELETE_MODEL_EMBEDDING_TARGET_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    with _write(home, storage_provider) as service:
        result = service.delete(
            preset_id=preset_id,
            expected_revision=expected_revision,
            timestamp=_timestamp(clock),
            command_origin=command_origin,
            actor_id=actor_id,
        )
    return _mutation_result(result)


def set_default_model_embedding_target_preset(
    *,
    home: Path | None,
    preset_id: str,
    expected_revision: str,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> ModelEmbeddingTargetPresetDefaultMutationResult:
    _require_command(
        SET_DEFAULT_MODEL_EMBEDDING_TARGET_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    with _write(home, storage_provider, changing_default=True) as service:
        result = service.set_default(
            preset_id=preset_id,
            expected_revision=expected_revision,
            timestamp=_timestamp(clock),
            command_origin=command_origin,
            actor_id=actor_id,
        )
    return _default_mutation_result(result)


def clear_default_model_embedding_target_preset(
    *,
    home: Path | None,
    expected_preset_id: str | None,
    expected_preset_revision: str | None,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
    storage_provider=None,
) -> ModelEmbeddingTargetPresetDefaultMutationResult:
    _require_command(
        CLEAR_DEFAULT_MODEL_EMBEDDING_TARGET_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    with _write(home, storage_provider, changing_default=True) as service:
        result = service.clear_default(
            expected_preset_id=expected_preset_id,
            expected_preset_revision=expected_preset_revision,
            timestamp=_timestamp(clock),
            command_origin=command_origin,
            actor_id=actor_id,
        )
    return _default_mutation_result(result)


@contextmanager
def _write(home, storage_provider, *, changing_default=False):
    try:
        with _composition(home, storage_provider) as service:
            yield service
    except ModelEmbeddingTargetPresetRevisionConflict as exc:
        raise ModelEmbeddingTargetPresetCommandConflict(str(exc)) from exc
    except TransactionOutcomeUnknownError as exc:
        subject = "embedding preset default" if changing_default else "embedding preset"
        raise ModelEmbeddingTargetPresetCommandOutcomeUnknown(
            f"{subject} outcome is unknown; refetch before another command."
        ) from exc
    except (
        ModelEmbeddingTargetPresetError,
        ModelEmbeddingTargetPresetValidationError,
    ) as exc:
        raise ModelEmbeddingTargetPresetCommandError(str(exc)) from exc
    except EMBEDDING_PRESET_STORAGE_ERRORS as exc:
        raise ModelEmbeddingTargetPresetCommandUnavailable(
            "embedding preset service is unavailable."
        ) from exc


def _mutation_result(result) -> ModelEmbeddingTargetPresetMutationResult:
    return ModelEmbeddingTargetPresetMutationResult(
        preset=preset_result(result.record),
        changed=result.changed,
    )


def _default_mutation_result(result) -> ModelEmbeddingTargetPresetDefaultMutationResult:
    return ModelEmbeddingTargetPresetDefaultMutationResult(
        default=None if result.default is None else default_result(result.default),
        changed=result.changed,
    )


def _document(**values: str) -> ModelEmbeddingTargetPresetDocument:
    try:
        return ModelEmbeddingTargetPresetDocument(**values)
    except ModelEmbeddingTargetPresetValidationError as exc:
        raise ModelEmbeddingTargetPresetCommandError(str(exc)) from exc


def _require_command(
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    try:
        MODEL_EMBEDDING_TARGET_PRESET_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise ModelEmbeddingTargetPresetCommandError(str(exc)) from exc


def _timestamp(clock: Callable[[], datetime]) -> str:
    value = clock()
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ModelEmbeddingTargetPresetCommandError("clock must return an aware datetime.")
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
