"""Adapter-owned non-secret Oracle coordinates and native connection composition."""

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
            "Oracle server host name or IP address, without a URL scheme or port. It must match "
            "the TLS server certificate. localhost is appropriate for a database on this "
            "computer only."
        ),
        section="connection",
    ),
    StorageSetupField(
        "port",
        "Database port",
        "integer",
        1521,
        minimum=1,
        maximum=65535,
        help=(
            "Port of the Oracle listener, usually 1521. TLS requires a TCPS listener. Local TCP "
            "may be selected explicitly for a personal database on this computer; "
            "network connections always require verified TLS."
        ),
        section="connection",
    ),
    StorageSetupField(
        "connection_type",
        "Oracle connection identifier",
        "choice",
        "service-name",
        choices=(("service-name", "Service name"), ("sid", "SID")),
        help=(
            "Use Service name for a pluggable database such as FREEPDB1. Select SID only when "
            "your connection details specify an Oracle instance SID."
        ),
        section="connection",
    ),
    StorageSetupField(
        "service_name",
        "Oracle service name",
        "text",
        "",
        limit=255,
        help=(
            "Oracle service name from your connection details, for example FREEPDB1. This is "
            "the pluggable database service, not an SID, user name or full connection string."
        ),
        section="connection",
        when=("connection_type", "service-name"),
    ),
    StorageSetupField(
        "sid",
        "Oracle SID",
        "text",
        "",
        limit=255,
        help=(
            "The Oracle instance SID from your connection details. A SID does not select a "
            "pluggable database; use its service name to connect to a PDB."
        ),
        section="connection",
        when=("connection_type", "sid"),
    ),
    StorageSetupField(
        "namespace",
        "Core schema owner",
        "text",
        "",
        limit=30,
        help=(
            "The dedicated Oracle user that owns Core tables, for example BRANE_CORE. Oracle "
            "schemas belong to users. Enter the same uppercase name as the migration account; "
            "this is separate from the service name. Do not use SYS, SYSTEM or PUBLIC."
        ),
        section="accounts",
    ),
    StorageSetupField(
        "runtime_user",
        "Runtime account",
        "text",
        "",
        limit=30,
        help=(
            "A separate existing Oracle user for everyday Core reads and writes, for example "
            "BRANE_RUNTIME. Use uppercase letters, digits and underscores. It must differ from "
            "the schema owner. It needs CREATE SESSION and EXECUTE on SYS.DBMS_LOCK, with no "
            "other system privileges or schema-changing authority. Do not use SYS or SYSTEM."
        ),
        section="accounts",
    ),
    StorageSetupField(
        "operator_user",
        "Migration account (schema owner)",
        "text",
        "",
        limit=30,
        help=(
            "The existing Oracle schema-owner account used for setup and schema updates, for "
            "example BRANE_CORE. Enter exactly the same uppercase name as Core schema owner. "
            "Use an empty dedicated schema with sufficient tablespace quota. It needs CREATE "
            "SESSION, CREATE TABLE, CREATE TRIGGER, CREATE SEQUENCE, CREATE VIEW, CREATE "
            "PROCEDURE, and direct EXECUTE on SYS.DBMS_LOCK and SYS.DBMS_CRYPTO. "
            "Your administrator must provision these before setup."
        ),
        section="accounts",
    ),
    StorageSetupField(
        "backup_directory",
        "Backup directory",
        "text",
        "",
        limit=30,
        optional=True,
        section="accounts",
        help=(
            "Optional until backup is configured. Enter a DBA-provisioned Oracle DIRECTORY "
            "dedicated to this Core schema. The migration account needs READ/WRITE and execution of "
            "DBMS_FLASHBACK; the runtime account must have no directory access."
        ),
    ),
)


def setup_fields(*, personal=False):
    from branespace.data_layer.common.transport.security import setup_fields as security_fields

    return _CONNECTION_FIELDS + security_fields(personal=personal)


SETUP_FIELDS = setup_fields()


@dataclass(frozen=True, slots=True)
class OracleCoreDestination:
    host: str
    port: int
    service_name: str
    namespace: str
    runtime_user: str
    operator_user: str
    runtime_secret_ref: str
    operator_secret_ref: str
    tls_root_certificate: str = ""
    tls_root_sha256: str = ""
    transport: str = "tls"
    tls_ca_certificate: str = ""
    connection_type: str = "service-name"
    sid: str = ""
    backup_directory: str = ""
    schema: str = "branespace.managed_oracle_destination.v1"

    def __post_init__(self):
        try:
            if self.schema != "branespace.managed_oracle_destination.v1":
                raise ValueError
            if (
                type(self.host) is not str
                or re.fullmatch(r"[a-zA-Z0-9.:-]{1,253}", self.host) is None
            ):
                raise ValueError
            if type(self.port) is not int or not 1 <= self.port <= 65535:
                raise ValueError
            if self.connection_type not in ("service-name", "sid"):
                raise ValueError
            selected, inactive = (
                (self.service_name, self.sid)
                if self.connection_type == "service-name"
                else (self.sid, self.service_name)
            )
            if (
                type(selected) is not str
                or re.fullmatch(r"[a-zA-Z0-9_.-]{1,255}", selected) is None
                or inactive != ""
            ):
                raise ValueError
            for value in (self.namespace, self.runtime_user, self.operator_user):
                if (
                    type(value) is not str
                    or re.fullmatch(r"[A-Z][A-Z0-9_]{0,29}", value) is None
                    or value in {"SYS", "SYSTEM", "PUBLIC"}
                ):
                    raise ValueError
            if type(self.backup_directory) is not str or (
                self.backup_directory
                and re.fullmatch(r"[A-Z][A-Z0-9_]{0,29}", self.backup_directory) is None
            ):
                raise ValueError
            # This profile gives DDL custody to the dedicated schema owner;
            # the ordinary service uses its separately provisioned limited user.
            if self.operator_user != self.namespace or self.runtime_user == self.operator_user:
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
            raise CoreStorageUnavailable("Oracle destination is invalid.") from None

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
            raise CoreStorageUnavailable("Oracle destination is malformed.") from None

    def _native(self, vault, *, operator):
        from branespace.data_layer.oracle.database.connection import OracleDestination

        ref = SecretRef.parse(self.operator_secret_ref if operator else self.runtime_secret_ref)
        return OracleDestination(
            host=native_host(self.host, self.transport),
            port=self.port,
            service_name=self.service_name,
            sid=self.sid,
            namespace=self.namespace,
            backup_directory=self.backup_directory,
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
