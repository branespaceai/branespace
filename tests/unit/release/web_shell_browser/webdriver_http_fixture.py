"""HTTP response fixtures for the W3C WebDriver client tests."""

import json
from functools import partial
from unittest.mock import patch

from tools.web_shell_browser_support import protocol

patch_http_exchange = partial(patch.object, protocol, "_run_http_exchange", autospec=True)


def json_response(value: object, *, status: int = 200) -> protocol._HttpExchange:
    return protocol._HttpExchange(
        status=status,
        content_type="application/json",
        body=json.dumps({"value": value}, separators=(",", ":")).encode(),
    )


def scripted_http_exchanges(exchanges):
    return patch_http_exchange(
        side_effect=(json_response(response) for _method, _path, response in exchanges)
    )
