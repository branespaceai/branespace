"""Explicit disposable SQL Server databases for native provider contracts."""

import json
import os
import secrets
from contextlib import closing
from dataclasses import dataclass, replace
from importlib.util import find_spec
from pathlib import Path
from uuid import uuid4

SQLSERVER_AVAILABLE = bool(
    find_spec("pyodbc") and os.environ.get("BRANESPACE_TEST_SQLSERVER_FIXTURE")
)
SQLSERVER_REQUIRED = "requires pyodbc, Microsoft ODBC 18 and an explicit SQL Server TLS fixture"


@dataclass(frozen=True)
class SQLServerFixture:
    owner: object
    runtime: object
    identity: object
    admin: object
    connections: object
    operator_connections: object


def initialize_fixture(test, *, initialize=True):
    import pyodbc

    from branespace.data_layer.sqlserver.database.connection import (
        SQLServerDestination,
        open_connection,
    )
    from branespace.data_layer.sqlserver.database.schema import initialize_sqlserver_core
    from branespace.data_layer.sqlserver.runtime.privileges import grant_runtime_access
    from branespace.data_layer.sqlserver.transactions.ownership import SQLServerRuntimeConnections
    from branespace.kernel.domain.substrate.storage import CoreStoreIdentity

    stage = Path(os.environ["BRANESPACE_TEST_SQLSERVER_FIXTURE"])
    ready = json.loads((stage / "ready.json").read_text())
    password = (stage / "admin-password").read_text()

    def admin():
        connection = pyodbc.connect(
            "DRIVER={ODBC Driver 18 for SQL Server};SERVER=tcp:127.0.0.1,"
            + str(ready["port"])
            + ";UID=sa;PWD={"
            + password.replace("}", "}}")
            + "};HostnameInCertificate=localhost;Encrypt=strict;"
            "TrustServerCertificate=no;ConnectRetryCount=0",
            autocommit=True,
            timeout=5,
        )
        connection.timeout = 10
        return connection

    database = "brane_t_" + secrets.token_hex(6)
    operator = "brane_o_" + secrets.token_hex(6)
    runtime = "brane_r_" + secrets.token_hex(6)
    passwords = {user: "Aa1!" + secrets.token_urlsafe(28) for user in (operator, runtime)}
    created = []
    database_created = False

    def cleanup():
        with closing(admin()) as connection, closing(connection.cursor()) as cursor:
            if database_created:
                cursor.execute(
                    "ALTER DATABASE " + database + " SET SINGLE_USER WITH ROLLBACK IMMEDIATE"
                )
                cursor.execute("DROP DATABASE " + database)
            for user in created:
                cursor.execute("DROP LOGIN " + user)

    test.addCleanup(cleanup)
    with closing(admin()) as connection, closing(connection.cursor()) as cursor:
        cursor.execute("CREATE DATABASE " + database)
        database_created = True
        cursor.execute("ALTER DATABASE " + database + " SET ALLOW_SNAPSHOT_ISOLATION ON")
        for user, secret in passwords.items():
            cursor.execute(
                "CREATE LOGIN " + user + " WITH PASSWORD='" + secret + "',CHECK_POLICY=ON"
            )
            created.append(user)
        cursor.execute("USE " + database)
        cursor.execute("ALTER AUTHORIZATION ON DATABASE::" + database + " TO " + operator)
        cursor.execute(
            "CREATE USER " + runtime + " FOR LOGIN " + runtime + " WITH DEFAULT_SCHEMA=dbo"
        )
    media = None
    if {"client_media_root", "server_media_root"} <= ready.keys():
        from branespace.data_layer.common.native_files.sqlserver import SQLServerMediaLocation

        media = SQLServerMediaLocation(
            Path(ready["client_media_root"]), ready["server_media_root"], "10001", "10002"
        )
    owner = SQLServerDestination(
        "127.0.0.1",
        ready["port"],
        database,
        "dbo",
        operator,
        lambda: passwords[operator],
        tls_server_name="localhost",
        backup_media=media,
    )
    member = replace(owner, user=runtime, password=lambda: passwords[runtime])
    identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "1" * 64)
    if initialize:
        initialize_sqlserver_core(owner, identity)
        with open_connection(owner) as connection:
            grant_runtime_access(connection, member)
    connections = SQLServerRuntimeConnections(member)
    operator_connections = SQLServerRuntimeConnections(owner, retain=False)
    test.addCleanup(connections.close)
    test.addCleanup(operator_connections.close)
    return SQLServerFixture(owner, member, identity, admin, connections, operator_connections)


