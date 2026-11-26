"""Disposable, isolated native Oracle schemas for adapter contract tests."""

from __future__ import annotations

import json
import os
import secrets
import subprocess
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from branespace.kernel.services.branes.service import BraneRegistryService

try:
    import oracledb
except ModuleNotFoundError:
    oracledb = None

ORACLE_AVAILABLE = bool(oracledb and os.environ.get("BRANESPACE_TEST_ORACLE_FIXTURE"))
ORACLE_REQUIRED = "requires the optional Oracle driver and an explicit disposable Oracle fixture"


class _LostAcknowledgement:
    def __init__(self, connection, operation):
        self.connection, self.operation = connection, operation

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def commit(self):
        self.connection.commit()
        if self.operation == "commit":
            raise OSError("synthetic lost acknowledgement")

    def rollback(self):
        self.connection.rollback()
        if self.operation == "rollback":
            raise OSError("synthetic lost acknowledgement")


class OracleFixture:
    initialize_storage = True

    @classmethod
    def setUpClass(cls):
        from uuid import uuid4

        from branespace.data_layer.oracle.database.connection import (
            OracleDestination,
        )
        from branespace.data_layer.oracle.database.locks import session_lock
        from branespace.data_layer.oracle.database.migrations import (
            load_migrations,
            run_forward_migrations,
        )
        from branespace.data_layer.oracle.database.schema import _claim
        from branespace.data_layer.oracle.runtime.privileges import grant_runtime_access
        from branespace.kernel.domain.substrate.storage import CoreStoreIdentity

        stage = Path(os.environ["BRANESPACE_TEST_ORACLE_FIXTURE"])
        ready = json.loads((stage / "ready.json").read_text())
        cls.native = dict(
            host="127.0.0.1",
            port=ready["port"],
            service_name=ready["service_name"],
            tcp_connect_timeout=5,
            retry_count=0,
        )
        cls.admin_user = os.environ.get("BRANESPACE_TEST_ORACLE_ADMIN_USER", "sys")
        cls.admin_password = os.environ.get("BRANESPACE_TEST_ORACLE_ADMIN_PASSWORD")
        if cls.admin_password is None:
            credentials = json.loads((stage / "credentials.json").read_text())
            cls.admin_password = credentials["password"]
            cls.admin_user = credentials.get("user", cls.admin_user)
        owner, runtime = (
            "BRANE_T_" + secrets.token_hex(6).upper(),
            "BRANE_R_" + secrets.token_hex(6).upper(),
        )
        owner_password, runtime_password = ("R" + secrets.token_hex(20) + "x9" for _ in range(2))
        cls.created_users = []
        cls.addClassCleanup(cls.drop_users)
        with cls.admin() as connection, connection.cursor() as cursor:
            for name, password in ((owner, owner_password), (runtime, runtime_password)):
                quota = "128M" if name == owner else "64M"
                cursor.execute(
                    f'CREATE USER {name} IDENTIFIED BY "{password}" DEFAULT TABLESPACE USERS QUOTA {quota} ON USERS'
                )
                cls.created_users.append(name)
                cursor.execute(f"GRANT CREATE SESSION TO {name}")
                cls.grant_session_lock(cursor, name)
            cursor.execute(
                f"GRANT CREATE TABLE, CREATE TRIGGER, CREATE SEQUENCE, CREATE VIEW, CREATE PROCEDURE TO {owner}"
            )
            cls.grant_sys_package(cursor, owner, "DBMS_CRYPTO")
            cls.grant_resource_inspection(cursor, owner)
        backup_directory = os.environ.get("BRANESPACE_TEST_ORACLE_PUMP_DIRECTORY", "")
        if backup_directory:
            import re

            if re.fullmatch(r"[A-Z][A-Z0-9_]{0,29}", backup_directory) is None:
                raise RuntimeError("Disposable Oracle backup directory is invalid.")
            with cls.admin() as connection, connection.cursor() as cursor:
                cursor.execute("GRANT EXECUTE ON SYS.DBMS_FLASHBACK TO " + owner)
                cursor.execute("GRANT READ,WRITE ON DIRECTORY " + backup_directory + " TO " + owner)
        cls.owner = OracleDestination(
            host="127.0.0.1",
            port=ready["port"],
            service_name=ready["service_name"],
            user=owner,
            namespace=owner,
            password=lambda: owner_password,
            local_tcp=True,
            backup_directory=backup_directory,
        )
        cls.runtime = replace(cls.owner, user=runtime, password=lambda: runtime_password)
        cls.initialization_identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "1" * 64)
        if cls.initialize_storage:
            with oracledb.connect(user=owner, password=owner_password, **cls.native) as connection:
                connection.call_timeout = 5000
                with session_lock(connection, owner, "initialization") as lease:
                    _claim(connection, cls.initialization_identity, load_migrations())
                    run_forward_migrations(connection, require_custody=lease.require_held)
                    grant_runtime_access(connection, cls.runtime)

    @classmethod
    def grant_session_lock(cls, cursor, name):
        cls.grant_sys_package(cursor, name, "DBMS_LOCK")

    @classmethod
    def grant_sys_package(cls, cursor, name, package):
        cls._grant_sys_privilege(cursor, name, "EXECUTE", package)

    @classmethod
    def grant_resource_inspection(cls, cursor, name):
        cls._grant_sys_privilege(cursor, name, "SELECT", "V_$SYSTEM_PARAMETER")

    @classmethod
    def _grant_sys_privilege(cls, cursor, name, privilege, object_name):
        if (privilege, object_name) not in {
            ("EXECUTE", "DBMS_LOCK"),
            ("EXECUTE", "DBMS_CRYPTO"),
            ("SELECT", "V_$SYSTEM_PARAMETER"),
        } or name not in cls.created_users:
            raise RuntimeError("Disposable Oracle object grant is outside fixture custody.")
        container = os.environ.get("BRANESPACE_TEST_ORACLE_SYSDBA_CONTAINER")
        if container is None:
            cursor.execute(f"GRANT {privilege} ON SYS.{object_name} TO {name}")
            return
        # A local SYSTEM fixture cannot grant SYS-owned package privileges.
        # This explicit test-only hook grants only a user this fixture created.
        if name not in cls.created_users or cls.native["service_name"] != "FREEPDB1":
            raise RuntimeError("Disposable Oracle DBA grant target is invalid.")
        result = subprocess.run(
            ["docker", "exec", "-i", container, "sqlplus", "-s", "/", "as", "sysdba"],
            input=(
                "whenever sqlerror exit failure\nalter session set container=FREEPDB1;\n"
                f"GRANT {privilege} ON SYS.{object_name} TO {name};\nexit\n"
            ),
            text=True,
            capture_output=True,
            timeout=20,
            check=False,
        )
        if result.returncode:
            raise RuntimeError("Disposable Oracle object grant failed.")

    @classmethod
    def admin(cls):
        return oracledb.connect(
            user=cls.admin_user,
            password=cls.admin_password,
            **({"mode": oracledb.AUTH_MODE_SYSDBA} if cls.admin_user.lower() == "sys" else {}),
            **cls.native,
        )

    @classmethod
    def drop_users(cls):
        # Native Data Pump jobs survive a disconnected test client. Cancel only
        # jobs in this fixture's newly generated owner before removing its users.
        owner = getattr(cls, "owner", None)
        if owner is not None and owner.user in cls.created_users and owner.backup_directory:
            import re

            with oracledb.connect(
                user=owner.user, password=owner.password(), **cls.native
            ) as native:
                native.call_timeout = 20000
                with native.cursor() as cursor:
                    jobs = cursor.execute(
                        "SELECT job_name,state FROM user_datapump_jobs"
                    ).fetchall()
                    for name, state in jobs:
                        if re.fullmatch(r"BR_[EVR]_[0-9A-F]{24}", name) is None:
                            raise RuntimeError("Unrecognized job in disposable Oracle fixture.")
                        if state != "NOT RUNNING":
                            handle = cursor.callfunc("DBMS_DATAPUMP.ATTACH", int, [name])
                            cursor.callproc("DBMS_DATAPUMP.STOP_JOB", [handle, 1, 0, 0])
                        if cursor.execute(
                            "SELECT 1 FROM user_tables WHERE table_name=:1", [name]
                        ).fetchone():
                            cursor.execute('DROP TABLE "' + name + '" PURGE')
                        filename = (name.replace("BR_V_", "BR_R_", 1)).lower() + ".dmp"
                        source = cursor.execute(
                            "SELECT BFILENAME(:1,:2) FROM dual", [owner.backup_directory, filename]
                        ).fetchone()[0]
                        if source.fileexists():
                            cursor.callproc("UTL_FILE.FREMOVE", [owner.backup_directory, filename])
        with cls.admin() as connection, connection.cursor() as cursor:
            for name in reversed(cls.created_users):
                cursor.execute(f"DROP USER {name} CASCADE")

    @contextmanager
    def without_message_projection_for_corruption(self):
        """Inject corrupt canonical facts independently of the message projection."""
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute

        if self.owner.user not in self.created_users:
            raise RuntimeError("Corruption injection requires a disposable Oracle owner.")
        # Keep DDL outside the application writer: Oracle DDL commits implicitly.
        with open_connection(self.owner) as connection:
            execute(connection, "ALTER TRIGGER conversation_relevance_event DISABLE")
            try:
                yield
            finally:
                execute(connection, "ALTER TRIGGER conversation_relevance_event ENABLE")

    @contextmanager
    def session(self, *, owner=False, lost=None):
        from branespace.data_layer.oracle.database.connection import (
            OracleCleanupReceipt,
            open_connection,
        )
        from branespace.data_layer.oracle.governance.authority.commands import (
            OracleCommandIdempotencyRegistry,
        )
        from branespace.data_layer.oracle.substrate.branes import OracleBraneStore
        from branespace.data_layer.oracle.substrate.events import OracleEventStore
        from branespace.data_layer.oracle.substrate.relations import OracleRelationStore
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        cleanup = OracleCleanupReceipt()
        with open_connection(
            self.owner if owner else self.runtime, cleanup_receipt=cleanup
        ) as native:
            connection = native if lost is None else _LostAcknowledgement(native, lost)
            transactions = OracleUnitOfWork(connection)
            events = OracleEventStore(connection, transactions)
            branes = OracleBraneStore(connection, transactions)
            relations = OracleRelationStore(connection, transactions)
            yield SimpleNamespace(
                connection=connection,
                cleanup_receipt=cleanup,
                transactions=transactions,
                events=events,
                branes=branes,
                relations=relations,
                commands=OracleCommandIdempotencyRegistry(connection, transactions),
                service=BraneRegistryService(
                    branes=branes, relations=relations, events=events, transactions=transactions
                ),
            )
