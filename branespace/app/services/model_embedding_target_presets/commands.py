from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.memory.embedding_target_presets import (
    SQLiteModelEmbeddingTargetPresetStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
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
    ModelEmbeddingTargetPresetDeleted,
    ModelEmbeddingTargetPresetError,
    ModelEmbeddingTargetPresetNotFound,
    ModelEmbeddingTargetPresetRevisionConflict,
    ModelEmbeddingTargetPresetService,
)

from .dtos import (
    ModelEmbeddingTargetPresetDefaultMutationResult,
    ModelEmbeddingTargetPresetMutationResult,
)
from .queries import default_result, preset_result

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
    try:
        with _composition(home) as service:
            result = service.create(
                preset_id=preset_id_factory(),
                document=document,
                timestamp=_timestamp(clock),
                command_origin=command_origin,
                actor_id=actor_id,
            )
    except ModelEmbeddingTargetPresetRevisionConflict as exc:
        raise ModelEmbeddingTargetPresetCommandConflict(str(exc)) from exc
    except TransactionOutcomeUnknownError as exc:
        raise ModelEmbeddingTargetPresetCommandOutcomeUnknown(
            "embedding preset outcome is unknown; refetch before another command."
        ) from exc
    except (
        ModelEmbeddingTargetPresetError,
        ModelEmbeddingTargetPresetValidationError,
    ) as exc:
        raise ModelEmbeddingTargetPresetCommandError(str(exc)) from exc
    except DATABASE_OPERATION_ERRORS as exc:
        raise ModelEmbeddingTargetPresetCommandUnavailable(
            "embedding preset service is unavailable."
        ) from exc
    return ModelEmbeddingTargetPresetMutationResult(
        preset=preset_result(result.record),
        changed=result.changed,
    )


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
    return _mutation(
        home=home,
        operation=lambda service: service.replace(
            preset_id=preset_id,
            expected_revision=expected_revision,
            document=document,
            timestamp=_timestamp(clock),
            command_origin=command_origin,
            actor_id=actor_id,
        ),
    )


