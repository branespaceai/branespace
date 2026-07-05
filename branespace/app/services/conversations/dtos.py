from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class TextMessageCreationResult:
    app_home: Path
    command_name: str
    command_origin: str
    content_schema_id: str
    conversation_id: str
    message_id: str
    content_object_id: str
    content_size_bytes: int
    conversation_message_relation_id: str
    message_content_relation_id: str
