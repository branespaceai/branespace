"""Operation-bound, paged focus and assessment reads for relevance providers."""

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from branespace.app.services.agents.conversations.messages.content import (
    MessageContentReader,
    message_content_batch,
)
from branespace.kernel.domain.relevance.message_source import MESSAGE_SOURCE_AUTHORITY_ID
from branespace.kernel.domain.relevance.query_v1 import (
    MAX_RELEVANCE_QUERY_TEXT_CHARACTERS,
    MAX_RELEVANCE_QUERY_TEXT_UTF8_BYTES,
)
from branespace.kernel.domain.substrate.feedback import CONTEXT_USEFULNESS
from branespace.kernel.domain.substrate.message_content import message_content_payload_from_bytes
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission

from ..query.focus import RelevanceCompletedFocusEmpty, read_completed_relevance_focus
from ..query.response_validation import RelevanceQueryOperationAuthority
from .storage import (
    relevance_source_read,
    require_relevance_storage_provider,
    runtime_relevance_storage_binding,
)


class _ArchivedFocusRead(BaseException):
    """Host cancellation crosses ordinary provider error handlers to close the read."""

    def __init__(self, key: object):
        super().__init__()
        self.key = key


class RelevanceQuerySourceAccess:
    def __init__(
        self,
        *,
        app_home: Path,
        focus: Mapping[str, Any],
        query: Mapping[str, Any],
        require_authority: Callable[[], bool],
        target_authority_id: str,
        storage_provider,
        expected_history=None,
        mounted_runtime=None,
        archive_stop: object | None = None,
    ) -> None:
        if mounted_runtime is not None:
            storage_provider, expected_history = runtime_relevance_storage_binding(
                mounted_runtime,
                app_home,
                provider=storage_provider,
                expected_history=expected_history,
            )
        self._home = app_home
        self._focus = dict(focus)
        self._query = dict(query)
        self._require_authority = require_authority
        self._archive_stop = archive_stop
        self._target_authority_id = target_authority_id
        self._storage_provider = require_relevance_storage_provider(storage_provider)
        if type(expected_history) is CoreHistoryAdmission:
            # This inert handle grants no read authority. Actual page reads
            # establish conversation ownership inside their selected snapshot.
            self._history = expected_history
        else:
            with relevance_source_read(
                provider=self._storage_provider,
                expected_history=expected_history,
            ) as owner:
                owner.require_owned_conversation(self._focus["conversation_brane_id"])
                self._history = owner.history

    def _storage(self):
        return relevance_source_read(
            provider=self._storage_provider,
            expected_history=self._history,
        )

    def focus_is_archived(self) -> bool:
        """Identify an expected skip after the host's currentness check failed."""
        if not self._require_authority():
            return False
        with self._storage() as owner, owner.snapshot():
            return self._archived_in(owner)

    def _archived_in(self, owner) -> bool:
        conversation = owner.conversations.get_private_session(
            self._focus["conversation_brane_id"], owner.principal
        )
        return conversation is not None and conversation.archived

    def _require_current(self, owner=None) -> None:
        if owner is None and type(self._require_authority) is RelevanceQueryOperationAuthority:
            with self._storage() as selected:
                self._require_current(selected)
            if not self._require_authority.local():
                raise ValueError("relevance source authority expired")
            return
        current_authority = (
            self._require_authority.in_snapshot(owner)
            if owner is not None
            and type(self._require_authority) is RelevanceQueryOperationAuthority
            else self._require_authority()
        )
        if not current_authority:
            raise ValueError("relevance source authority expired")
        try:
            current = read_completed_relevance_focus(
                focus_session_id=self._focus["conversation_brane_id"],
                focus_turn_id=None,
                storage_provider=self._storage_provider,
                expected_history=self._history,
                source_storage=owner,
            )
        except RelevanceCompletedFocusEmpty:
            if self._archive_stop is not None and (
                self._archived_in(owner) if owner is not None else self.focus_is_archived()
            ):
                raise _ArchivedFocusRead(self._archive_stop) from None
            raise
        if current.context_focus != self._focus or current.authority_query != self._query:
            raise ValueError("relevance focus changed")

    def read_focus_page(
        self, *, after: str = "", limit: int = 128, include_text: bool = False
    ) -> dict[str, Any]:
        if type(after) is not str or len(after) > 128 or type(include_text) is not bool:
            raise ValueError("relevance focus cursor is invalid")
        grouped = type(self._require_authority) is RelevanceQueryOperationAuthority
        if not grouped:
            self._require_current()
        with self._storage() as owner, owner.snapshot():
            if grouped:
                self._require_current(owner)
            owner.require_owned_conversation(self._focus["conversation_brane_id"])
            page = owner.messages.focus_page(
                self._focus["conversation_brane_id"], after=after, limit=limit
            )
            items = []
            total_bytes = 0
            consumed = ""
            selectors = (
                tuple((message.message_id, message.content_object_id) for message in page)
                if include_text
                else ()
            )
            with message_content_batch(owner.session.structured_content, selectors) as objects:
                for message in page:
                    item = {
                        "reference": message.reference,
                        "content_object_id": message.content_object_id,
                    }
                    if include_text:
                        raw = MessageContentReader(objects, message.message_id).get_bounded(
                            ObjectId(message.content_object_id),
                            max_bytes=1_048_576,
                        )
                        if raw is None:
                            raise ValueError("relevance focus content is unavailable")
                        content = message_content_payload_from_bytes(raw)
                        text = "\n\n".join(block["text"] for block in content["blocks"])
                        size = len(text.encode("utf-8"))
                        if (
                            len(text) > MAX_RELEVANCE_QUERY_TEXT_CHARACTERS
                            or size > MAX_RELEVANCE_QUERY_TEXT_UTF8_BYTES
                        ):
                            raise ValueError("relevance focus message exceeds the material bound")
                        if items and total_bytes + size > MAX_RELEVANCE_QUERY_TEXT_UTF8_BYTES:
                            break
                        item["text"] = text
                        total_bytes += size
                    items.append(item)
                    consumed = message.message_id
            has_more = self._continuation_in_snapshot(owner, consumed)
        if has_more is None:
            with self._storage() as owner, owner.snapshot():
                owner.require_owned_conversation(self._focus["conversation_brane_id"])
                has_more = bool(
                    consumed
                    and owner.messages.focus_page(
                        self._focus["conversation_brane_id"],
                        after=consumed,
                        limit=1,
                    )
                )
        self._require_current()
        return {
            "items": items,
            "next_cursor": consumed if has_more else None,
            "message_count": self._query["snapshot"]["message_count"],
        }

    def _continuation_in_snapshot(self, owner, consumed):
        return self._coherent_continuation(owner, consumed)

    def _coherent_continuation(self, owner, consumed):
        return bool(
            consumed
            and owner.messages.focus_page(
                self._focus["conversation_brane_id"],
                after=consumed,
                limit=1,
            )
        )

    def read_feedback_page(self, *, after: str = "", limit: int = 256) -> dict[str, Any]:
        grouped = type(self._require_authority) is RelevanceQueryOperationAuthority
        if not grouped:
            self._require_current()
        with self._storage() as owner, owner.snapshot():
            if grouped:
                self._require_current(owner)
            owner.require_owned_conversation(self._focus["conversation_brane_id"])
            page = owner.feedback.context_page(
                actor_id="local.node.operator",
                authority_id=MESSAGE_SOURCE_AUTHORITY_ID,
                brane_id=self._focus["conversation_brane_id"],
                kind=CONTEXT_USEFULNESS,
                after=after,
                limit=limit,
            )
        self._require_current()
        return {
            "items": [
                item.payload()
                for item in page
                if item.command.target.authority_id == self._target_authority_id
            ],
            "next_cursor": page[-1].assessment_id if len(page) == limit else None,
            "revision": self._query["snapshot"]["feedback_revision"],
        }