def provision_recovery_workspace(test, native):
    from branespace.data_layer.sqlserver.database.statements import identifier
    from branespace.data_layer.sqlserver.runtime.privileges import recovery_database

    name = identifier(recovery_database(native.owner.database))
    with closing(native.admin()) as connection, closing(connection.cursor()) as cursor:
        cursor.execute("CREATE DATABASE " + name)
        cursor.execute("ALTER DATABASE " + name + " SET ALLOW_SNAPSHOT_ISOLATION ON")
        cursor.execute(
            "ALTER AUTHORIZATION ON DATABASE::" + name + " TO " + identifier(native.owner.user)
        )
        cursor.execute("ALTER DATABASE " + name + " SET RESTRICTED_USER")

    def cleanup():
        with closing(native.admin()) as connection, closing(connection.cursor()) as cursor:
            cursor.execute("ALTER DATABASE " + name + " SET SINGLE_USER WITH ROLLBACK IMMEDIATE")
            cursor.execute("DROP DATABASE " + name)

    test.addCleanup(cleanup)


def private_archive_directory(test):
    """Create an exact Core-only output directory, separate from shared SQL media."""
    from tempfile import TemporaryDirectory

    root = Path(test.enterContext(TemporaryDirectory())).resolve()
    if os.name != "nt":
        return root
    from branespace.data_layer.common.native_files.windows_api import WindowsDatabaseApi

    api = WindowsDatabaseApi()
    directory = root / "private"
    with api.security.descriptor("mutable") as descriptor:
        handle = api.open(
            None,
            "\\??\\" + str(directory),
            directory=True,
            create=True,
            writable=True,
            descriptor=descriptor,
        )
    api.close(handle)
    return directory


def restore_fixture_runtime_artifact_acls(home):
    """Owner cleanup of this disposable home's sealed Windows artifact paths only."""
    if os.name != "nt":
        return
    root = Path(home) / "runtime_artifacts"
    try:
        root.lstat()
    except FileNotFoundError:
        return
    import ctypes as c

    from branespace.app.runtime.plugins.artifact_windows import validate_windows_component
    from branespace.app.runtime.plugins.artifact_windows_native import WindowsArtifactApi

    api = WindowsArtifactApi()
    kernel = c.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [
        c.c_wchar_p,
        c.c_uint32,
        c.c_uint32,
        c.c_void_p,
        c.c_uint32,
        c.c_uint32,
        c.c_void_p,
    ]
    create.restype = c.c_void_p

    def restore(parent, entry):
        validate_windows_component(entry.name)
        if entry.attributes & 0x400:
            raise OSError("native fixture cleanup refuses artifact reparses")
        path = parent / entry.name
        # READ_CONTROL | WRITE_DAC | READ_ATTRIBUTES | READ_DATA/LIST_DIRECTORY.
        handle = create(str(path), 0x60081, 7, None, 3, 0x02200000, None)
        if handle in {None, c.c_void_p(-1).value}:
            raise OSError("native fixture cleanup could not open owned artifact")
        try:
            facts = api.facts(handle)
            if facts.identifier != entry.identifier or facts.directory != entry.directory:
                raise OSError("native fixture cleanup artifact identity changed")
            api.security.inspect(handle)  # Require the exact owner and protected private ACL.
            if facts.directory:
                for child in api.entries(handle):
                    restore(path, child)
            with api.security.descriptor("mutable") as descriptor:
                present, defaulted, dacl = c.c_int32(), c.c_int32(), c.c_void_p()
                security = api.security._api
                if (
                    not security.GetSecurityDescriptorDacl(
                        descriptor.pointer, c.byref(present), c.byref(dacl), c.byref(defaulted)
                    )
                    or not present.value
                    or not dacl.value
                    or defaulted.value
                ):
                    raise OSError("native fixture cleanup descriptor is unavailable")
                if security.SetSecurityInfo(handle, 1, 0x80000004, None, None, dacl, None):
                    raise OSError("native fixture cleanup could not restore owned artifact ACL")
            if api.security.inspect(handle) != "mutable":
                raise OSError("native fixture cleanup artifact ACL was not restored")
        finally:
            api.close(handle)

    with api.root(root) as handle:  # Reject reparses in the root and its ancestors too.
        if api.security.inspect(handle) != "mutable":
            raise OSError("native fixture cleanup artifact root is not private")
        for entry in api.entries(handle):
            restore(root, entry)
