"""SQL Server setup coordinates; the host vault retains both credentials."""

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from branespace.data_layer.common.native_files.sqlserver import SQLServerMediaLocation
from branespace.data_layer.common.transport.security import native_host, validate_transport
from branespace.kernel.domain.substrate.secrets import SecretRef
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.infrastructure.setup_fields import StorageSetupField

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
            "An empty, dedicated SQL Server 2025 (major version 17) database with snapshot isolation ON. "
            "Its administrator must provision a separate runtime login and database-owner maintenance login. "
            "braneID and other applications need separate databases."
        ),
        section="connection",
    ),
    StorageSetupField(
        "namespace",
        "Core schema",
        "text",
        "dbo",
        limit=64,
        help="Use dbo within the database dedicated to this Branespace instance.",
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
            "The existing owner of the dedicated database, without server administrator or "
            "database-creation roles. Its password is kept in the OS vault and used only for "
            "setup, maintenance and native backup/recovery."
        ),
        section="accounts",
    ),
)


_MEDIA_FIELDS = tuple(
    StorageSetupField(
        key, label, "text", "", limit=limit, optional=True, section="security", help=help
    )
    for key, label, limit, help in (
        (
            "backup_local_directory",
            "Backup media folder on this computer (optional)",
            1024,
            (
                "Absolute path to a protected folder provisioned by your administrator and "
                "shared only with SQL Server. Required for native backups; leave all backup "
                "fields blank if not configured yet."
            ),
        ),
        (
            "backup_server_directory",
            "Same backup folder on SQL Server",
            1024,
            (
                "The SQL Server service's absolute path to that same shared folder. "
                "Branespace does not create a file share or mount."
            ),
        ),
        (
            "backup_service_identity",
            "SQL Server file identity",
            256,
            "The SQL Server service UID as seen by this computer on macOS/Linux, or its service SID on Windows.",
        ),
        (
            "backup_group_identity",
            "Dedicated backup group GID (macOS/Linux)",
            64,
            (
                "Numeric GID of the administrator-provisioned group containing only Core and "
                "SQL Server. Leave blank on Windows."
            ),
        ),
    )
)


def setup_fields(*, personal=False):
    from branespace.data_layer.common.transport.security import setup_fields as security_fields

    return (
        _CONNECTION_FIELDS + _MEDIA_FIELDS + security_fields(personal=personal, certificate=False)
    )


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
    backup_local_directory: str = ""
    backup_server_directory: str = ""
    backup_service_identity: str = ""
    backup_group_identity: str = ""

    def __post_init__(self):
        from branespace.data_layer.sqlserver.database.connection import SQLServerDestination

        try:
            if (
                self.schema != "branespace.managed_sqlserver_destination.v1"
                or self.runtime_user == self.operator_user
            ):
                raise ValueError
            self.media_location()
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

    def media_location(self):
        values = (
            self.backup_local_directory,
            self.backup_server_directory,
            self.backup_service_identity,
            self.backup_group_identity,
        )
        if any(type(value) is not str for value in values):
            raise CoreStorageUnavailable("SQL Server backup media mapping is invalid.")
        if not any(values):
            return None
        return SQLServerMediaLocation(
            Path(self.backup_local_directory),
            self.backup_server_directory,
            self.backup_service_identity,
            self.backup_group_identity,
        )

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
            backup_media=self.media_location() if operator else None,
        )

    def runtime(self, vault):
        return self._native(vault, operator=False)

    def operator(self, vault):
        return self._native(vault, operator=True)
