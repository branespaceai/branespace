"""Fixed, same-origin HTTP operations for one accepted plugin preparation."""

from collections.abc import Callable
from urllib.parse import urlsplit

from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, Response

MONITOR_PREFIX = "/api/v1/plugins/record-preparation/"
MONITOR_ACTIONS = frozenset({"status", "stop", "resume", "claim"})
_NO_STORE = {"Cache-Control": "no-store"}


def preparation_monitor_error(status: int) -> Response:
    return Response(status_code=status, headers=_NO_STORE)


async def preparation_monitor_token(
    request: Request, *, listener_host: str, shell_origin: str
) -> str | Response:
    """Check the complete browser/proxy tuple before admitting the request body."""
    path = request.scope["path"]
    if (
        not path.startswith(MONITOR_PREFIX)
        or path[len(MONITOR_PREFIX) :] not in MONITOR_ACTIONS
        or request.scope.get("raw_path") != path.encode("utf-8")
        or request.scope["query_string"]
    ):
        return preparation_monitor_error(404)
    if request.method != "POST":
        return preparation_monitor_error(405)
    headers = request.headers
    authorization = headers.getlist("authorization")
    if (
        request.client is None
        or request.client.host != "127.0.0.1"
        or headers.getlist("host") != [listener_host]
        or headers.getlist("branespace-shell-host") != [urlsplit(shell_origin).netloc]
        or headers.getlist("origin") != [shell_origin]
        or len(authorization) != 1
        or not authorization[0].startswith("Bearer ")
    ):
        return preparation_monitor_error(401)
    token = authorization[0][7:]
    if (
        len(token) != 43
        or not token.isascii()
        or not token.replace("-", "a").replace("_", "a").isalnum()
    ):
        return preparation_monitor_error(401)
    if (
        headers.getlist("content-length") not in ([], ["0"])
        or headers.getlist("transfer-encoding")
        or headers.getlist("content-encoding")
    ):
        return preparation_monitor_error(400)
    try:
        async for chunk in request.stream():
            if chunk:
                return preparation_monitor_error(400)
    except ClientDisconnect:
        return preparation_monitor_error(400)
    return token


def create_preparation_monitor_app(
    *,
    listener_host: str,
    shell_origin: str,
    authorize: Callable,
    action: Callable,
    claim: Callable | None = None,
):
    """The offline listener accepts no ordinary Core work or general credentials."""

    async def app(scope, receive, send):
        request = Request(scope, receive)
        if not scope["path"].startswith(MONITOR_PREFIX):
            # Match the Shell proxy's ordinary outage so an unpaired sibling
            # page retains its durable binding throughout the offline interval.
            response = Response(
                "Core is unavailable.", status_code=502, media_type="text/plain", headers=_NO_STORE
            )
        else:
            proof = await preparation_monitor_token(
                request, listener_host=listener_host, shell_origin=shell_origin
            )
            if isinstance(proof, Response):
                response = proof
            elif scope["path"] == MONITOR_PREFIX + "claim":
                reply = await run_in_threadpool(claim, proof) if claim is not None else None
                response = (
                    preparation_monitor_error(404)
                    if reply is None
                    else JSONResponse(reply, headers=_NO_STORE)
                )
            elif not await run_in_threadpool(authorize, proof):
                response = preparation_monitor_error(401)
            else:
                ids = request.headers.getlist("idempotency-key")
                result = action(
                    scope["path"][len(MONITOR_PREFIX) :],
                    ids[0] if len(ids) == 1 else None,
                )
                response = (
                    preparation_monitor_error(409)
                    if result is None
                    else JSONResponse(result, headers=_NO_STORE)
                )
        await response(scope, receive, send)

    return app
