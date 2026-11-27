"""Adapter-owned MySQL coordinates; password custody remains with the host vault."""

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from branespace.data_layer.common.transport.security import native_host, validate_transport
from branespace.kernel.domain.substrate.secrets import SecretRef
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.plugin_api.infrastructure.setup_fields_v1 import StorageSetupField

_CONNECTION_FIELDS = (
    StorageSetupField(
        "host",
        "Database host",
        "text",
        "",
        limit=253,
        help=(
            "Host name or IP address of the database server, without a URL scheme or port. It "
            "must match the server certificate. Use localhost only when the database runs on "
            "this computer."
        ),
        section="connection",
    ),
    StorageSetupField(
        "port",
        "Database port",
        "integer",
        3306,
        minimum=1,
        maximum=65535,
        help=(
            "Port of the database listener. Use the TLS-enabled connection details supplied by "
            "your database administrator."
        ),
        section="connection",
    ),
    StorageSetupField(
        "database",
        "Core database",
        "text",
        "",
        limit=64,
        help=(
            "The existing, dedicated MySQL database for this Core, such as brane_core. Ask its "
            "administrator to create it and provision both accounts before continuing."
        ),
        section="connection",
    ),
    StorageSetupField(
        "runtime_user",
        "Runtime account",
        "text",
        "",
        limit=32,
        help=(
            "An existing, dedicated database account for everyday reads and writes. It must be "
            "different from the migration account and must not have administrator or "
            "schema-changing privileges. Branespace does not create login accounts."
        ),
        section="accounts",
    ),
    StorageSetupField(
        "runtime_account_host",
        "Runtime account host pattern",
        "text",
        "%",
        limit=255,
        help=(
            "The host part of the existing MySQL user@host account, not the database server "
            "address. It must match the account provisioned by your administrator. For example, "
            "% matches any client host; use the actual restricted host pattern when configured."
        ),
        section="accounts",
    ),
    StorageSetupField(
        "operator_user",
        "Migration account",
        "text",
        "",
        limit=32,
        help=(
            "An existing, separate account allowed to create and update Core tables during "
            "setup and maintenance. Its password is kept in the OS vault and is not used for "
            "everyday Core operations."
        ),
        section="accounts",
    ),
    StorageSetupField(
        "operator_account_host",
        "Migration account host pattern",
        "text",
        "%",
        limit=255,
        help=(
            "The host part of the migration account in MySQL user@host, matching the account "
            "provisioned by your administrator. This may differ from the runtime account host "
            "pattern."
        ),
        section="accounts",
    ),
)


def setup_fields(*, personal=False):
    from branespace.data_layer.common.transport.security import setup_fields as security_fields

    return _CONNECTION_FIELDS + security_fields(personal=personal)


SETUP_FIELDS = setup_fields()


@dataclass(frozen=True, slots=True)
class MySQLCoreDestination:
    host: str
    port: int
    database: str
    runtime_user: str
    operator_user: str
    runtime_account_host: str
    operator_account_host: str
    runtime_secret_ref: str
    operator_secret_ref: str
    tls_root_certificate: str = ""
    tls_root_sha256: str = ""
    transport: str = "tls"
    tls_ca_certificate: str = ""
    schema: str = "branespace.managed_mysql_destination.v1"

    def __post_init__(self):
        from branespace.data_layer.mysql.database.connection import MySQLDestination

        try:
            if self.schema != "branespace.managed_mysql_destination.v1":
                raise ValueError
            if not re.fullmatch(r"[A-Za-z0-9.:-]{1,253}", self.host):
                raise ValueError
            if self.runtime_user == self.operator_user:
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
            for user, host in (
                (self.runtime_user, self.runtime_account_host),
                (self.operator_user, self.operator_account_host),
            ):
                MySQLDestination(
                    self.host, self.port, self.database, user, lambda: "", account_host=host
                )
        except ValueError, TypeError:
            raise CoreStorageUnavailable("MySQL destination is invalid.") from None

    def to_bytes(self):
        return (json.dumps(asdict(self), sort_keys=True, separators=(",", ":")) + "\n").encode()

    @classmethod
    def from_bytes(cls, contents):
        try:
            value = json.loads(contents)
            parsed = cls(**value)
            if (
                json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
            ).encode() != contents:
                raise ValueError
            return parsed
        except ValueError, TypeError, UnicodeError:
            raise CoreStorageUnavailable("MySQL destination is malformed.") from None

    def _native(self, vault, *, operator):
        from branespace.data_layer.mysql.database.connection import MySQLDestination

        ref = SecretRef.parse(self.operator_secret_ref if operator else self.runtime_secret_ref)
        return MySQLDestination(
            native_host(self.host, self.transport),
            self.port,
            self.database,
            self.operator_user if operator else self.runtime_user,
            lambda: vault.read_secret(ref).reveal(),
            account_host=self.operator_account_host if operator else self.runtime_account_host,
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
