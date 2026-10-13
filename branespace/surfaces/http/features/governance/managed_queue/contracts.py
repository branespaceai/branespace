from typing import Protocol


class LocalManagedQueueEndpoint(Protocol):
    def accepts_origin(self, origin: str) -> bool: ...

    async def query(self, *, context_id: str, conversation_id: str) -> dict: ...

    async def detail(self, *, context_id: str, conversation_id: str, input_id: str) -> dict: ...

    async def recipient(
        self, *, context_id: str, conversation_id: str, preset_id: str, preset_revision: str
    ) -> dict: ...

    async def enqueue(
        self,
        *,
        context_id: str,
        conversation_id: str,
        input_id: str,
        preset_id: str,
        preset_revision: str,
        text_blocks: list[str],
        attachments: list[dict],
        attachment_egress_confirmed: bool,
        attachment_recipient_digest: str | None,
    ) -> dict: ...

    async def edit(
        self,
        *,
        context_id: str,
        conversation_id: str,
        input_id: str,
        expected_revision: int,
        text_blocks: list[str],
    ) -> dict: ...

    async def reorder(
        self,
        *,
        context_id: str,
        conversation_id: str,
        input_id: str,
        expected_revision: int,
        direction: str,
    ) -> dict: ...

    async def remove(
        self,
        *,
        context_id: str,
        conversation_id: str,
        input_id: str,
        expected_revision: int,
    ) -> dict: ...

    async def control(
        self,
        *,
        context_id: str,
        conversation_id: str,
        expected_revision: int,
        paused: bool,
    ) -> dict: ...
