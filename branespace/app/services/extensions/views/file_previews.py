"""Read-only presentation of exact attached and acquired versions in one conversation."""

from contextlib import suppress
from dataclasses import dataclass

from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
from branespace.app.services.agents.sessions.personal.artifacts import require_private_attachments
from branespace.app.services.agents.sessions.personal.storage import RECORDED_PERSONAL_TURN_PROFILES
from branespace.app.services.agents.sessions.projections.acquired_artifacts import (
    read_acquired_artifacts,
)
from branespace.app.services.extensions.views.catalog import activated_plugin_view_type_value
from branespace.app.services.extensions.views.conversation_source import ConversationViewSource
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnAttachment
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
)

_RELEASE = (
    "declaring_plugin_id",
    "plugin_version",
    "view_type_id",
    "declaration_digest",
    "manifest_digest",
    "activation_lifecycle_revision",
    "runtime_artifact_revision",
)


def _matches_metadata(subject, item):
    name = item.display_name
    return (
        0 < len(name) <= 255
        and name.isprintable()
        and "/" not in name
        and "\\" not in name
        and name.lower().endswith(subject.extensions)
        and item.media_type in (subject.media_type, "application/octet-stream")
        and len(subject.magic) <= item.size_bytes <= subject.max_bytes
    )


@dataclass(frozen=True)
class _File:
    conversation_id: str
    turn_id: str
    item: AgentSessionTurnAttachment
    captured_at: str
    views: tuple

    def renderer(self, content):
        matches = [
            view
            for view in self.views
            if content.startswith(view.subject_access[0].magic.encode("ascii"))
        ]
        return matches[0] if len(matches) == 1 else None

    def offer(self, renderer):
        return {
            "conversation_id": self.conversation_id,
            "turn_id": self.turn_id,
            "version_id": self.item.artifact_version_id,
            "name": self.item.display_name,
            "media_type": renderer.subject_access[0].media_type,
            "size_bytes": self.item.size_bytes,
            "sha256": self.item.content_object_id,
            "captured_at": self.captured_at,
            "view": activated_plugin_view_type_value(renderer),
        }


class FilePreviewService(ConversationViewSource):
    def _files(self, conversation_id, turn_ids, version_id=None):
        with self.storage_provider.session(readonly=True) as session, session.read_snapshot():
            principal = self._require_current(session)
            if self._require_conversation(session, conversation_id).archived:
                return []
            views = self._views(session, 7)
            if not views:
                return []
            turns = session.personal_turns.get_many(
                tuple(turn_ids),
                conversation_id=conversation_id,
                principal_scope=principal,
                allowed_profiles=RECORDED_PERSONAL_TURN_PROFILES,
            )
            files = []
            for turn in turns:
                if turn is None or turn.conversation_id != conversation_id:
                    continue
                attached = turn.attachments
                acquired = ()
                if not any(a.artifact_version_id == version_id for a in attached):
                    # Explicit attachments have independent custody evidence.
                    with suppress(AgentSessionUnavailable):
                        acquired = read_acquired_artifacts(
                            app_home=self.home,
                            record=turn,
                            storage=session,
                            principal_scope=principal,
                        )
                for item in (*attached, *acquired):
                    if version_id is not None and item.artifact_version_id != version_id:
                        continue
                    matches = tuple(
                        v for v in views if _matches_metadata(v.subject_access[0], item)
                    )
                    if not matches:
                        continue
                    if item in attached:
                        try:
                            require_private_attachments(
                                self.home, session, principal, (item,), record=turn
                            )
                        except AgentSessionUnavailable:
                            continue
                    version = session.branes.get_brane(item.artifact_version_id)
                    files.append(
                        _File(conversation_id, turn.turn_id, item, version.created_at, matches)
                    )
            return files

    def _content(self, file):
        content = LocalObjectStore(root=self.home / "objects").get_bounded(
            ObjectId(file.item.content_object_id), max_bytes=file.item.size_bytes
        )
        if content is None or len(content) != file.item.size_bytes:
            raise ObjectStoreIntegrityError("Saved file content is unavailable.")
        return content

    def offers(self, *, conversation_id, turn_ids):
        if not 1 <= len(turn_ids) <= 8 or len(set(turn_ids)) != len(turn_ids):
            raise ValueError("Invalid preview turn selection.")
        offers = {}
        for file in self._files(conversation_id, turn_ids):
            version_id = file.item.artifact_version_id
            if version_id not in offers:
                try:
                    renderer = file.renderer(self._content(file))
                except OSError, ObjectNotFoundError, ObjectStoreIntegrityError:
                    continue
                if renderer is not None:
                    offers[version_id] = file.offer(renderer)
        return {"schema_version": 1, "items": list(offers.values())}

    def read(self, *, conversation_id, turn_id, version_id, sha256, view):
        files = self._files(conversation_id, (turn_id,), version_id)
        if len(files) != 1 or files[0].item.content_object_id != sha256:
            raise ValueError("Saved file version is unavailable.")
        file = files[0]
        content = self._content(file)
        renderer = file.renderer(content)
        if renderer is None or view != {key: getattr(renderer, key) for key in _RELEASE}:
            raise ValueError("File preview release is unavailable.")
        if self._files(conversation_id, (turn_id,), version_id) != files:
            raise ValueError("File preview changed during read.")
        return content
