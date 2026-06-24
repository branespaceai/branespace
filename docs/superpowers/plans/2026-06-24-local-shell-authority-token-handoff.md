# Local Shell Authority Token Handoff Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the ADR-042 one-time local shell authority handoff so the trusted Web Shell can redeem a host-issued handoff code for the process-local local HTTP command authority token.

**Architecture:** Keep the handoff process-local and memory-only. Add one transport-neutral app-service command, one thin HTTP route, app/server wiring, an optional CLI launch URL print path, and a shell/web memory-only bootstrap helper. No database, event ledger, plugin, provider, settings, command admission, job/run, streaming, or frontend capability invocation UI is added.

**Tech Stack:** Python 3.13, FastAPI, Pydantic, unittest, SolidJS/TypeScript, Vite, ruff.

---

## File Structure

- Create `branespace/app/services/shell_authority_handoff/__init__.py`: public exports for the handoff app-service package.
- Create `branespace/app/services/shell_authority_handoff/dtos.py`: transport-neutral result DTOs, state constants, and validation helper.
- Create `branespace/app/services/shell_authority_handoff/commands.py`: in-memory handoff code generation, TTL tracking, and single-use redemption logic.
- Create `branespace/app/server/shell_authority_handoff.py`: app/server projection adapter from app-service DTOs to HTTP contract projections.
- Modify `branespace/app/server/main.py`: wire the handoff service to the existing generated authority token and add optional shell launch URL output support.
- Modify `branespace/app/cli/main.py`: add optional `branespace serve --shell-url <url>` forwarding to server composition.
- Create `branespace/surfaces/http/contracts/shell_authority_handoff.py`: framework-neutral protocol and projection for the handoff route.
- Modify `branespace/surfaces/http/contracts/services.py`: add an optional `shell_authority_handoff_command`.
- Create `branespace/surfaces/http/schemas/shell_authority_handoff.py`: strict Pydantic request and bounded success response.
- Create `branespace/surfaces/http/routes/shell_authority_handoff.py`: thin `POST /api/v1/shell/authority-handoff` route.
- Modify `branespace/surfaces/http/application/asgi.py`: mount the new route.
- Create `tests/test_shell_authority_handoff.py`: app-service tests for generation, validation, TTL, and single-use behavior.
- Create `tests/test_http_shell_authority_handoff.py`: HTTP route, server wiring, no-home side-effect, and launch URL tests.
- Modify `tests/test_architecture.py`: admit exactly one additional mutating route and add route/service/shell storage guards.
- Modify `tests/test_http_command_authority.py`: update the mutating route composition assertion to expect the handoff POST route as the only second mutating route.
- Modify `shell/web/src/bridge/apiClient.ts`: add a narrow JSON POST helper.
- Create `shell/web/src/contracts/shellAuthority.ts`: browser-side typed handoff response contract.
- Create `shell/web/src/bridge/shellAuthorityClient.ts`: redeem the handoff code and parse the bounded response.
- Create `shell/web/src/host/shellAuthority.ts`: read `#branespace_handoff=...`, redeem once, clear the fragment, and keep the bearer token only in module memory.
- Modify `shell/web/src/host/ShellRoot.tsx`: trigger memory-only handoff bootstrap on mount without changing visible UI.
- Modify `shell/web/README.md`: document the optional trusted launch URL flow without exposing the authority token.
- Modify `docs/adr/ADR-042-local-shell-authority-token-handoff.md`: mark the approved ADR as `Accepted`.

---

### Task 1: In-Memory Handoff App Service

**Files:**
- Create: `branespace/app/services/shell_authority_handoff/__init__.py`
- Create: `branespace/app/services/shell_authority_handoff/dtos.py`
- Create: `branespace/app/services/shell_authority_handoff/commands.py`
- Test: `tests/test_shell_authority_handoff.py`

- [ ] **Step 1: Write the failing app-service tests**

Create `tests/test_shell_authority_handoff.py`:

```python
from __future__ import annotations

import unittest

from branespace.app.services.shell_authority_handoff import (
    HANDOFF_AUTHORIZATION_SCHEME,
    InMemoryShellAuthorityHandoffCommand,
    generate_shell_authority_handoff_code,
)


class FakeClock:
    def __init__(self, value: float) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value


class ShellAuthorityHandoffTests(unittest.TestCase):
    def test_generated_handoff_code_is_non_empty_unpadded_and_url_safe(self) -> None:
        code = generate_shell_authority_handoff_code()

        self.assertIsInstance(code, str)
        self.assertEqual(code, code.strip())
        self.assertGreaterEqual(len(code), 32)
        self.assertNotRegex(code, r"\s")

    def test_valid_handoff_code_redeems_once_without_exposing_code_in_result_repr(self) -> None:
        command = InMemoryShellAuthorityHandoffCommand(
            authority_token="local-secret",
            handoff_code="handoff-secret",
            ttl_seconds=300,
            now=FakeClock(100.0),
        )

        first = command.redeem(handoff_code="handoff-secret")
        second = command.redeem(handoff_code="handoff-secret")

        self.assertEqual(first.result_state, "redeemed")
        self.assertEqual(first.result_reason, "shell authority handoff redeemed.")
        self.assertEqual(first.authorization_scheme, HANDOFF_AUTHORIZATION_SCHEME)
        self.assertEqual(first.authority_token, "local-secret")
        self.assertNotIn("local-secret", repr(first))
        self.assertNotIn("handoff-secret", repr(first))
        self.assertEqual(second.result_state, "consumed")
        self.assertEqual(second.result_reason, "shell authority handoff was already consumed.")
        self.assertIsNone(second.authority_token)

    def test_invalid_handoff_code_returns_bounded_failure_without_consuming_valid_code(
        self,
    ) -> None:
        command = InMemoryShellAuthorityHandoffCommand(
            authority_token="local-secret",
            handoff_code="handoff-secret",
            ttl_seconds=300,
            now=FakeClock(100.0),
        )

        invalid = command.redeem(handoff_code="wrong-secret")
        valid = command.redeem(handoff_code="handoff-secret")

        self.assertEqual(invalid.result_state, "invalid")
        self.assertEqual(invalid.result_reason, "shell authority handoff rejected.")
        self.assertIsNone(invalid.authority_token)
        self.assertNotIn("wrong-secret", repr(invalid))
        self.assertEqual(valid.result_state, "redeemed")
        self.assertEqual(valid.authority_token, "local-secret")

    def test_expired_handoff_code_cannot_be_redeemed(self) -> None:
        clock = FakeClock(100.0)
        command = InMemoryShellAuthorityHandoffCommand(
            authority_token="local-secret",
            handoff_code="handoff-secret",
            ttl_seconds=10,
            now=clock,
        )
        clock.value = 111.0

        result = command.redeem(handoff_code="handoff-secret")

        self.assertEqual(result.result_state, "expired")
        self.assertEqual(result.result_reason, "shell authority handoff expired.")
        self.assertIsNone(result.authority_token)

    def test_empty_padded_or_whitespace_codes_are_invalid_without_leaking_token(self) -> None:
        command = InMemoryShellAuthorityHandoffCommand(
            authority_token="local-secret",
            handoff_code="handoff-secret",
            ttl_seconds=300,
            now=FakeClock(100.0),
        )

        for candidate in ("", " handoff-secret", "handoff-secret ", "two words"):
            with self.subTest(candidate=candidate):
                result = command.redeem(handoff_code=candidate)

                self.assertEqual(result.result_state, "invalid")
                self.assertIsNone(result.authority_token)

    def test_constructor_rejects_invalid_authority_token_code_and_ttl(self) -> None:
        cases = (
            {"authority_token": "", "handoff_code": "handoff-secret", "ttl_seconds": 300},
            {"authority_token": "local-secret", "handoff_code": "", "ttl_seconds": 300},
            {"authority_token": "local-secret", "handoff_code": "handoff-secret", "ttl_seconds": 0},
        )

        for kwargs in cases:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                InMemoryShellAuthorityHandoffCommand(
                    authority_token=kwargs["authority_token"],
                    handoff_code=kwargs["handoff_code"],
                    ttl_seconds=kwargs["ttl_seconds"],
                    now=FakeClock(100.0),
                )


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the service tests and confirm they fail for missing package**

Run:

```bash
.venv/bin/python -m unittest tests.test_shell_authority_handoff
```

Expected: fail with an import error for `branespace.app.services.shell_authority_handoff`.

- [ ] **Step 3: Add DTOs**

Create `branespace/app/services/shell_authority_handoff/dtos.py`:

```python
from __future__ import annotations

from dataclasses import dataclass, field

HANDOFF_AUTHORIZATION_SCHEME = "Bearer"
HANDOFF_REDEEMED_STATE = "redeemed"
HANDOFF_INVALID_STATE = "invalid"
HANDOFF_EXPIRED_STATE = "expired"
HANDOFF_CONSUMED_STATE = "consumed"


class ShellAuthorityHandoffValidationError(ValueError):
    """Raised when shell authority handoff input violates invariants."""


@dataclass(frozen=True)
class ShellAuthorityHandoffResult:
    result_state: str
    result_reason: str
    authorization_scheme: str | None = None
    authority_token: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "result_state",
            require_secret_like_string("result_state", self.result_state),
        )
        object.__setattr__(
            self,
            "result_reason",
            require_unpadded_text("result_reason", self.result_reason),
        )
        if self.result_state == HANDOFF_REDEEMED_STATE:
            object.__setattr__(
                self,
                "authorization_scheme",
                require_secret_like_string(
                    "authorization_scheme",
                    self.authorization_scheme,
                ),
            )
            object.__setattr__(
                self,
                "authority_token",
                require_secret_like_string("authority_token", self.authority_token),
            )
            return
        if self.authorization_scheme is not None or self.authority_token is not None:
            raise ShellAuthorityHandoffValidationError(
                "failed shell authority handoff results must not carry authority data."
            )


def require_unpadded_text(field_name: str, value: str | None) -> str:
    if not isinstance(value, str):
        raise ShellAuthorityHandoffValidationError(f"{field_name} must be a string.")
    if not value or value != value.strip():
        raise ShellAuthorityHandoffValidationError(
            f"{field_name} must not be empty or padded."
        )
    return value


def require_secret_like_string(field_name: str, value: str | None) -> str:
    text = require_unpadded_text(field_name, value)
    if any(character.isspace() for character in text):
        raise ShellAuthorityHandoffValidationError(
            f"{field_name} must not contain whitespace."
        )
    return text
```

- [ ] **Step 4: Add the in-memory command**

Create `branespace/app/services/shell_authority_handoff/commands.py`:

```python
from __future__ import annotations

import hmac
import secrets
import time
from collections.abc import Callable

from .dtos import (
    HANDOFF_AUTHORIZATION_SCHEME,
    HANDOFF_CONSUMED_STATE,
    HANDOFF_EXPIRED_STATE,
    HANDOFF_INVALID_STATE,
    HANDOFF_REDEEMED_STATE,
    ShellAuthorityHandoffResult,
    ShellAuthorityHandoffValidationError,
    require_secret_like_string,
)

DEFAULT_SHELL_AUTHORITY_HANDOFF_TTL_SECONDS = 300
SHELL_AUTHORITY_HANDOFF_CODE_BYTES = 32


