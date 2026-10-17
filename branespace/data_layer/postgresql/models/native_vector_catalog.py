"""Exact PostgreSQL native definitions; no adoption by object name alone."""

from branespace.data_layer.postgresql.models.native_vector_layout import index_name, layout_name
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
    _require(len(columns) == 3)
    text_type = connection.execute("SELECT 'text'::regtype::oid AS oid").fetchone()["oid"]
    for column, (name, kind, size, collation) in zip(
        columns,
        (
            ("job_id", text_type, -1, "C"),
            ("message_id", text_type, -1, "C"),
            ("vector_data", profile["vector_type"], request.vector_space.dimensions, None),
        ),
        strict=True,
    ):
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
    _require(primary["contype"] == "p" and primary["conkey"] == [1, 2])
    _require(
        check["contype"] == "c"
        and check["definition"] == f"CHECK (job_id = '{request.job_id}'::text)"
    )
    base = connection.execute(
        "SELECT 'relevance_message_vectors'::regclass::oid AS oid"
    ).fetchone()["oid"]
    _require(
        foreign["contype"] == "f"
        and foreign["conkey"] == foreign["confkey"] == [1, 2]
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
    native = [i for i in indexes if i["relname"] == index_name(request.job_id)]
    if native:
        _require(allow_index and inspect_index(connection, request))
        indexes = [i for i in indexes if i not in native]
    _require(len(indexes) == 1)
    index = indexes[0]
    _require(
        index["relname"] == table + "_p"
        and index["keys"] == [1, 2]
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
    name = index_name(request.job_id)
    relation = _relation(connection, name)
    if relation is None:
        return False
    profile = extension_profile(connection)
    table = _relation(connection, layout_name(request.job_id))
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
        and index["keys"] == [3]
        and index["classes"] == [profile["opclass"]]
        and index["options"] == [0]
        and index["indexprs"] is None
        and index["indpred"] is None
    )
    return True


def inspect_grants(connection, request, runtime_user):
    relation = _relation(connection, layout_name(request.job_id))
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
