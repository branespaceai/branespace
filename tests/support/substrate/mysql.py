"""Explicit disposable MySQL databases for native provider contract tests."""

import json
import os
import secrets
import ssl
from dataclasses import dataclass, replace
from importlib.util import find_spec
from pathlib import Path
from uuid import uuid4

MYSQL_AVAILABLE = bool(find_spec("pymysql") and os.environ.get("BRANESPACE_TEST_MYSQL_FIXTURE"))
MYSQL_REQUIRED = "requires PyMySQL and an explicit disposable MySQL TLS fixture"


@dataclass(frozen=True)
class MySQLFixture:
    owner: object
    runtime: object
    identity: object


def initialize_fixture(test, *, initialize=True):
    import pymysql

    from branespace.data_layer.mysql.database.connection import MySQLDestination, open_connection
    from branespace.data_layer.mysql.database.schema import initialize_mysql_core
    from branespace.data_layer.mysql.runtime.privileges import grant_runtime_access
    from branespace.kernel.domain.substrate.storage import CoreStoreIdentity

    stage = Path(os.environ["BRANESPACE_TEST_MYSQL_FIXTURE"])
    ready = json.loads((stage / "ready.json").read_text())
    context = ssl.create_default_context(cafile=ready["tls_root_certificate"])
    root_password = (stage / "root-password").read_text()

    def admin():
        return pymysql.connect(
            host="127.0.0.1",
            port=ready["port"],
            user="root",
            password=root_password,
            ssl=context,
            autocommit=True,
            connect_timeout=5,
            read_timeout=10,
            write_timeout=5,
        )

    database = "brane_t_" + secrets.token_hex(6)
    operator = "brane_o_" + secrets.token_hex(6)
    runtime = "brane_r_" + secrets.token_hex(6)
    passwords = {user: secrets.token_urlsafe(28) for user in (operator, runtime)}
    created = []

    def cleanup():
        with admin() as connection, connection.cursor() as cursor:
            cursor.execute("DROP DATABASE IF EXISTS `" + database + "`")
            for user in created:
                cursor.execute("DROP USER %s@'%%'", (user,))

    test.addCleanup(cleanup)
    with admin() as connection, connection.cursor() as cursor:
        cursor.execute(
            "CREATE DATABASE `" + database + "` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin"
        )
        for user, password in passwords.items():
            cursor.execute("CREATE USER %s@'%%' IDENTIFIED BY %s", (user, password))
            created.append(user)
        cursor.execute(
            "GRANT ALL PRIVILEGES ON `"
            + database.replace("_", r"\_")
            + "`.* TO %s@'%%' WITH GRANT OPTION",
            (operator,),
        )
    owner = MySQLDestination(
        "127.0.0.1",
        ready["port"],
        database,
        operator,
        lambda: passwords[operator],
        tls_root_certificate=Path(ready["tls_root_certificate"]),
        tls_root_sha256=ready["tls_root_sha256"],
    )
    member = replace(owner, user=runtime, password=lambda: passwords[runtime])
    identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "1" * 64)
    if initialize:
        initialize_mysql_core(owner, identity)
        with open_connection(owner) as connection:
            grant_runtime_access(connection, member)
    return MySQLFixture(owner, member, identity)