class InMemoryShellAuthorityHandoffCommand:
    def __init__(
        self,
        *,
        authority_token: str,
        handoff_code: str | None = None,
        ttl_seconds: int = DEFAULT_SHELL_AUTHORITY_HANDOFF_TTL_SECONDS,
        now: Callable[[], float] | None = None,
    ) -> None:
        self._authority_token = require_secret_like_string("authority_token", authority_token)
        self._handoff_code = require_secret_like_string(
            "handoff_code",
            handoff_code or generate_shell_authority_handoff_code(),
        )
        self._ttl_seconds = require_positive_ttl_seconds(ttl_seconds)
        self._now = now or time.monotonic
        self._expires_at = self._now() + self._ttl_seconds
        self._consumed = False

    @property
    def handoff_code(self) -> str:
        return self._handoff_code

    def redeem(self, *, handoff_code: str) -> ShellAuthorityHandoffResult:
        try:
            candidate = require_secret_like_string("handoff_code", handoff_code)
        except ShellAuthorityHandoffValidationError:
            return invalid_handoff_result()

        if not hmac.compare_digest(candidate, self._handoff_code):
            return invalid_handoff_result()
        if self._consumed:
            return ShellAuthorityHandoffResult(
                result_state=HANDOFF_CONSUMED_STATE,
                result_reason="shell authority handoff was already consumed.",
            )
        if self._now() > self._expires_at:
            return ShellAuthorityHandoffResult(
                result_state=HANDOFF_EXPIRED_STATE,
                result_reason="shell authority handoff expired.",
            )

        self._consumed = True
        return ShellAuthorityHandoffResult(
            result_state=HANDOFF_REDEEMED_STATE,
            result_reason="shell authority handoff redeemed.",
            authorization_scheme=HANDOFF_AUTHORIZATION_SCHEME,
            authority_token=self._authority_token,
        )


def invalid_handoff_result() -> ShellAuthorityHandoffResult:
    return ShellAuthorityHandoffResult(
        result_state=HANDOFF_INVALID_STATE,
        result_reason="shell authority handoff rejected.",
    )


def generate_shell_authority_handoff_code() -> str:
    return secrets.token_urlsafe(SHELL_AUTHORITY_HANDOFF_CODE_BYTES)


def require_positive_ttl_seconds(value: int) -> int:
    if not isinstance(value, int) or value <= 0:
        raise ShellAuthorityHandoffValidationError(
            "ttl_seconds must be a positive integer."
        )
    return value
```

- [ ] **Step 5: Export the service package**

Create `branespace/app/services/shell_authority_handoff/__init__.py`:

```python
from __future__ import annotations

from .commands import (
    DEFAULT_SHELL_AUTHORITY_HANDOFF_TTL_SECONDS,
    InMemoryShellAuthorityHandoffCommand,
    generate_shell_authority_handoff_code,
)
from .dtos import (
    HANDOFF_AUTHORIZATION_SCHEME,
    HANDOFF_CONSUMED_STATE,
    HANDOFF_EXPIRED_STATE,
    HANDOFF_INVALID_STATE,
    HANDOFF_REDEEMED_STATE,
    ShellAuthorityHandoffResult,
    ShellAuthorityHandoffValidationError,
)

__all__ = [
    "DEFAULT_SHELL_AUTHORITY_HANDOFF_TTL_SECONDS",
    "HANDOFF_AUTHORIZATION_SCHEME",
    "HANDOFF_CONSUMED_STATE",
    "HANDOFF_EXPIRED_STATE",
    "HANDOFF_INVALID_STATE",
    "HANDOFF_REDEEMED_STATE",
    "InMemoryShellAuthorityHandoffCommand",
    "ShellAuthorityHandoffResult",
    "ShellAuthorityHandoffValidationError",
    "generate_shell_authority_handoff_code",
]
```

- [ ] **Step 6: Run the service tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_shell_authority_handoff
```

Expected: all tests pass.

- [ ] **Step 7: Commit Task 1**

```bash
git add branespace/app/services/shell_authority_handoff tests/test_shell_authority_handoff.py
git commit -m "Add shell authority handoff service"
```

---

### Task 2: HTTP Handoff Contract And Route

**Files:**
- Create: `branespace/surfaces/http/contracts/shell_authority_handoff.py`
- Modify: `branespace/surfaces/http/contracts/services.py`
- Create: `branespace/surfaces/http/schemas/shell_authority_handoff.py`
- Create: `branespace/surfaces/http/routes/shell_authority_handoff.py`
- Modify: `branespace/surfaces/http/application/asgi.py`
- Test: `tests/test_http_shell_authority_handoff.py`

- [ ] **Step 1: Write failing HTTP route tests**

Create `tests/test_http_shell_authority_handoff.py`:

```python
from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from branespace.kernel.domain.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.contracts.shell_authority_handoff import (
    ShellAuthorityHandoffProjection,
)
from branespace.surfaces.http.contracts.services import HttpServices
from tests.test_http_status import StaticStatusService


class StubShellAuthorityHandoffCommand:
    def __init__(self, projection: ShellAuthorityHandoffProjection) -> None:
        self.projection = projection
        self.received_codes: list[str] = []

    def redeem(self, *, handoff_code: str) -> ShellAuthorityHandoffProjection:
        self.received_codes.append(handoff_code)
        return self.projection


class HttpShellAuthorityHandoffTests(unittest.TestCase):
    def test_route_returns_bounded_success_projection(self) -> None:
        command = StubShellAuthorityHandoffCommand(
            ShellAuthorityHandoffProjection(
                result_state="redeemed",
                result_reason="shell authority handoff redeemed.",
                authorization_scheme="Bearer",
                authority_token="local-secret",
            )
        )
        client = TestClient(app_for_command(command))

        response = client.post(
            "/api/v1/shell/authority-handoff",
            json={"handoff_code": "handoff-secret"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "authorization_scheme": "Bearer",
                "authority_token": "local-secret",
            },
        )
        self.assertEqual(command.received_codes, ["handoff-secret"])
        self.assertNotIn("handoff-secret", response.text)

    def test_invalid_handoff_projection_maps_to_401_without_secret_echo(self) -> None:
        client = TestClient(
            app_for_command(
                StubShellAuthorityHandoffCommand(
                    ShellAuthorityHandoffProjection(
                        result_state="invalid",
                        result_reason="shell authority handoff rejected.",
                    )
                )
            )
        )

        response = client.post(
            "/api/v1/shell/authority-handoff",
            json={"handoff_code": "wrong-secret"},
        )

        self.assertEqual(response.status_code, 401)
        self.assertNotIn("wrong-secret", response.text)
        self.assertNotIn("local-secret", response.text)

    def test_consumed_handoff_projection_maps_to_410_without_token_echo(self) -> None:
        client = TestClient(
            app_for_command(
                StubShellAuthorityHandoffCommand(
                    ShellAuthorityHandoffProjection(
                        result_state="consumed",
                        result_reason="shell authority handoff was already consumed.",
                    )
                )
            )
        )

        response = client.post(
            "/api/v1/shell/authority-handoff",
            json={"handoff_code": "handoff-secret"},
        )

        self.assertEqual(response.status_code, 410)
        self.assertNotIn("local-secret", response.text)

    def test_authority_token_in_request_body_is_not_accepted(self) -> None:
        command = StubShellAuthorityHandoffCommand(
            ShellAuthorityHandoffProjection(
                result_state="redeemed",
                result_reason="shell authority handoff redeemed.",
                authorization_scheme="Bearer",
                authority_token="local-secret",
            )
        )
        client = TestClient(app_for_command(command))

        response = client.post(
            "/api/v1/shell/authority-handoff",
            json={
                "handoff_code": "handoff-secret",
                "authority_token": "local-secret",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(command.received_codes, [])
        self.assertNotIn("local-secret", response.text)
        self.assertNotIn("handoff-secret", response.text)

    def test_malformed_or_invalid_request_shape_returns_bounded_400(self) -> None:
        command = StubShellAuthorityHandoffCommand(
            ShellAuthorityHandoffProjection(
                result_state="redeemed",
                result_reason="shell authority handoff redeemed.",
                authorization_scheme="Bearer",
                authority_token="local-secret",
            )
        )
        client = TestClient(app_for_command(command))

        malformed = client.post("/api/v1/shell/authority-handoff", data="not-json")
        invalid_shape = client.post(
            "/api/v1/shell/authority-handoff",
            json={"handoff_code": " handoff-secret "},
        )

        self.assertEqual(malformed.status_code, 400)
        self.assertEqual(invalid_shape.status_code, 400)
        self.assertEqual(command.received_codes, [])
        self.assertNotIn("not-json", malformed.text)
        self.assertNotIn("handoff-secret", invalid_shape.text)

    def test_missing_handoff_service_returns_503(self) -> None:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        app = create_asgi_app(services=HttpServices(status_service=StaticStatusService(status)))

        response = TestClient(app).post(
            "/api/v1/shell/authority-handoff",
            json={"handoff_code": "handoff-secret"},
        )

        self.assertEqual(response.status_code, 503)
        self.assertNotIn("handoff-secret", response.text)


def app_for_command(command: object):
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            shell_authority_handoff_command=command,
        )
    )


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the HTTP tests and confirm they fail for missing route**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_shell_authority_handoff
```

Expected: fail because the handoff HTTP contract and route are not present.

- [ ] **Step 3: Add the HTTP contract**

Create `branespace/surfaces/http/contracts/shell_authority_handoff.py`:

```python
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class ShellAuthorityHandoffProjection:
    result_state: str
    result_reason: str
    authorization_scheme: str | None = None
    authority_token: str | None = field(default=None, repr=False)


class ShellAuthorityHandoffCommand(Protocol):
    def redeem(self, *, handoff_code: str) -> ShellAuthorityHandoffProjection:
        raise NotImplementedError
```

- [ ] **Step 4: Add the HTTP service dependency slot**

Modify `branespace/surfaces/http/contracts/services.py`:

```python
from branespace.surfaces.http.contracts.shell_authority_handoff import (
    ShellAuthorityHandoffCommand,
)
```

Add this field to `HttpServices`:

```python
    shell_authority_handoff_command: ShellAuthorityHandoffCommand | None = None
```

- [ ] **Step 5: Add strict request and success response schemas**

Create `branespace/surfaces/http/schemas/shell_authority_handoff.py`:

```python
from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from branespace.surfaces.http.contracts.shell_authority_handoff import (
    ShellAuthorityHandoffProjection,
)


class ShellAuthorityHandoffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    handoff_code: str


class ShellAuthorityHandoffResponse(BaseModel):
    authorization_scheme: str
    authority_token: str

    @classmethod
    def from_projection(
        cls,
        projection: ShellAuthorityHandoffProjection,
    ) -> ShellAuthorityHandoffResponse:
        if projection.authorization_scheme is None or projection.authority_token is None:
            raise ValueError("redeemed handoff projection must include authority data.")
        return cls(
            authorization_scheme=projection.authorization_scheme,
            authority_token=projection.authority_token,
        )
```

- [ ] **Step 6: Add the thin HTTP route**

Create `branespace/surfaces/http/routes/shell_authority_handoff.py`:

```python
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.shell_authority_handoff import (
    ShellAuthorityHandoffProjection,
)
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.shell_authority_handoff import (
    ShellAuthorityHandoffRequest,
    ShellAuthorityHandoffResponse,
)

router = APIRouter(prefix="/api/v1", tags=["shell-authority"])


@router.post(
    "/shell/authority-handoff",
    response_model=ShellAuthorityHandoffResponse,
)
async def post_shell_authority_handoff(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> JSONResponse:
    command = services.shell_authority_handoff_command
    if command is None:
        raise HTTPException(
            status_code=503,
            detail="Shell authority handoff service was not configured.",
        )

    body = await parse_json_body(request)
    handoff_request = validate_handoff_request(body)
    projection = command.redeem(handoff_code=handoff_request.handoff_code)
    if projection.result_state != "redeemed":
        raise HTTPException(
            status_code=status_code_for_projection(projection),
            detail=projection.result_reason,
        )

    response = ShellAuthorityHandoffResponse.from_projection(projection)
    return JSONResponse(status_code=200, content=response.model_dump(mode="json"))


async def parse_json_body(request: Request) -> object:
    try:
        return await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Malformed JSON request body.") from exc


def validate_handoff_request(body: object) -> ShellAuthorityHandoffRequest:
    try:
        request = ShellAuthorityHandoffRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=400,
            detail=sanitized_validation_errors(exc),
        ) from exc
    if (
        not request.handoff_code
        or request.handoff_code != request.handoff_code.strip()
        or any(character.isspace() for character in request.handoff_code)
    ):
        raise HTTPException(
            status_code=400,
            detail="handoff_code must not be empty, padded, or contain whitespace.",
        )
    return request


def sanitized_validation_errors(exc: ValidationError) -> list[dict[str, object]]:
    return [
        {
            "type": str(error.get("type", "value_error")),
            "loc": sanitized_error_location(error),
            "msg": str(error.get("msg", "Invalid request body.")),
        }
        for error in exc.errors()
    ]


def sanitized_error_location(error: dict[str, object]) -> tuple[object, ...]:
    if error.get("type") == "extra_forbidden":
        return ("body", "extra")
    return tuple(error.get("loc", ()))


def status_code_for_projection(projection: ShellAuthorityHandoffProjection) -> int:
    if projection.result_state in {"expired", "consumed"}:
        return 410
    return 401
```

