"""Explicit PostgreSQL destinations; credential values never form stored DSNs."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import stat
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path

import psycopg
from psycopg import Connection, sql
from psycopg.rows import dict_row

from branespace.data_layer.transport.security import certificate_bytes
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
)

_NAMESPACE = re.compile(r"[a-z][a-z0-9_]{0,62}\Z")


@dataclass(frozen=True, slots=True)
class PostgreSQLDestination:
    host: str
    port: int
    database: str
    user: str
    namespace: str
    password: Callable[[], str] = field(repr=False, compare=False)
    tls_ca_certificate: str = ""
    tls_root_certificate: Path | None = None
    local_tcp: bool = False
    tls_root_sha256: str | None = None

    def __post_init__(self) -> None:
        for value in (self.host, self.database, self.user):
            if type(value) is not str or not value or value != value.strip() or "\x00" in value:
                raise ValueError("PostgreSQL destination is invalid.")
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError("PostgreSQL destination port is invalid.")
        if (
            not _NAMESPACE.fullmatch(self.namespace)
            or self.namespace in ("public", "information_schema")
            or self.namespace.startswith("pg_")
        ):
            raise ValueError("A dedicated PostgreSQL namespace is required.")
        if self.local_tcp and self.host not in ("127.0.0.1", "::1"):
            raise ValueError("Insecure PostgreSQL is restricted to explicit loopback connections.")


@dataclass(slots=True)
class PostgreSQLCleanupReceipt:
    """Optional native evidence; ordinary cleanup diagnostics retain their semantics."""

    confirmed: bool = False


def _report_custody_failure():
    # Diagnostic sinks cannot replace an operation's observed outcome.
    with suppress(BaseException):
        logging.getLogger(__name__).warning(
            "PostgreSQL connection custody cleanup could not be confirmed."
        )


def _discard_after_custody_failure(connection, *, primary=None):
    """Discard a failed-lock connection without rewriting its operation outcome."""
    try:
        connection.close()
    except BaseException as error:
        if primary is None and not isinstance(error, Exception):
            raise
    if primary is not None:
        primary.add_note("PostgreSQL connection custody cleanup could not be confirmed.")
    else:
        _report_custody_failure()


def _verified_tls_root(destination, custody):
    """Keep verified CA bytes private for the caller-owned native lifetime."""
    tls_root = (
        str(destination.tls_root_certificate)
        if destination.tls_root_certificate
        else (None if destination.local_tcp else "system")
    )
    if destination.tls_ca_certificate:
        content = certificate_bytes(destination.tls_ca_certificate)
        directory = Path(custody.enter_context(tempfile.TemporaryDirectory(prefix="brane-pg-ca-")))
        snapshot = directory / "root.crt"
        snapshot.write_bytes(content)
        snapshot.chmod(0o600)
        return str(snapshot)
    if destination.tls_root_sha256 is not None:
        if destination.tls_root_certificate is None or destination.local_tcp:
            raise ConversationStorageError("PostgreSQL TLS trust is inconsistent.")
        descriptor = None
        try:
            descriptor = os.open(
                destination.tls_root_certificate, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            )
            facts = os.fstat(descriptor)
            if not stat.S_ISREG(facts.st_mode) or not 0 < facts.st_size <= 1024 * 1024:
                raise ValueError
            content = os.read(descriptor, 1024 * 1024 + 1)
            if hashlib.sha256(content).hexdigest() != destination.tls_root_sha256:
                raise ValueError
            # libpq reads sslrootcert itself. Give it only these verified
            # bytes, never reopen the mutable configured path after vault
            # resolution. Private snapshot custody lasts through connection
            # cleanup; concurrent rotation of the source cannot retarget TLS.
            directory = custody.enter_context(
                tempfile.TemporaryDirectory(prefix="branespace-pg-trust-")
            )
            snapshot = Path(directory) / "root.pem"
            with os.fdopen(
                os.open(snapshot, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400), "wb"
            ) as stream:
                stream.write(content)
            tls_root = str(snapshot)
        except OSError, ValueError:
            raise ConversationStorageError(
                "PostgreSQL TLS trust differs from its binding."
            ) from None
        finally:
            if descriptor is not None:
                os.close(descriptor)
    return tls_root


@contextmanager
def open_connection(
    destination: PostgreSQLDestination,
    *,
    namespace_required: bool = True,
    readonly: bool = False,
    wait_for_locks: bool = True,
    cleanup_receipt: PostgreSQLCleanupReceipt | None = None,
) -> Iterator[Connection]:
    if cleanup_receipt is not None:
        cleanup_receipt.confirmed = False
    connection = None
    custody = ExitStack()
    try:
        tls_root = _verified_tls_root(destination, custody)
        password = destination.password()
        if type(password) is not str or not password or "\x00" in password:
            raise ConversationStorageError("PostgreSQL credential is unavailable.")
        connection = psycopg.connect(
            host=destination.host,
            port=destination.port,
            dbname=destination.database,
            user=destination.user,
            password=password,
            autocommit=True,
            row_factory=dict_row,
            connect_timeout=5,
            sslmode=("disable" if destination.local_tcp else "verify-full"),
            sslrootcert=tls_root,
            options=(
                # PostgreSQL zero disables lock_timeout. Its minimum positive
                # bound covers opening/schema reads as well as writer admission.
                f"-c statement_timeout=5000 -c lock_timeout={5000 if wait_for_locks else 1} "
                "-c idle_in_transaction_session_timeout=10000 -c standard_conforming_strings=on"
            ),
        )
        if namespace_required:
            row = connection.execute(
                "SELECT oid FROM pg_namespace WHERE nspname = %s", (destination.namespace,)
            ).fetchone()
            if row is None:
                raise ConversationStorageError("Selected PostgreSQL namespace is unavailable.")
        connection.execute(
            sql.SQL("SET search_path TO {}, pg_catalog, pg_temp").format(
                sql.Identifier(destination.namespace)
            )
        )
        if readonly:
            connection.execute("SET default_transaction_read_only = on")
        yield connection
    except TransactionCommitOutcomeUnknownError:
        raise TransactionCommitOutcomeUnknownError(
            "PostgreSQL commit outcome could not be confirmed."
        ) from None
    except TransactionRollbackOutcomeUnknownError:
        raise TransactionRollbackOutcomeUnknownError(
            "PostgreSQL rollback outcome could not be confirmed."
        ) from None
    except psycopg.Error:
        # Native errors can contain destinations, credentials or row contents.
        raise ConversationStorageError("PostgreSQL conversation storage is unavailable.") from None
    finally:
        primary = sys.exception()
        cleanup_error = None
        cleanup_interrupt = None
        for cleanup in (() if connection is None else (connection.close,)) + (custody.close,):
            try:
                cleanup()
            except BaseException as error:
                cleanup_error = error
                if not isinstance(error, Exception) and cleanup_interrupt is None:
                    cleanup_interrupt = error
                if primary is not None:
                    primary.add_note(
                        "PostgreSQL connection custody cleanup could not be confirmed."
                    )
        if primary is None and cleanup_interrupt is not None:
            raise cleanup_interrupt
        if primary is None and cleanup_error is not None:
            # An acknowledged COMMIT remains acknowledged if later cleanup fails.
            _report_custody_failure()
        if cleanup_receipt is not None:
            cleanup_receipt.confirmed = (
                primary is None and cleanup_error is None and connection is not None
            )