def delete_model_embedding_target_preset(
    *,
    home: Path | None,
    preset_id: str,
    expected_revision: str,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
) -> ModelEmbeddingTargetPresetMutationResult:
    _require_command(
        DELETE_MODEL_EMBEDDING_TARGET_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    return _mutation(
        home=home,
        operation=lambda service: service.delete(
            preset_id=preset_id,
            expected_revision=expected_revision,
            timestamp=_timestamp(clock),
            command_origin=command_origin,
            actor_id=actor_id,
        ),
    )


def set_default_model_embedding_target_preset(
    *,
    home: Path | None,
    preset_id: str,
    expected_revision: str,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
) -> ModelEmbeddingTargetPresetDefaultMutationResult:
    _require_command(
        SET_DEFAULT_MODEL_EMBEDDING_TARGET_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    try:
        with _composition(home) as service:
            result = service.set_default(
                preset_id=preset_id,
                expected_revision=expected_revision,
                timestamp=_timestamp(clock),
                command_origin=command_origin,
                actor_id=actor_id,
            )
    except ModelEmbeddingTargetPresetRevisionConflict as exc:
        raise ModelEmbeddingTargetPresetCommandConflict(str(exc)) from exc
    except TransactionOutcomeUnknownError as exc:
        raise ModelEmbeddingTargetPresetCommandOutcomeUnknown(
            "embedding preset default outcome is unknown; refetch before another command."
        ) from exc
    except (
        ModelEmbeddingTargetPresetDeleted,
        ModelEmbeddingTargetPresetError,
        ModelEmbeddingTargetPresetNotFound,
        ModelEmbeddingTargetPresetValidationError,
    ) as exc:
        raise ModelEmbeddingTargetPresetCommandError(str(exc)) from exc
    except DATABASE_OPERATION_ERRORS as exc:
        raise ModelEmbeddingTargetPresetCommandUnavailable(
            "embedding preset service is unavailable."
        ) from exc
    return ModelEmbeddingTargetPresetDefaultMutationResult(
        default=None if result.default is None else default_result(result.default),
        changed=result.changed,
    )


def clear_default_model_embedding_target_preset(
    *,
    home: Path | None,
    expected_preset_id: str | None,
    expected_preset_revision: str | None,
    command_origin: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
) -> ModelEmbeddingTargetPresetDefaultMutationResult:
    _require_command(
        CLEAR_DEFAULT_MODEL_EMBEDDING_TARGET_PRESET_COMMAND,
        command_origin,
        actor_id,
    )
    try:
        with _composition(home) as service:
            result = service.clear_default(
                expected_preset_id=expected_preset_id,
                expected_preset_revision=expected_preset_revision,
                timestamp=_timestamp(clock),
                command_origin=command_origin,
                actor_id=actor_id,
            )
    except ModelEmbeddingTargetPresetRevisionConflict as exc:
        raise ModelEmbeddingTargetPresetCommandConflict(str(exc)) from exc
    except TransactionOutcomeUnknownError as exc:
        raise ModelEmbeddingTargetPresetCommandOutcomeUnknown(
            "embedding preset default outcome is unknown; refetch before another command."
        ) from exc
    except (
        ModelEmbeddingTargetPresetError,
        ModelEmbeddingTargetPresetValidationError,
    ) as exc:
        raise ModelEmbeddingTargetPresetCommandError(str(exc)) from exc
    except DATABASE_OPERATION_ERRORS as exc:
        raise ModelEmbeddingTargetPresetCommandUnavailable(
            "embedding preset service is unavailable."
        ) from exc
    return ModelEmbeddingTargetPresetDefaultMutationResult(
        default=None if result.default is None else default_result(result.default),
        changed=result.changed,
    )


def _mutation(
    *,
    home: Path | None,
    operation,
) -> ModelEmbeddingTargetPresetMutationResult:
    try:
        with _composition(home) as service:
            result = operation(service)
    except ModelEmbeddingTargetPresetRevisionConflict as exc:
        raise ModelEmbeddingTargetPresetCommandConflict(str(exc)) from exc
    except TransactionOutcomeUnknownError as exc:
        raise ModelEmbeddingTargetPresetCommandOutcomeUnknown(
            "embedding preset outcome is unknown; refetch before another command."
        ) from exc
    except (
        ModelEmbeddingTargetPresetDeleted,
        ModelEmbeddingTargetPresetError,
        ModelEmbeddingTargetPresetNotFound,
        ModelEmbeddingTargetPresetValidationError,
    ) as exc:
        raise ModelEmbeddingTargetPresetCommandError(str(exc)) from exc
    except DATABASE_OPERATION_ERRORS as exc:
        raise ModelEmbeddingTargetPresetCommandUnavailable(
            "embedding preset service is unavailable."
        ) from exc
    return ModelEmbeddingTargetPresetMutationResult(
        preset=preset_result(result.record),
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


class _composition:
    def __init__(self, home: Path | None) -> None:
        app_home = resolve_home(home)
        path = database_path(app_home)
        if not path.is_file():
            raise ModelEmbeddingTargetPresetCommandUnavailable(
                "Branespace home is not initialized; run `branespace init` first."
            )
        self._connection = connect_database(path)

    def __enter__(self) -> ModelEmbeddingTargetPresetService:
        return ModelEmbeddingTargetPresetService(
            presets=SQLiteModelEmbeddingTargetPresetStore(self._connection),
            events=SQLiteEventStore(self._connection),
            transactions=SQLiteUnitOfWork(self._connection),
        )

    def __exit__(self, *_args: object) -> None:
        self._connection.close()


def _timestamp(clock: Callable[[], datetime]) -> str:
    value = clock()
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ModelEmbeddingTargetPresetCommandError("clock must return an aware datetime.")
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