- [ ] **Step 7: Mount the route**

Modify `branespace/surfaces/http/application/asgi.py`:

```python
from branespace.surfaces.http.routes.shell_authority_handoff import (
    router as shell_authority_handoff_router,
)
```

Add the include before read-only routers:

```python
    app.include_router(shell_authority_handoff_router)
```

- [ ] **Step 8: Run the route tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_shell_authority_handoff
```

Expected: all route-level tests pass without app/server wiring.

- [ ] **Step 9: Commit Task 2**

```bash
git add branespace/surfaces/http/contracts branespace/surfaces/http/schemas branespace/surfaces/http/routes branespace/surfaces/http/application/asgi.py tests/test_http_shell_authority_handoff.py
git commit -m "Add shell authority handoff HTTP route"
```

---

### Task 3: App/Server Wiring And Trusted Launch URL

**Files:**
- Create: `branespace/app/server/shell_authority_handoff.py`
- Modify: `branespace/app/server/main.py`
- Modify: `branespace/app/cli/main.py`
- Modify: `shell/web/README.md`
- Test: `tests/test_http_shell_authority_handoff.py`

- [ ] **Step 1: Extend tests for server wiring and launch URL behavior**

Add these imports to `tests/test_http_shell_authority_handoff.py`:

```python
import tempfile
from pathlib import Path

from branespace.app.server.main import create_server_app
from branespace.data_layer.sqlite.database.manager import database_path
```

Append these tests to `HttpShellAuthorityHandoffTests` in `tests/test_http_shell_authority_handoff.py`:

```python
    def test_create_server_app_redeems_valid_handoff_code_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            client = TestClient(
                create_server_app(
                    app_home=app_home,
                    local_http_command_authority_token="local-secret",
                    local_shell_authority_handoff_code="handoff-secret",
                )
            )

            first = client.post(
                "/api/v1/shell/authority-handoff",
                json={"handoff_code": "handoff-secret"},
            )
            second = client.post(
                "/api/v1/shell/authority-handoff",
                json={"handoff_code": "handoff-secret"},
            )

            self.assertEqual(first.status_code, 200)
            self.assertEqual(
                first.json(),
                {
                    "authorization_scheme": "Bearer",
                    "authority_token": "local-secret",
                },
            )
            self.assertNotIn("handoff-secret", first.text)
            self.assertEqual(second.status_code, 410)
            self.assertNotIn("local-secret", second.text)

    def test_create_server_app_invalid_handoff_rejects_before_home_database_access(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    local_http_command_authority_token="local-secret",
                    local_shell_authority_handoff_code="handoff-secret",
                )
            ).post(
                "/api/v1/shell/authority-handoff",
                json={"handoff_code": "wrong-secret"},
            )

            self.assertEqual(response.status_code, 401)
            self.assertFalse(app_home.exists())
            self.assertFalse(database_path(app_home).exists())
            self.assertNotIn("wrong-secret", response.text)
            self.assertNotIn("handoff-secret", response.text)
            self.assertNotIn("local-secret", response.text)

    def test_status_does_not_expose_handoff_code_or_authority_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            client = TestClient(
                create_server_app(
                    app_home=app_home,
                    local_http_command_authority_token="local-secret",
                    local_shell_authority_handoff_code="handoff-secret",
                )
            )

            response = client.get("/api/v1/status")

            self.assertEqual(response.status_code, 200)
            self.assertNotIn("handoff-secret", response.text)
            self.assertNotIn("local-secret", response.text)

    def test_shell_launch_url_contains_handoff_code_not_authority_token(self) -> None:
        from branespace.app.server.main import shell_authority_handoff_launch_url

        launch_url = shell_authority_handoff_launch_url(
            shell_url="http://127.0.0.1:5173/#old",
            handoff_code="handoff-secret",
        )

        self.assertEqual(
            launch_url,
            "http://127.0.0.1:5173/#branespace_handoff=handoff-secret",
        )
        self.assertNotIn("local-secret", launch_url)
```

- [ ] **Step 2: Run the route tests and confirm wiring failures**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_shell_authority_handoff
```

Expected: fail because `create_server_app` has no handoff keyword, no command is wired, and `shell_authority_handoff_launch_url` does not exist.

- [ ] **Step 3: Add app/server projection adapter**

Create `branespace/app/server/shell_authority_handoff.py`:

```python
from __future__ import annotations

from branespace.app.services.shell_authority_handoff import (
    ShellAuthorityHandoffResult,
)
from branespace.surfaces.http.contracts.shell_authority_handoff import (
    ShellAuthorityHandoffProjection,
)


class AppShellAuthorityHandoffCommand:
    def __init__(self, *, command: object) -> None:
        self._command = command

    def redeem(self, *, handoff_code: str) -> ShellAuthorityHandoffProjection:
        result = self._command.redeem(handoff_code=handoff_code)
        if not isinstance(result, ShellAuthorityHandoffResult):
            raise TypeError("shell authority handoff command returned an invalid result.")
        return shell_authority_handoff_projection_from_result(result)


def shell_authority_handoff_projection_from_result(
    result: ShellAuthorityHandoffResult,
) -> ShellAuthorityHandoffProjection:
    return ShellAuthorityHandoffProjection(
        result_state=result.result_state,
        result_reason=result.result_reason,
        authorization_scheme=result.authorization_scheme,
        authority_token=result.authority_token,
    )
```

- [ ] **Step 4: Wire the handoff service in server composition**

Modify imports in `branespace/app/server/main.py`:

