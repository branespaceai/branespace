from __future__ import annotations

from typing import Any
from unittest.mock import patch

from branespace.app.server.application.main import create_server_app


def create_server_app_with_local_secret(**kwargs: Any) -> Any:
    with patch(
        "branespace.app.server.application.main.generate_local_http_command_authority_token",
        return_value="local-secret",
    ):
        return create_server_app(**kwargs)
