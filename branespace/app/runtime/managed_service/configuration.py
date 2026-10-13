"""Closed operator-owned transport and identity policy, without credential values."""

from __future__ import annotations

import ipaddress
import json
import os
import stat
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from branespace.app.services.governance.managed_access.config import OidcClientConfiguration

MAX_CONFIGURATION_BYTES = 16384


class ManagedServiceConfigurationError(ValueError):
    """No raw configuration, destinations or private material in public failures."""


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)


def _absolute_file(value: str) -> str:
    if not value or not Path(value).is_absolute() or "\x00" in value:
        raise ValueError("An explicit absolute file path is required.")
    return value


class ManagedIssuerPolicy(_Closed):
    context_id: str
    issuer: str
    discovery_url: str
    client_id: str
    redirect_uri: str
    signing_algorithm: Literal["ES256", "RS256", "PS256"]
    resource: str
    tls_ca_file: str | None = None
    proof_max_age_seconds: Annotated[int, Field(ge=1, le=300)] = 300

    @model_validator(mode="after")
    def valid_policy(self):
        self.oidc()
        return self

    def oidc(self) -> OidcClientConfiguration:
        return OidcClientConfiguration(**self.model_dump())


class ManagedExecutionSelection(_Closed):
    agent_provider_id: Annotated[str, Field(min_length=1, max_length=256)]
    model_provider_id: Annotated[str, Field(min_length=1, max_length=256)]
    model_id: Annotated[str, Field(min_length=1, max_length=256)]

    @field_validator("agent_provider_id", "model_provider_id", "model_id")
    @classmethod
    def exact_identifier(cls, value):
        if value != value.strip() or any(ord(char) < 32 for char in value):
            raise ValueError("The configured provider identity is invalid.")
        return value


class ManagedServiceConfiguration(_Closed):
    schema_id: Literal["branespace.managed_service.v1"]
    profile: Literal["managed-core.model-only.v1"]
    public_origin: str
    bind_host: str
    bind_port: Annotated[int, Field(ge=1, le=65535)]
    certificate_file: str
    private_key_file: str
    issuer: ManagedIssuerPolicy
    execution: ManagedExecutionSelection | None = None

    _files = field_validator("certificate_file", "private_key_file")(_absolute_file)

    @field_validator("bind_host")
    @classmethod
    def numeric_listener(cls, value):
        if str(ipaddress.ip_address(value)) != value:
            raise ValueError("The listener must use an exact numeric address.")
        return value

    @model_validator(mode="after")
    def exact_service_origin(self):
        parsed = urlsplit(self.public_origin)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
            or self.public_origin != self.public_origin.strip()
            or parsed.port == 0
            or self.issuer.resource != self.public_origin + "/api"
        ):
            raise ValueError("A native HTTPS origin and its exact API resource are required.")
        return self


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate configuration field.")
        result[key] = value
    return result


def load_service_configuration(path: Path) -> ManagedServiceConfiguration:
    """Read one bounded regular private file; a FIFO or symlink cannot hang setup."""
    descriptor = None
    try:
        if os.name != "posix" or not path.is_absolute():
            raise ValueError
        descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
        opened = os.fstat(descriptor)
        if (
            not stat.S_ISREG(opened.st_mode)
            or stat.S_IMODE(opened.st_mode) != 0o600
            or opened.st_uid != os.getuid()
            or opened.st_nlink != 1
            or not 0 < opened.st_size <= MAX_CONFIGURATION_BYTES
        ):
            raise ValueError
        raw = bytearray()
        while len(raw) <= MAX_CONFIGURATION_BYTES:
            part = os.read(descriptor, MAX_CONFIGURATION_BYTES + 1 - len(raw))
            if not part:
                break
            raw.extend(part)
        after, named = os.fstat(descriptor), path.lstat()
        if (
            len(raw) > MAX_CONFIGURATION_BYTES
            or (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino)
            or (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns)
            != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
        ):
            raise ValueError
        return ManagedServiceConfiguration.model_validate(
            json.loads(raw, object_pairs_hook=_unique_object)
        )
    except OSError, ValueError, TypeError:
        raise ManagedServiceConfigurationError(
            "Managed service configuration is unavailable or invalid."
        ) from None
    finally:
        if descriptor is not None:
            os.close(descriptor)
