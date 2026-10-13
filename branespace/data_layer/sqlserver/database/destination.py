"""SQL Server setup coordinates; the host vault retains both credentials."""

import json
from dataclasses import asdict, dataclass

from branespace.data_layer.transport.security import native_host, validate_transport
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
        "tls_server_name",
        "Certificate DNS name (optional)",
        "text",
        "",
        limit=253,
        optional=True,
        when=("transport", "tls"),
        help=(
            "DNS name expected in the server certificate. Leave blank to use the database host name unless "
            "your administrator supplies a different certificate name. SQL Server uses the Core "
            "computer’s system certificate trust store; a private CA must be installed there by "
            "your administrator."
        ),
        section="security",
    ),
    StorageSetupField(
        "port",
        "Database port",
        "integer",
        1433,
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
            "The existing SQL Server database for Core. Have its administrator provision the "
            "dedicated schema, runtime login and migration login before continuing."
        ),
        section="connection",
    ),
    StorageSetupField(
        "namespace",
        "Core schema",
        "text",
        "brane_core",
        limit=64,
        help=(
            "The dedicated SQL Server schema that will contain Core tables, for example "
            "brane_core. It is separate from the database name and isolates this Core from "
            "other applications."
        ),
        section="accounts",
    ),
    StorageSetupField(
        "runtime_user",
        "Runtime account",
        "text",
        "",
        limit=64,
        help=(
            "An existing, dedicated database account for everyday reads and writes. It must be "
            "different from the migration account and must not have administrator or "
            "schema-changing privileges. Branespace does not create login accounts."
        ),
        section="accounts",
    ),
    StorageSetupField(
        "operator_user",
        "Migration account",
        "text",
        "",
        limit=64,
        help=(
            "An existing, separate account allowed to create and update Core tables during "
            "setup and maintenance. Its password is kept in the OS vault and is not used for "
            "everyday Core operations."
        ),
        section="accounts",
    ),
)


def setup_fields(*, personal=False):
    from branespace.data_layer.transport.security import setup_fields as security_fields

    return _CONNECTION_FIELDS + security_fields(personal=personal, certificate=False)


SETUP_FIELDS = setup_fields()


@dataclass(frozen=True, slots=True)
class SQLServerCoreDestination:
    host: str
    port: int
    database: str
    namespace: str
    runtime_user: str
    operator_user: str
    runtime_secret_ref: str
    operator_secret_ref: str
    transport: str = "tls"
    tls_trust: str = "system"
    tls_server_name: str = ""
    schema: str = "branespace.managed_sqlserver_destination.v1"

    def __post_init__(self):
        from branespace.data_layer.sqlserver.database.connection import SQLServerDestination

        try:
            if (
                self.schema != "branespace.managed_sqlserver_destination.v1"
                or self.runtime_user == self.operator_user
            ):
                raise ValueError
            for ref in (self.runtime_secret_ref, self.operator_secret_ref):
                SecretRef.parse(ref)
            if self.runtime_secret_ref == self.operator_secret_ref:
                raise ValueError
            validate_transport(self.host, self.transport)
            if self.transport == "local-tcp" and self.tls_server_name:
                raise ValueError
            for user in (self.runtime_user, self.operator_user):
                SQLServerDestination(
                    native_host(self.host, self.transport),
                    self.port,
                    self.database,
                    self.namespace,
                    user,
                    lambda: "",
                    tls_trust=self.tls_trust,
                    tls_server_name=self.tls_server_name,
                    local_tcp=self.transport == "local-tcp",
                )
        except ValueError, TypeError:
            raise CoreStorageUnavailable("SQL Server destination is invalid.") from None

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
            raise CoreStorageUnavailable("SQL Server destination is malformed.") from None

    def _native(self, vault, *, operator):
        from branespace.data_layer.sqlserver.database.connection import SQLServerDestination

        ref = SecretRef.parse(self.operator_secret_ref if operator else self.runtime_secret_ref)
        return SQLServerDestination(
            native_host(self.host, self.transport),
            self.port,
            self.database,
            self.namespace,
            self.operator_user if operator else self.runtime_user,
            lambda: vault.read_secret(ref).reveal(),
            tls_trust=self.tls_trust,
            tls_server_name=self.tls_server_name,
            local_tcp=self.transport == "local-tcp",
        )

    def runtime(self, vault):
        return self._native(vault, operator=False)

    def operator(self, vault):
        return self._native(vault, operator=True)
