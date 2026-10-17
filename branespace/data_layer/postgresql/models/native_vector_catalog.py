"""Exact PostgreSQL native definitions; no adoption by object name alone."""

from branespace.data_layer.postgresql.models.native_vector_layout import layout_name
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutUnavailable


def _require(value):
    if not value:
        raise NativeVectorLayoutUnavailable("Native vector catalog differs from its intent.")


def extension_profile(connection, *, required=True):
    """Preinstalled, owner-controlled pgvector; never installs/upgrades extensions.

    The bounded R&D profile is PostgreSQL 17 and pgvector 0.8.7. Extension SQL
    is qualified explicitly, independent of the runtime's search path.
    """
    result = connection.execute(
        "SELECT e.oid,e.extversion,n.nspname AS schema,t.oid AS vector_type,o.oid AS opclass "
        "FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace "
        "JOIN pg_namespace instance ON instance.nspname=current_schema() "
        "JOIN pg_type t ON t.typnamespace=n.oid AND t.typname='vector' "
        "JOIN pg_opclass o ON o.opcnamespace=n.oid AND o.opcname='vector_cosine_ops' "
        "JOIN pg_am am ON am.oid=o.opcmethod AND am.amname='hnsw' "
        "WHERE e.extname='vector' AND e.extowner=n.nspowner AND e.extowner=instance.nspowner "
        "AND has_schema_privilege(current_user,n.oid,'USAGE') "
        "AND has_type_privilege(current_user,t.oid,'USAGE') "
        "AND NOT EXISTS (SELECT 1 FROM aclexplode(COALESCE(n.nspacl,acldefault('n',n.nspowner))) a "
        "WHERE a.privilege_type='CREATE' AND a.grantee<>n.nspowner) "
        "AND EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid='pg_type'::regclass "
        "AND d.objid=t.oid AND d.refclassid='pg_extension'::regclass AND d.refobjid=e.oid AND d.deptype='e') "
        "AND EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid='pg_opclass'::regclass "
        "AND d.objid=o.oid AND d.refclassid='pg_extension'::regclass AND d.refobjid=e.oid AND d.deptype='e')"
    ).fetchone()
    if (
        result is None
        or not 170000 <= connection.info.server_version < 180000
        or result["extversion"] != "0.8.7"
    ):
        if required:
            raise NativeVectorLayoutUnavailable(
                "Native vectors require the owner-controlled PostgreSQL 17 / pgvector 0.8.7 profile."
            )
        return None
    return result


def _relation(connection, name):
    return connection.execute(
        "SELECT c.oid,c.relkind,c.relpersistence,c.relowner,c.relrowsecurity,c.relforcerowsecurity,"
        "c.relispartition,c.reloptions,c.relacl,n.nspowner FROM pg_class c "
        "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=current_schema() AND c.relname=%s",
        (name,),
    ).fetchone()


def inspect_layout(connection, request, *, allow_index=False):
    table = layout_name(request.job_id)
    return inspect_definition(
        connection,
        table=table,
        columns=(
            ("job_id", "text", -1, "C"),
            ("message_id", "text", -1, "C"),
            ("vector_data", "vector", request.vector_space.dimensions, None),
        ),
        check_definition=f"CHECK (job_id = '{request.job_id}'::text)",
        referenced_table="relevance_message_vectors",
        allow_index=allow_index,
    )


