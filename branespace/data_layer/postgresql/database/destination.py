"""Adapter-owned non-secret PostgreSQL coordinates and native connection composition."""

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from branespace.data_layer.common.transport.security import native_host, validate_transport
from branespace.kernel.domain.substrate.secrets import SecretRef
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


@dataclass(frozen=True, slots=True)
class PostgreSQLCoreDestination:
    host: str
    port: int
    database: str
    namespace: str
    runtime_user: str
    operator_user: str
    runtime_secret_ref: str
    operator_secret_ref: str
    tls_root_certificate: str = ""
    tls_root_sha256: str = ""
    transport: str = "tls"
    tls_ca_certificate: str = ""
    schema: str = "branespace.managed_postgresql_destination.v1"

    def __post_init__(self):
        try:
            if self.schema != "branespace.managed_postgresql_destination.v1":
                raise ValueError
            if (
                type(self.host) is not str
                or re.fullmatch(r"[a-zA-Z0-9.:-]{1,253}", self.host) is None
            ):
                raise ValueError
            if type(self.port) is not int or not 1 <= self.port <= 65535:
                raise ValueError
            for value in (self.database, self.runtime_user, self.operator_user):
                if type(value) is not str or re.fullmatch(r"[a-zA-Z0-9_-]{1,63}", value) is None:
                    raise ValueError
            if self.runtime_user == self.operator_user:
                raise ValueError
            if (
                type(self.namespace) is not str
                or re.fullmatch(r"[a-z][a-z0-9_]{0,62}", self.namespace) is None
                or self.namespace in {"public", "information_schema"}
                or self.namespace.startswith("pg_")
            ):
                raise ValueError
            for ref in (self.runtime_secret_ref, self.operator_secret_ref):
                SecretRef.parse(ref)
            if self.runtime_secret_ref == self.operator_secret_ref:
                raise ValueError
            validate_transport(
                self.host,
                self.transport,
                self.tls_ca_certificate,
                self.tls_root_certificate,
                self.tls_root_sha256,
            )
        except ValueError, TypeError:
            raise CoreStorageUnavailable("PostgreSQL destination is invalid.") from None

    def to_bytes(self):
        return (json.dumps(asdict(self), sort_keys=True, separators=(",", ":")) + "\n").encode()

    @classmethod
    def from_bytes(cls, contents):
        try:
            value = json.loads(contents)
            parsed = cls(**value)
            # The optional schema default belongs to this adapter. Verify the
            # supplied canonical object without requiring the host to insert it.
            canonical = (
                json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
            ).encode()
            if canonical != contents:
                raise ValueError
            return parsed
        except ValueError, TypeError, UnicodeError:
            raise CoreStorageUnavailable("PostgreSQL destination is malformed.") from None

    def _native(self, vault, *, operator):
        from branespace.data_layer.postgresql.database.connection import PostgreSQLDestination

        ref = SecretRef.parse(self.operator_secret_ref if operator else self.runtime_secret_ref)
        return PostgreSQLDestination(
            host=native_host(self.host, self.transport),
            port=self.port,
            database=self.database,
            namespace=self.namespace,
            user=self.operator_user if operator else self.runtime_user,
            password=lambda: vault.read_secret(ref).reveal(),
            tls_root_certificate=Path(self.tls_root_certificate)
            if self.tls_root_certificate
            else None,
            tls_ca_certificate=self.tls_ca_certificate,
            local_tcp=self.transport == "local-tcp",
            tls_root_sha256=self.tls_root_sha256 or None,
        )

    def runtime(self, vault):
        return self._native(vault, operator=False)

    def operator(self, vault):
        return self._native(vault, operator=True)