```python
from urllib.parse import urlsplit, urlunsplit

from branespace.app.server.shell_authority_handoff import AppShellAuthorityHandoffCommand
from branespace.app.services.shell_authority_handoff import (
    DEFAULT_SHELL_AUTHORITY_HANDOFF_TTL_SECONDS,
    InMemoryShellAuthorityHandoffCommand,
    generate_shell_authority_handoff_code,
)
```

Change the `create_server_app` signature:

```python
def create_server_app(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[str | Path] = (),
    local_http_command_authority_token: str | None = None,
    local_shell_authority_handoff_code: str | None = None,
    local_shell_authority_handoff_ttl_seconds: int = (
        DEFAULT_SHELL_AUTHORITY_HANDOFF_TTL_SECONDS
    ),
) -> Any:
```

After creating `local_http_command_authority_verifier`, add:

```python
    shell_authority_handoff_command = InMemoryShellAuthorityHandoffCommand(
        authority_token=authority_token,
        handoff_code=local_shell_authority_handoff_code,
        ttl_seconds=local_shell_authority_handoff_ttl_seconds,
    )
```

Add this field to `HttpServices(...)`:

```python
        shell_authority_handoff_command=AppShellAuthorityHandoffCommand(
            command=shell_authority_handoff_command,
        ),
```

- [ ] **Step 5: Add optional launch URL support without making Vite a server dependency**

Modify `run_server` in `branespace/app/server/main.py`:

```python
def run_server(
    *,
    app_home: Path,
    host: str = DEFAULT_SERVER_HOST,
    port: int = DEFAULT_SERVER_PORT,
    plugin_source_roots: Iterable[str | Path] = (),
    shell_launch_url: str | None = None,
) -> int:
    require_server_dependency("uvicorn")

    import uvicorn

    handoff_code = (
        generate_shell_authority_handoff_code()
        if shell_launch_url is not None
        else None
    )
    app = create_server_app(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        local_shell_authority_handoff_code=handoff_code,
    )
    if shell_launch_url is not None and handoff_code is not None:
        print(
            "Trusted Web Shell launch URL: "
            f"{shell_authority_handoff_launch_url(shell_launch_url, handoff_code)}"
        )
    uvicorn.run(app, host=host, port=port)
    return 0
```

Add the helper in the same file:

```python
def shell_authority_handoff_launch_url(*, shell_url: str, handoff_code: str) -> str:
    if not isinstance(shell_url, str) or not shell_url.strip():
        raise ValueError("shell_url must not be empty.")
    if not isinstance(handoff_code, str) or not handoff_code.strip():
        raise ValueError("handoff_code must not be empty.")
    parts = urlsplit(shell_url.strip())
    path = parts.path or "/"
    base_without_fragment = urlunsplit((parts.scheme, parts.netloc, path, parts.query, ""))
    return f"{base_without_fragment}#branespace_handoff={handoff_code.strip()}"
```

- [ ] **Step 6: Add optional CLI forwarding**

Modify `build_parser` in `branespace/app/cli/main.py` after the `--port` argument:

```python
    serve_parser.add_argument(
        "--shell-url",
        default=None,
        help=(
            "Print a trusted Web Shell launch URL containing a one-time "
            "handoff code. The authority token is never printed."
        ),
    )
```

Modify `run_serve`:

```python
        return run_server(
            app_home=app_home,
            host=args.host,
            port=args.port,
            plugin_source_roots=plugin_source_roots_from_args(args),
            shell_launch_url=args.shell_url,
        )
```

- [ ] **Step 7: Document the local development launch**

Add this section to `shell/web/README.md` after the existing serve command:

```markdown
To test the command-authority handoff, ask the Python host to print a trusted
launch URL:

```sh
python -m branespace serve \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins \
  --host 127.0.0.1 \
  --port 8774 \
  --shell-url http://127.0.0.1:5173/
```

Open the printed `Trusted Web Shell launch URL`. It contains a short-lived
one-time handoff code in the URL fragment. It never contains the command
authority token.
```

- [ ] **Step 8: Run the HTTP handoff tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_shell_authority_handoff
```

Expected: all tests pass.

- [ ] **Step 9: Commit Task 3**

```bash
git add branespace/app/server branespace/app/cli/main.py shell/web/README.md tests/test_http_shell_authority_handoff.py
git commit -m "Wire shell authority handoff into server"
```

---

### Task 4: Architecture Guards

**Files:**
- Modify: `tests/test_architecture.py`
- Modify: `tests/test_http_command_authority.py`

- [ ] **Step 1: Update the server route composition test**

Modify the route assertion in `tests/test_http_command_authority.py` to allow exactly these mutating routes:

```python
        expected_mutating_routes = {
            "/api/v1/capability-invocations": {"POST"},
            "/api/v1/shell/authority-handoff": {"POST"},
        }
        observed_mutating_routes = {
            path: methods & mutating_methods
            for path, methods in route_entries
            if methods & mutating_methods
        }
        self.assertEqual(observed_mutating_routes, expected_mutating_routes)
```

- [ ] **Step 2: Update the mutating route whitelist**

Rename `test_http_surface_allows_only_capability_invocation_mutating_route` in `tests/test_architecture.py` to:

```python
    def test_http_surface_allows_only_explicit_mutating_routes(self) -> None:
```

Use this allowed count map:

```python
        allowed_counts = {
            ("routes/capability_invocations.py", "@router.post"): 1,
            ("routes/shell_authority_handoff.py", "@router.post"): 1,
        }
```

- [ ] **Step 3: Add a route thinness guard**

Add this test to `ArchitectureBoundaryTests` in `tests/test_architecture.py`:

```python
    def test_shell_authority_handoff_http_route_remains_thin(self) -> None:
        route_path = PACKAGE_ROOT / "surfaces" / "http" / "routes" / "shell_authority_handoff.py"
        forbidden_prefixes = (
            "branespace.app",
            "branespace.data_layer",
            "branespace.kernel.services",
            "branespace.app.services.plugin_runtime",
            "plugins",
        )
        forbidden_symbols = (
            "SQLite",
            "connect_database",
            "database_path",
            "initialize_database",
            "append_event",
            "CommandAdmission",
            "CommandPolicy",
            "invoke_capability_provider",
            "load_and_mount_plugin_runtime",
            "record_plugin_runtime_observation",
        )
        offenders = []
        for reference in import_references(route_path):
            if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
                offenders.append(
                    f"{route_path.relative_to(PACKAGE_ROOT)} imports "
                    f"{reference.module_name} on line {reference.lineno}"
                )
        offenders.extend(text_symbol_references(route_path, forbidden_symbols))

        self.assertEqual(offenders, [])
