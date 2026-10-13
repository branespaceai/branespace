"""Local Shell access to one explicitly joined service context."""

from typing import Protocol


class LocalManagedConversationError(ValueError):
    def __init__(self, code="unavailable"):
        self.code = code
        super().__init__(code)


class LocalManagedConversationEndpoint(Protocol):
    def accepts_origin(self, origin: str) -> bool: ...

    async def check_artifact_upload(self, *, context_id: str) -> None: ...

    async def import_artifact(
        self,
        *,
        context_id: str,
        operation_id: str,
        content: bytes,
        display_name: str,
        media_type: str | None,
    ) -> dict: ...

    async def inspect_artifact_import(self, *, context_id: str, operation_id: str) -> dict: ...

    async def artifact_content(
        self, *, context_id: str, artifact_id: str, version_id: str
    ) -> bytes: ...

    async def inspect_operation(self, *, context_id: str, operation_id: str) -> dict: ...

    async def inspect_metadata_operation(
        self, *, context_id: str, operation_id: str, action: str, conversation_id: str | None
    ) -> dict: ...

    async def query(self, *, context_id: str, limit: int, include_archived: bool) -> dict: ...

    async def create(self, *, context_id: str, operation_id: str) -> dict: ...

    async def get(self, *, context_id: str, conversation_id: str) -> dict: ...

    async def send(self, *, context_id: str, conversation_id: str, **values) -> dict: ...

    async def history(
        self, *, context_id: str, conversation_id: str, before_sequence: int | None
    ) -> dict: ...

    async def rename(
        self, *, context_id: str, conversation_id: str, title: str, operation_id: str
    ) -> dict: ...

    async def archive(
        self, *, context_id: str, conversation_id: str, operation_id: str
    ) -> dict: ...

    async def restore(
        self, *, context_id: str, conversation_id: str, operation_id: str
    ) -> dict: ...

    async def delete(self, *, context_id: str, conversation_id: str, operation_id: str) -> dict: ...

    async def presets(
        self, *, context_id: str, limit: int, after_preset_id: str | None
    ) -> dict: ...
