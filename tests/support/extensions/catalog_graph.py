"""Cross-backend graph mutation and SQL counts for disposable catalog fixtures."""


def commit_graph_fixture(storage):
    """Inject a committed write at the driver's real transaction boundary."""
    if type(storage.transactions).__module__.split(".")[2] == "sqlite":
        # SQLite's authorizer reserves transaction control for the owning adapter.
        storage.transactions._execute_owned_transaction("COMMIT")
    else:
        storage._connection.commit()


def write_graph_fixture(storage, sql, values):
    from importlib import import_module

    dialect = type(storage.transactions).__module__.split(".")[2]
    if dialect in ("sqlite", "postgresql"):
        storage._connection.execute(
            sql.replace("?", "%s") if dialect == "postgresql" else sql, values
        ).close()
    else:
        parts = sql.split("?")
        sql = "".join(
            part
            + (
                (f":{index + 1}" if dialect == "oracle" else f"%({index + 1})s")
                if index < len(values)
                else ""
            )
            for index, part in enumerate(parts)
        )
        import_module(f"branespace.data_layer.{dialect}.database.statements").execute(
            storage._connection,
            sql,
            values,
        )


def graph_acquisitions(meter, window, source, function):
    """Count the named SQL producer; callers must not select its memo wrapper.

    Native witness queries beneath a wrapper are separate statement families.
    They remain in meter.calls and in every full timer/acceptance SQL total.
    """
    return sum(
        call["window"] == window
        and call["method"] == "execute"
        and not call["driver_internal"]
        and any(source in site and site.endswith(":" + function) for site in call["sites"])
        for call in meter.calls
    )