```

- [ ] **Step 4: Add a no-persistence guard for the handoff app service**

Add this test to `ArchitectureBoundaryTests`:

```python
    def test_shell_authority_handoff_service_is_memory_only(self) -> None:
        handoff_paths = tuple(
            sorted((PACKAGE_ROOT / "app" / "services" / "shell_authority_handoff").rglob("*.py"))
        )
        forbidden_import_roots = (
            "branespace.data_layer",
            "branespace.surfaces",
            "branespace.app.server",
            "sqlite3",
            "plugins",
        )
        forbidden_symbols = (
            "database_path",
            "connect_database",
            "initialize_database",
            "SQLite",
            "append_event",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
        )
        offenders = []

        self.assertTrue(handoff_paths)
        for path in handoff_paths:
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_import_roots):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])
```

- [ ] **Step 5: Run architecture and route composition tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture tests.test_http_command_authority
```

Expected: all tests pass.

- [ ] **Step 6: Commit Task 4**

```bash
git add tests/test_architecture.py tests/test_http_command_authority.py
git commit -m "Guard shell authority handoff boundaries"
```

---

### Task 5: Web Shell Memory-Only Bootstrap

**Files:**
- Modify: `shell/web/src/bridge/apiClient.ts`
- Create: `shell/web/src/contracts/shellAuthority.ts`
- Create: `shell/web/src/bridge/shellAuthorityClient.ts`
- Create: `shell/web/src/host/shellAuthority.ts`
- Modify: `shell/web/src/host/ShellRoot.tsx`
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add architecture guard for browser storage and fragment clearing**

Add this test to `ArchitectureBoundaryTests` in `tests/test_architecture.py`:

```python
    def test_web_shell_authority_handoff_is_memory_only(self) -> None:
        shell_authority_path = PROJECT_ROOT / "shell" / "web" / "src" / "host" / "shellAuthority.ts"
        bridge_path = PROJECT_ROOT / "shell" / "web" / "src" / "bridge" / "shellAuthorityClient.ts"
        source = shell_authority_path.read_text(encoding="utf-8") + bridge_path.read_text(
            encoding="utf-8"
        )
        forbidden_symbols = (
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "Authorization",
        )

        offenders = [symbol for symbol in forbidden_symbols if symbol in source]

        self.assertEqual(offenders, [])
        self.assertIn("history.replaceState", source)
        self.assertIn("branespace_handoff", source)
```

- [ ] **Step 2: Run the architecture guard and confirm it fails for missing files**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_authority_handoff_is_memory_only
```

Expected: fail because the shell authority files do not exist.

- [ ] **Step 3: Add a narrow POST JSON helper**

Modify `shell/web/src/bridge/apiClient.ts`:

```typescript
export interface JsonPostRequestOptions extends JsonRequestOptions {
  body: unknown;
}

export async function postJson<T>(
  path: string,
  options: JsonPostRequestOptions,
): Promise<T> {
  const url = requestUrl(path, options.apiBase);
  let response: Response;

  try {
    response = await fetch(url, {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
      },
      body: JSON.stringify(options.body),
      signal: options.signal,
    });
  } catch {
    throw new ApiClientError("Unable to reach the local branespace node.", "network");
  }

  if (!response.ok) {
    throw new ApiClientError(
      `The local branespace node returned HTTP ${response.status}.`,
      "http",
      response.status,
    );
  }

  try {
    return (await response.json()) as T;
  } catch {
    throw new ApiClientError(
      "The local branespace node returned invalid JSON.",
      "invalid_json",
      response.status,
    );
  }
}
```

- [ ] **Step 4: Add the shell authority contract**

Create `shell/web/src/contracts/shellAuthority.ts`:

```typescript
export interface ShellAuthorityHandoffResponse {
  authorizationScheme: "Bearer";
  authorityToken: string;
}
```

- [ ] **Step 5: Add the handoff redemption client**

Create `shell/web/src/bridge/shellAuthorityClient.ts`:

```typescript
import { postJson } from "./apiClient";
import type { ShellAuthorityHandoffResponse } from "../contracts/shellAuthority";

export async function redeemShellAuthorityHandoff(
  handoffCode: string,
  apiBase?: string,
): Promise<ShellAuthorityHandoffResponse> {
  const payload = await postJson<unknown>("/api/v1/shell/authority-handoff", {
    apiBase,
    body: {
      handoff_code: handoffCode,
    },
  });
  return parseShellAuthorityHandoffResponse(payload);
}

