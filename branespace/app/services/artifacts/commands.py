from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_database,
    database_path,
    inspect_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import (
    SQLiteUnitOfWork,
    TransactionError,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.substrate.branes import (
    BraneValidationError,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.plugins.contract_catalog import (
    DeclaredPluginContractCatalog,
    PluginContractKind,
)

from .dtos import ArtifactImportResult

ARTIFACT_IMPORT_COMMAND = "kernel.artifacts.import"
CORE_ARTIFACTS_PLUGIN_ID = "ai.branespace.core.artifacts"
CORE_ARTIFACT_BRANE_TYPE = "core.artifact"
CORE_ARTIFACT_VERSION_BRANE_TYPE = "core.artifact.version"
CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE = "core.artifact.has_version"
CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE = "core.artifact.has_content_object"
MAX_ARTIFACT_CONTENT_BYTES = 16 * 1024 * 1024
MAX_ARTIFACT_DISPLAY_NAME_UTF8_BYTES = 255
MAX_ARTIFACT_MEDIA_TYPE_ASCII_BYTES = 127
DEFAULT_ARTIFACT_MEDIA_TYPE = "application/octet-stream"

_MEDIA_TYPE_PATTERN = re.compile(
    r"^[a-z0-9][a-z0-9!#$&^_.+-]{0,62}/[a-z0-9][a-z0-9!#$&^_.+-]{0,62}$"
)
_ARTIFACT_IMPORT_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=ARTIFACT_IMPORT_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        ),
    )
)
_ARTIFACT_OPERATION_ERRORS = (
    BraneValidationError,
    EventValidationError,
    TransactionError,
    *DATABASE_OPERATION_ERRORS,
)


class ArtifactImportError(RuntimeError):
    """Raised when a trusted local artifact import cannot be completed."""


