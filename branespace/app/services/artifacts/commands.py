from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from contextlib import contextmanager
from pathlib import Path

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.runtime.storage.selection import conversation_storage_scope
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.governance.identity import (
    LocalIdentityUnavailable,
    PrincipalScope,
    ResourceAuthorityError,
)
from branespace.kernel.domain.substrate.branes import BraneValidationError
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.extensions.plugins.contract_catalog import (
    DeclaredPluginContractCatalog,
    PluginContractKind,
)

from .dtos import ArtifactImportResult
from .publication import (
    CORE_ARTIFACT_BRANE_TYPE,
    CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
    CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
    CORE_ARTIFACT_VERSION_BRANE_TYPE,
    record_artifact_graph_in_current_transaction,
)

ARTIFACT_IMPORT_COMMAND = "kernel.artifacts.import"
CORE_ARTIFACTS_PLUGIN_ID = "ai.branespace.core.artifacts"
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
    ConversationStorageError,
    CoreStorageUnavailable,
    ResourceAuthorityError,
    LocalIdentityUnavailable,
)


class ArtifactImportError(RuntimeError):
    """Raised when a trusted local artifact import cannot be completed."""


class ArtifactImportOutcomeUnknown(ArtifactImportError):
    """The graph or its acknowledgement may already have committed."""


def import_artifact(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    content: bytes,
    display_name: str,
    media_type: str | None,
    command_origin: str | None,
    actor_id: str | None = None,
    storage_provider: ConversationStorageProvider | None = None,
) -> ArtifactImportResult:
    normalized_origin = _require_command_allowed(command_origin, actor_id)
    normalized_content = validate_artifact_content(content)
    normalized_name = validate_artifact_display_name(display_name)
    normalized_media_type = validate_artifact_media_type(media_type)
    app_home = resolve_home(home)
    _require_core_artifacts_source_contract(plugin_source_roots)

    committed = False
    acknowledged = False
    try:
        with artifact_storage_scope(
            app_home, storage_provider, preserve_result=lambda: acknowledged
        ) as provider:
            with provider.session() as session:
                registry = BraneRegistryService(
                    branes=session.branes,
                    relations=session.relations,
                    events=session.events,
                    transactions=session,
                )
                with session.transaction() as scope:
                    identity = session.local_identity.read()
                    if identity is None:
                        raise LocalIdentityUnavailable("Personal artifact identity is unavailable.")
                    principal_scope = PrincipalScope(
                        identity.principal_id, identity.private_space_id
                    )
                    session.ownership.require_private_scope(principal_scope)
                    # Deletion holds this same writer lock while checking references.
                    try:
                        stored_object = LocalObjectStore(root=app_home / "objects").put(
                            normalized_content
                        )
                    except OSError, ObjectStoreIntegrityError:
                        raise ArtifactImportError(
                            "artifact content object could not be stored."
                        ) from None
                    graph = record_artifact_graph_in_current_transaction(
                        registry=registry,
                        scope=scope,
                        stored_object=stored_object,
                        actor_id=actor_id,
                    )
                    record_resource_ownership(
                        registry=registry,
                        ownership=session.ownership,
                        transaction_scope=scope,
                        principal_scope=principal_scope,
                        resource_id=graph.artifact.id,
                        actor_id=actor_id,
                    )
                committed = True
            acknowledged = True
    except TransactionOutcomeUnknownError as exc:
        raise ArtifactImportOutcomeUnknown(
            "artifact import outcome is unknown; inspect durable state before retrying."
        ) from exc
    except _ARTIFACT_OPERATION_ERRORS:
        if committed:
            raise ArtifactImportOutcomeUnknown(
                "artifact import acknowledgement is unavailable; inspect before retrying."
            ) from None
        raise ArtifactImportError("artifact graph could not be recorded.") from None
    except Exception:
        if committed:
            raise ArtifactImportOutcomeUnknown(
                "artifact import acknowledgement is unavailable; inspect before retrying."
            ) from None
        raise

    return ArtifactImportResult(
        app_home=app_home,
        command_name=ARTIFACT_IMPORT_COMMAND,
        command_origin=normalized_origin,
        artifact_id=graph.artifact.id,
        version_id=graph.version.id,
        content_object_id=stored_object.object_id.value,
        content_size_bytes=stored_object.size_bytes,
        artifact_version_relation_id=graph.artifact_version_relation.id,
        version_content_relation_id=graph.version_content_relation.id,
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


@contextmanager
def artifact_storage_scope(app_home, storage_provider=None, *, preserve_result=None):
    try:
        with conversation_storage_scope(
            app_home, storage_provider, preserve_result=preserve_result
        ) as provider:
            yield provider
    except CoreStorageUnavailable:
        raise ArtifactImportError("Selected artifact storage is unavailable.") from None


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