function parseShellAuthorityHandoffResponse(
  payload: unknown,
): ShellAuthorityHandoffResponse {
  if (!isRecord(payload)) {
    throw new Error("Shell authority handoff response must be a JSON object.");
  }
  if (payload.authorization_scheme !== "Bearer") {
    throw new Error("Shell authority handoff response scheme must be Bearer.");
  }
  if (
    typeof payload.authority_token !== "string" ||
    payload.authority_token.length === 0 ||
    payload.authority_token !== payload.authority_token.trim() ||
    /\s/.test(payload.authority_token)
  ) {
    throw new Error("Shell authority handoff token must be an unpadded string.");
  }

  return {
    authorizationScheme: payload.authorization_scheme,
    authorityToken: payload.authority_token,
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
```

- [ ] **Step 6: Add the memory-only host bootstrap helper**

Create `shell/web/src/host/shellAuthority.ts`:

```typescript
import { redeemShellAuthorityHandoff } from "../bridge/shellAuthorityClient";

const HANDOFF_FRAGMENT_KEY = "branespace_handoff";

let commandAuthorityToken: string | undefined;

export type ShellAuthorityBootstrapState = "absent" | "redeemed" | "failed";

export interface ShellAuthorityBootstrapResult {
  state: ShellAuthorityBootstrapState;
}

export function getCommandAuthorityToken(): string | undefined {
  return commandAuthorityToken;
}

export async function bootstrapShellAuthorityFromLocation(): Promise<ShellAuthorityBootstrapResult> {
  const hasHandoff = hasHandoffFragment(window.location);
  const handoffCode = readHandoffCodeFromLocation(window.location);
  if (handoffCode === undefined) {
    if (hasHandoff) {
      clearHandoffFragment(window.location, window.history);
      return { state: "failed" };
    }
    return { state: "absent" };
  }

  try {
    const response = await redeemShellAuthorityHandoff(handoffCode);
    commandAuthorityToken = response.authorityToken;
    return { state: "redeemed" };
  } catch {
    return { state: "failed" };
  } finally {
    clearHandoffFragment(window.location, window.history);
  }
}

export function hasHandoffFragment(location: Location): boolean {
  const hash = location.hash.startsWith("#") ? location.hash.slice(1) : location.hash;
  if (hash.length === 0) {
    return false;
  }

  return new URLSearchParams(hash).has(HANDOFF_FRAGMENT_KEY);
}

export function readHandoffCodeFromLocation(location: Location): string | undefined {
  const hash = location.hash.startsWith("#") ? location.hash.slice(1) : location.hash;
  if (hash.length === 0) {
    return undefined;
  }

  const params = new URLSearchParams(hash);
  const value = params.get(HANDOFF_FRAGMENT_KEY);
  if (value === null || value.length === 0 || value !== value.trim() || /\s/.test(value)) {
    return undefined;
  }
  return value;
}

export function clearHandoffFragment(location: Location, history: History): void {
  const replacement = `${location.pathname}${location.search}`;
  history.replaceState(history.state, document.title, replacement);
}
```

- [ ] **Step 7: Trigger bootstrap on shell mount without visible UI changes**

Modify `shell/web/src/host/ShellRoot.tsx`:

```typescript
import { bootstrapShellAuthorityFromLocation } from "./shellAuthority";
```

Change the existing `onMount` block:

```typescript
  onMount(() => {
    void bootstrapShellAuthorityFromLocation();
    void refreshStatus();
  });
```

- [ ] **Step 8: Run frontend typecheck and the storage guard**

Run:

```bash
npm --prefix shell/web run typecheck
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_authority_handoff_is_memory_only
```

Expected: both pass.

- [ ] **Step 9: Commit Task 5**

```bash
git add shell/web/src shell/web/README.md tests/test_architecture.py
git commit -m "Add web shell authority handoff bootstrap"
```

---

### Task 6: ADR Acceptance And Regression Verification

**Files:**
- Modify: `docs/adr/ADR-042-local-shell-authority-token-handoff.md`
- Test: full relevant backend and frontend verification

- [ ] **Step 1: Confirm ADR status is accepted**

Ensure `docs/adr/ADR-042-local-shell-authority-token-handoff.md` contains:

```markdown
## Status

Accepted
```

- [ ] **Step 2: Run focused backend tests**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_shell_authority_handoff \
  tests.test_http_shell_authority_handoff \
  tests.test_http_command_authority \
  tests.test_http_capability_invocations \
  tests.test_architecture
```

Expected: all tests pass.

- [ ] **Step 3: Run frontend typecheck**

Run:

```bash
npm --prefix shell/web run typecheck
```

Expected: TypeScript completes with no errors.

- [ ] **Step 4: Run full Python verification**

Run:

```bash
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

Expected: all commands pass.

- [ ] **Step 5: Manual local smoke test**

Start the server:

```bash
.venv/bin/python -m branespace serve \
  --home "$HOME/.branespace-dev" \
  --plugin-source-root plugins \
  --host 127.0.0.1 \
  --port 8774 \
  --shell-url http://127.0.0.1:5173/
```

Expected server output includes:

```text
Trusted Web Shell launch URL: http://127.0.0.1:5173/#branespace_handoff=
```

Start the shell:

```bash
BRANESPACE_API_TARGET=http://127.0.0.1:8774 npm --prefix shell/web run dev
```

Open the printed trusted launch URL. Expected:

- the page loads normally;
- the browser address bar no longer contains `branespace_handoff` after the bootstrap attempt;
- `GET /api/v1/status` still works without an `Authorization` header;
- `curl -s http://127.0.0.1:8774/api/v1/status` does not contain the handoff code or authority token.

- [ ] **Step 6: Commit final verification adjustments**

If Task 6 required doc or test adjustments, commit them:

```bash
git add docs/adr/ADR-042-local-shell-authority-token-handoff.md
git commit -m "Accept local shell authority handoff ADR"
```

If the ADR status was already committed with the plan, skip this commit and record the verification commands in the final response.

---

## Self-Review

Spec coverage:
- One-time high-entropy handoff code: Task 1.
- Process-local memory-only state: Task 1 and Task 4.
- Thin HTTP exchange route: Task 2 and Task 4.
- No home/database/event side effects on invalid exchange: Task 2.
- Server composition with existing authority token: Task 3.
- Status and read-only route secrecy: Task 3.
- Optional trusted launch URL with fragment: Task 3.
- Shell fragment redemption, clearing, and memory-only token storage: Task 5.
- No provider routing, plugin access, command bus, durable session, or frontend invocation UI: Task 4 guards and Task 5 scope.

Type consistency:
- Backend state names are `redeemed`, `invalid`, `expired`, and `consumed`.
- HTTP success fields are `authorization_scheme` and `authority_token`.
- Browser contract maps those fields to `authorizationScheme` and `authorityToken`.
- Fragment key is exactly `branespace_handoff`.

Execution order:
- Backend app-service lands first with deterministic unit tests.
- HTTP route lands before app/server wiring so missing-service behavior remains explicit.
- Server wiring lands before architecture whitelist updates.
- Shell/web bootstrap lands after the route exists.
- Full verification runs after all focused tests pass.