def import_artifact(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    content: bytes,
    display_name: str,
    media_type: str | None,
    command_origin: str | None,
    actor_id: str | None = None,
) -> ArtifactImportResult:
    normalized_origin = _require_command_allowed(command_origin, actor_id)
    normalized_content = validate_artifact_content(content)
    normalized_name = validate_artifact_display_name(display_name)
    normalized_media_type = validate_artifact_media_type(media_type)
    app_home = resolve_home(home)
    _require_initialized_database(app_home)
    _require_core_artifacts_source_contract(plugin_source_roots)

    try:
        stored_object = LocalObjectStore(root=app_home / "objects").put(normalized_content)
    except OSError, ObjectStoreIntegrityError:
        raise ArtifactImportError("artifact content object could not be stored.") from None

    try:
        with closing(connect_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            registry = BraneRegistryService(
                branes=SQLiteBraneStore(connection),
                relations=SQLiteRelationStore(connection),
                events=SQLiteEventStore(connection),
                transactions=transactions,
            )
            with transactions.transaction() as scope:
                artifact = registry.create_brane_in_current_transaction(
                    scope=scope,
                    brane_type=CORE_ARTIFACT_BRANE_TYPE,
                    actor_id=actor_id,
                )
                version = registry.create_brane_in_current_transaction(
                    scope=scope,
                    brane_type=CORE_ARTIFACT_VERSION_BRANE_TYPE,
                    actor_id=actor_id,
                )
                artifact_version = registry.create_relation_in_current_transaction(
                    scope=scope,
                    relation_type=CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
                    participants=(
                        RelationParticipant(
                            role="artifact",
                            target_type=RelationTargetType.BRANE,
                            target_id=artifact.id,
                            position=1,
                        ),
                        RelationParticipant(
                            role="version",
                            target_type=RelationTargetType.BRANE,
                            target_id=version.id,
                            position=2,
                        ),
                    ),
                    actor_id=actor_id,
                )
                version_content = registry.create_relation_in_current_transaction(
                    scope=scope,
                    relation_type=CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
                    participants=(
                        RelationParticipant(
                            role="version",
                            target_type=RelationTargetType.BRANE,
                            target_id=version.id,
                            position=1,
                        ),
                        RelationParticipant(
                            role="content",
                            target_type=RelationTargetType.OBJECT,
                            target_id=stored_object.object_id.value,
                            position=2,
                        ),
                    ),
                    actor_id=actor_id,
                )
    except _ARTIFACT_OPERATION_ERRORS:
        raise ArtifactImportError("artifact graph could not be recorded.") from None

    return ArtifactImportResult(
        app_home=app_home,
        command_name=ARTIFACT_IMPORT_COMMAND,
        command_origin=normalized_origin,
        artifact_id=artifact.id,
        version_id=version.id,
        content_object_id=stored_object.object_id.value,
        content_size_bytes=stored_object.size_bytes,
        artifact_version_relation_id=artifact_version.id,
        version_content_relation_id=version_content.id,
        display_name=normalized_name,
        media_type=normalized_media_type,
    )


def validate_artifact_content(content: bytes) -> bytes:
    if type(content) is not bytes:
        raise ArtifactImportError("artifact content must be exact bytes.")
    if len(content) > MAX_ARTIFACT_CONTENT_BYTES:
        raise ArtifactImportError("artifact content exceeds the 16 MiB import limit.")
    return content


def validate_artifact_display_name(display_name: str) -> str:
    if type(display_name) is not str:
        raise ArtifactImportError("artifact display name must be a string.")
    normalized = unicodedata.normalize("NFC", display_name)
    if (
        not normalized
        or normalized != normalized.strip()
        or normalized in {".", ".."}
        or "/" in normalized
        or "\\" in normalized
        or any(not character.isprintable() for character in normalized)
    ):
        raise ArtifactImportError("artifact display name is invalid.")
    try:
        encoded = normalized.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        raise ArtifactImportError("artifact display name is invalid.") from None
    if len(encoded) > MAX_ARTIFACT_DISPLAY_NAME_UTF8_BYTES:
        raise ArtifactImportError("artifact display name is too long.")
    return normalized


def validate_artifact_media_type(media_type: str | None) -> str:
    if media_type is None or media_type == "":
        return DEFAULT_ARTIFACT_MEDIA_TYPE
    if type(media_type) is not str:
        raise ArtifactImportError("artifact media type must be a string.")
    normalized = media_type.lower()
    try:
        encoded = normalized.encode("ascii", errors="strict")
    except UnicodeEncodeError:
        raise ArtifactImportError("artifact media type is invalid.") from None
    if (
        len(encoded) > MAX_ARTIFACT_MEDIA_TYPE_ASCII_BYTES
        or _MEDIA_TYPE_PATTERN.fullmatch(normalized) is None
    ):
        raise ArtifactImportError("artifact media type is invalid.")
    return normalized


def _require_command_allowed(command_origin: str | None, actor_id: str | None) -> str:
    try:
        decision = _ARTIFACT_IMPORT_POLICY.require_allowed(
            CommandRequest(
                command_name=ARTIFACT_IMPORT_COMMAND,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
    except CommandValidationError, CommandPolicyDenied:
        raise ArtifactImportError("artifact import command is not admitted.") from None
    return decision.origin


def _require_initialized_database(app_home: Path) -> None:
    inspection = inspect_database(database_path(app_home))
    if not inspection.exists or not inspection.reachable or inspection.migration_problem:
        raise ArtifactImportError(
            "Branespace home is not initialized; run `branespace init` first."
        )


def _require_core_artifacts_source_contract(plugin_source_roots: Iterable[Path]) -> None:
    discovery = discover_source_plugins(plugin_source_roots)
    if discovery.errors or discovery.conflicts:
        raise ArtifactImportError("core artifacts source contract is unavailable.")
    manifests = [record.manifest for record in discovery.records]
    if CORE_ARTIFACTS_PLUGIN_ID not in {manifest.id for manifest in manifests}:
        raise ArtifactImportError("core artifacts source contract is unavailable.")
    catalog = DeclaredPluginContractCatalog.from_manifests(manifests)
    brane_types = {
        declaration.contract_name
        for declaration in catalog.declarations_for_kind(PluginContractKind.BRANE_TYPE)
        if declaration.plugin_id == CORE_ARTIFACTS_PLUGIN_ID
    }
    relation_types = {
        declaration.contract_name
        for declaration in catalog.declarations_for_kind(PluginContractKind.RELATION_TYPE)
        if declaration.plugin_id == CORE_ARTIFACTS_PLUGIN_ID
    }
    if not {
        CORE_ARTIFACT_BRANE_TYPE,
        CORE_ARTIFACT_VERSION_BRANE_TYPE,
    }.issubset(brane_types) or not {
        CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
        CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
    }.issubset(relation_types):
        raise ArtifactImportError("core artifacts source contract is unavailable.")
