"""Fixed native programs used by managed inspections, never retained facts."""

from importlib import import_module

from branespace.data_layer.common.transactions.fact_readers import (
    installed_fact_components,
)


class ManagedComponents:
    def __init__(self, dialect):
        self.facts = installed_fact_components(dialect)
        self.dialect = dialect
        base = f"branespace.data_layer.{dialect}"
        self.namespace = import_module(base + ".runtime.namespace")
        self.history = import_module(base + ".runtime.history")
        self.exclusions = import_module(base + ".runtime.exclusions")
        if dialect == "sqlite":
            self.identity = import_module(base + ".substrate.identity.current")
            self.ownership = import_module(base + ".substrate.identity.ownership")
            self.metadata = import_module(base + ".agents.conversation_turns.private_metadata")
            self.queries = import_module(base + ".agents.conversation_turns.store")
            self.event = import_module(base + ".substrate.events.store").event_from_row
        else:
            self.identity = import_module(base + ".governance.identity.current")
            self.managed_identity = import_module(base + ".governance.identity.managed_identity")
            self.ownership = import_module(
                base
                + ".governance.identity."
                + ("resource_ownership" if dialect == "postgresql" else "ownership")
            )
            self.metadata = import_module(base + ".agents.conversations.metadata")
            self.queries = (
                self.metadata
                if dialect == "postgresql"
                else import_module(base + ".agents.conversations.queries")
            )
            self.event = import_module(base + ".substrate.events")._event

    def bind(self, name):
        return ":" + name if self.dialect in {"sqlite", "oracle"} else "%(" + name + ")s"

    def limit(self, sql, maximum):
        if self.dialect == "sqlserver":
            return sql.replace("SELECT ", f"SELECT TOP ({maximum}) ", 1)
        return sql + (
            f" FETCH FIRST {maximum} ROWS ONLY" if self.dialect == "oracle" else f" LIMIT {maximum}"
        )

    def json_text(self, column, field):
        if self.dialect == "sqlite":
            return f"json_extract({column}, '$.{field}') COLLATE BINARY"
        if self.dialect == "postgresql":
            return f"({column}::jsonb ->> '{field}') COLLATE \"C\""
        if self.dialect == "mysql":
            return f"JSON_UNQUOTE(JSON_EXTRACT({column}, '$.{field}')) COLLATE utf8mb4_0900_bin"
        if self.dialect == "oracle":
            return f"JSON_VALUE({column}, '$.{field}' RETURNING VARCHAR2(4000)) COLLATE BINARY"
        return f"JSON_VALUE({column}, '$.{field}') COLLATE Latin1_General_100_BIN2"

    def json_equal(self, column, field, value):
        if self.dialect == "oracle":
            return (
                f'JSON_EXISTS({column}, \'$?(@.{field}.type() == "string" && '
                f'@.{field} == $selected)\' PASSING {value} AS "selected")'
            )
        if self.dialect == "sqlserver":
            return (
                f"[__core__].core_json_type({column},N'$',N'{field}')=1 AND "
                "CONVERT(varbinary(max),([__core__].core_json_scalar("
                f"{column},N'$',N'{field}',N'1') COLLATE Latin1_General_100_BIN2_UTF8))="
                f"CONVERT(varbinary(max),{value})"
            )
        if self.dialect == "mysql":
            return (
                f"(JSON_TYPE(JSON_EXTRACT({column}, '$.{field}')) COLLATE "
                "utf8mb4_0900_bin)='STRING' AND "
                f"BINARY JSON_UNQUOTE(JSON_EXTRACT({column}, '$.{field}'))=BINARY {value}"
            )
        return self.json_text(column, field) + "=" + value

    def read(self, connection, sql, parameters, *, clobs=()):
        if self.dialect == "oracle" and clobs:
            # Small JSON selectors use ordinary binds, preserving warm native
            # transports. The established large-selector CLOB path stays intact.
            clobs = tuple(name for name in clobs if len(parameters[name].encode("utf-8")) > 4000)
            return self.facts.statements.rows(connection, sql, parameters, clob_parameters=clobs)
        return self.facts.read(connection, sql, parameters)