def inspect_definition(
    connection, *, table, columns, check_definition, referenced_table, allow_index=False
):
    # Definitions come only from this adapter's closed message/Memory layouts.
    expected_columns = columns
    keys = list(range(1, len(columns)))
    relation = _relation(connection, table)
    if relation is None:
        return False
    profile = extension_profile(connection)
    _require(
        relation["relkind"] == "r"
        and relation["relpersistence"] == "p"
        and relation["relowner"] == relation["nspowner"]
        and not any(
            relation[k]
            for k in ("relrowsecurity", "relforcerowsecurity", "relispartition", "reloptions")
        )
    )
    columns = connection.execute(
        "SELECT attname,atttypid,atttypmod,attnotnull,atthasdef,attidentity,attgenerated,attisdropped,"
        "attacl,c.collname FROM pg_attribute a LEFT JOIN pg_collation c ON c.oid=a.attcollation "
        "WHERE a.attrelid=%s AND attnum>0 ORDER BY attnum",
        (relation["oid"],),
    ).fetchall()
    _require(len(columns) == len(expected_columns))
    types = connection.execute(
        "SELECT 'text'::regtype::oid AS text, 'bigint'::regtype::oid AS bigint"
    ).fetchone()
    types["vector"] = profile["vector_type"]
    for column, (name, kind, size, collation) in zip(columns, expected_columns, strict=True):
        kind = types[kind]
        _require(
            (column["attname"], column["atttypid"], column["atttypmod"], column["collname"])
            == (name, kind, size, collation)
            and column["attnotnull"]
            and not any(
                column[k]
                for k in ("atthasdef", "attidentity", "attgenerated", "attisdropped", "attacl")
            )
        )
    constraints = connection.execute(
        "SELECT conname,contype,convalidated,condeferrable,condeferred,conkey,confkey,confrelid,"
        "confdeltype,confupdtype,confmatchtype,pg_get_constraintdef(oid,true) AS definition "
        "FROM pg_constraint WHERE conrelid=%s",
        (relation["oid"],),
    ).fetchall()
    by_name = {c["conname"]: c for c in constraints}
    _require(set(by_name) == {table + s for s in ("_p", "_s", "_f")})
    _require(
        all(
            c["convalidated"] and not c["condeferrable"] and not c["condeferred"]
            for c in constraints
        )
    )
    primary, check, foreign = (by_name[table + s] for s in ("_p", "_s", "_f"))
    _require(primary["contype"] == "p" and primary["conkey"] == keys)
    _require(check["contype"] == "c" and check["definition"] == check_definition)
    base = connection.execute("SELECT %s::regclass::oid AS oid", (referenced_table,)).fetchone()[
        "oid"
    ]
    _require(
        foreign["contype"] == "f"
        and foreign["conkey"] == foreign["confkey"] == keys
        and foreign["confrelid"] == base
        and foreign["confdeltype"] == "c"
        and foreign["confupdtype"] == "a"
        and foreign["confmatchtype"] == "s"
    )
    indexes = connection.execute(
        "SELECT c.relname,i.indisvalid,i.indisready,i.indislive,i.indisprimary,i.indisunique,"
        "i.indkey::smallint[] AS keys,i.indexprs,i.indpred FROM pg_index i "
        "JOIN pg_class c ON c.oid=i.indexrelid WHERE i.indrelid=%s",
        (relation["oid"],),
    ).fetchall()
    native = [i for i in indexes if i["relname"] == table + "_a"]
    if native:
        _require(
            allow_index and inspect_native_index(connection, table, vector_column=len(columns))
        )
        indexes = [i for i in indexes if i not in native]
    _require(len(indexes) == 1)
    index = indexes[0]
    _require(
        index["relname"] == table + "_p"
        and index["keys"] == keys
        and all(
            index[k]
            for k in ("indisvalid", "indisready", "indislive", "indisprimary", "indisunique")
        )
        and index["indexprs"] is None
        and index["indpred"] is None
    )
    _require(
        not connection.execute(
            "SELECT 1 FROM pg_trigger WHERE tgrelid=%s AND NOT tgisinternal UNION ALL "
            "SELECT 1 FROM pg_rewrite WHERE ev_class=%s",
            (relation["oid"], relation["oid"]),
        ).fetchall()
    )
    return True


def inspect_index(connection, request):
    return inspect_native_index(connection, layout_name(request.job_id), vector_column=3)


def inspect_native_index(connection, table_name, *, vector_column):
    name = table_name + "_a"
    relation = _relation(connection, name)
    if relation is None:
        return False
    profile = extension_profile(connection)
    table = _relation(connection, table_name)
    _require(
        table is not None
        and relation["relkind"] == "i"
        and relation["relpersistence"] == "p"
        and relation["relowner"] == table["relowner"]
        and set(relation["reloptions"] or ()) == {"m=16", "ef_construction=64"}
    )
    index = connection.execute(
        "SELECT i.indrelid,i.indisvalid,i.indisready,i.indislive,i.indisunique,i.indisprimary,"
        "i.indnkeyatts,i.indnatts,i.indkey::smallint[] AS keys,i.indclass::oid[] AS classes,"
        "i.indoption::smallint[] AS options,i.indexprs,i.indpred,am.amname FROM pg_index i "
        "JOIN pg_class c ON c.oid=i.indexrelid JOIN pg_am am ON am.oid=c.relam WHERE i.indexrelid=%s",
        (relation["oid"],),
    ).fetchone()
    _require(
        index is not None
        and index["indrelid"] == table["oid"]
        and index["amname"] == "hnsw"
        and all(index[k] for k in ("indisvalid", "indisready", "indislive"))
        and not index["indisunique"]
        and not index["indisprimary"]
        and index["indnkeyatts"] == index["indnatts"] == 1
        and index["keys"] == [vector_column]
        and index["classes"] == [profile["opclass"]]
        and index["options"] == [0]
        and index["indexprs"] is None
        and index["indpred"] is None
    )
    return True


def inspect_grants(connection, request, runtime_user):
    return inspect_table_grants(connection, layout_name(request.job_id), runtime_user)


def inspect_table_grants(connection, table, runtime_user):
    relation = _relation(connection, table)
    _require(relation is not None)
    actual = connection.execute(
        "SELECT a.grantee,a.privilege_type,a.is_grantable FROM "
        "aclexplode(COALESCE(%s::aclitem[],acldefault('r',%s::oid))) a WHERE a.grantee<>%s",
        (relation["relacl"], relation["relowner"], relation["relowner"]),
    ).fetchall()
    role = connection.execute(
        "SELECT oid FROM pg_roles WHERE rolname=%s", (runtime_user,)
    ).fetchone()
    _require(role is not None)
    values = {(a["grantee"], a["privilege_type"], a["is_grantable"]) for a in actual}
    expected = {(role["oid"], p, False) for p in ("SELECT", "INSERT", "DELETE")}
    _require(not values or values == expected)
    return values == expected
