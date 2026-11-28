# Managed Core storage: bounded R&D operation

This is implementation guidance, not architecture authority or release
qualification. ADR-174 and ADR-175 govern the service and storage boundaries.

For the complete ID, captain, node-enrollment and local Shell sequence, see the
[fresh managed workspace walkthrough](managed-workspace-rd.md). Its verification
status and prerequisites are explicit; this document covers storage custody.

The admitted `managed-core.model-only.v1` profile can use PostgreSQL, Oracle,
MySQL or SQL Server for the managed
service's implemented conversation, identity, plugin configuration and model
execution paths. It is distinct from the personal Core profile, which has its own
startup factory and onboarding path for each engine. Managed admission does not expose
ordinary local background services or arbitrary plugin-private storage.
Personal onboarding still defaults to SQLite without registration.

## Prepare an explicit destination

For PostgreSQL, install the `server`, `identity` and `postgres` extras. The administrator supplies
an existing PostgreSQL database, an unused dedicated Core schema name, a schema
operator role and a distinct runtime login role. The operator must be able to
create that schema and grant privileges to the existing runtime role. Setup does
not create database users or passwords. The runtime role must not inherit
superuser, role administration, database/schema creation, ownership or maintenance
authority. Admission verifies these restrictions.

ID may occupy a separate namespace in the same physical database. Core's setup
and migration grants apply only to its dedicated namespace; ID retains its own
roles, migrations and OIDC boundary. An existing enterprise OIDC issuer is also
possible. This storage setup neither registers an identity account nor grants
managed membership or node enrollment.

Write a private, owner-only (`0600`) destination JSON file. All values below are
examples; choose the actual destination deliberately. Credential references must
already resolve through the host's pre-Core vault. Do not put passwords in this
file, command arguments or service policy.

```json
{
  "host": "database.example.internal",
  "port": 5432,
  "database": "branespace",
  "namespace": "core_team",
  "runtime_user": "core_runtime",
  "operator_user": "core_operator",
  "runtime_secret_ref": "os:core_runtime.password",
  "operator_secret_ref": "os:core_operator.password",
  "tls_root_certificate": "/absolute/path/company-ca.pem",
  "tls_root_sha256": "REPLACE_WITH_THE_64_CHARACTER_SHA256_OF_THE_CA_FILE"
}
```

There are two supported pre-Core credential paths. An administrator can provision
existing `os:` references in the host OS vault independently of Core; this command
only reads them. Alternatively, change the references to, for example,
`env:BRANESPACE_CORE_OPERATOR` and `env:BRANESPACE_CORE_RUNTIME`, and have the
service manager or an approved secret-injection tool supply those environment
variables to init, maintenance and service processes. No personal SQLite home is
needed for either path. The host environment and OS account belong to the trusted
operator boundary. Keep raw values out of shell history, JSON, examples, logs and
command arguments; do not use a durable plaintext environment file as ordinary
Core configuration.

The TLS hostname must match the database certificate. TLS verification is always
required by this profile. The CA bytes and every destination/role/reference field
are bound to the initial receipt. Changing this file cannot redirect an existing
home. Secret values may rotate behind unchanged references.

```sh
branespace managed-service init \
  --home /absolute/path/managed-core \
  --destination /absolute/path/core-destination.json
```

Initialization records a private staged binding, claims the empty namespace with
that exact store/history identity, applies checksummed native migrations,
provisions the namespace lifecycle and grants the runtime role its scoped table
access. It publishes the current binding only after a runtime connection verifies
readiness. No local SQLite Core mirror is created.

Setup validation, credential probing and initialization use the same captured
managed storage factory as runtime storage, operator access and namespace
lifecycle. The adapter receives exact destination bytes, revision and read-only
credential resolution; it does not read host bootstrap files. Factory construction
does not open a connection or resolve a credential. Restored selections supply
the new admitted history when composing services.
Managed destination setup and initialization also accept an explicitly admitted
coordinate package through `--storage-provider`; see the
[package guide](core-storage-packages-rd.md). Its factory supplies storage,
namespace, maintenance and restoration ports. The
[managed restore workflow](managed-core-restore-rd.md) retains the exact selected
artifact, independent captain custody and same-deployment recovery policy.

A foreign or populated unbound schema is refused. If initialization is interrupted,
retain the same source artifact, home, destination and staged receipt, then rerun
that exact command. The native initialization lock excludes a still-live attempt;
committed migration receipts and canonical confirmation determine recovery. Do not
delete the binding to force attachment or edit the header to adopt another store.

## Oracle destination

Install the `oracle` extra instead of `postgres` for this Core store. The current
R&D profile has native evidence on Oracle **23.26.3.0.0** with
**python-oracledb 26.0.1** in Thin mode. Other Oracle versions and production
topologies have not been qualified. This does not qualify Oracle as ID's own
identity database; ID remains an independently deployed OIDC issuer.

A DBA provisions two dedicated uppercase accounts with names of at most 30
characters. The owner has a sufficient tablespace quota and `CREATE SESSION`,
`CREATE TABLE`, `CREATE TRIGGER`, `CREATE SEQUENCE`, `CREATE VIEW`, and
`CREATE PROCEDURE`, plus a direct `EXECUTE` grant on `SYS.DBMS_CRYPTO`.
The separate runtime user
has `CREATE SESSION`, without ownership or system maintenance authority. Both
need a DBA-provisioned `EXECUTE` grant on `SYS.DBMS_LOCK`. Initialization grants
the runtime account its exact Core table privileges and SELECT on the adapter's
read-only native-index metadata view. Do not use `SYS` or `SYSTEM`
as either Core account. The migration account is the dedicated schema owner;
an existing populated schema cannot be adopted. The runtime receives `EXECUTE`
only on the adapter's pure `SCOPED_FACT_COORDINATE` and
`PROJECTION_SOURCE_COORDINATE` functions, which hash complete length-framed grant
and projection-source selectors; it receives no `DBMS_CRYPTO` or mutating-routine
authority. Updating an existing owner to migration 0024 requires the DBA to add
these owner privileges before maintenance. An independently provisioned recovery
workspace needs the same `CREATE PROCEDURE` and direct `DBMS_CRYPTO` grant so
native backup restoration can reconstruct the exact routines. Missing privileges
fail admission; ordinary Core cannot grant them to itself.

For a separately admitted native host-relevance workflow, the DBA must enable
and size Oracle's effective Vector Pool before HNSW index preparation. Account
for both serving slots per projection scope and other native vector workloads;
the applicable CDB/PDB settings depend on the Oracle memory-management mode.
The owner's tablespace quota must also cover Oracle-created auxiliary objects;
a small vector count does not imply a small initial index allocation.
The HNSW maintenance owner additionally needs `SELECT ON SYS.V_$SYSTEM_PARAMETER`.
The runtime account receives no such grant. Before entering a new table or index
DDL intent, the adapter reads only `vector_memory_size` and `sga_target` through
the existing operator connection. It rejects a global zero vector setting or
both local targets at zero. A positive local SGA target permits the documented
automatic-growth mode even when the PDB vector setting is zero.
These are necessary configuration checks, not a memory reservation: a PDB view
can hide a disabled CDB behind a local override, and quota, parent limits or
concurrent allocation can still reject an index build. Existing unresolved DDL
is reconciled from its exact catalog without requiring a new preflight or granting
replay. Basic storage and the independent Memory IVF recipe do not require this
HNSW check. Core does not grant itself resource-inspection privileges.
Use Oracle's [Vector Pool sizing guidance](https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/size-vector-pool.html).
The exercised disposable Oracle 23.26.3 profile starts with a fixed 128 MiB pool;
that is an R&D fixture coordinate, not a deployment sizing recommendation.
Core does not change `VECTOR_MEMORY_SIZE`, restart the database, or substitute
IVF or an exact scan for an admitted HNSW descriptor. Failed or unconfirmed
preparation retains its recorded outcome for the existing recovery workflow.
Memory's separately admitted native storage keeps its existing IVF recipe.
These prerequisites do not enable Relevance or Memory in the managed model-only
profile described above.

Configure a TCPS listener and a hostname-matching certificate before setup. The
port below must be that listener, not an ordinary unencrypted TCP listener.
Supply the absolute CA-file path and its SHA-256 digest. Native database setup
accepts the two passwords and stores them in the OS vault; CLI setup instead
uses existing credential references as described above.

```json
{
  "host": "database.example.internal",
  "port": 2484,
  "service_name": "FREEPDB1",
  "namespace": "BRANE_CORE_OWNER",
  "operator_user": "BRANE_CORE_OWNER",
  "runtime_user": "BRANE_CORE_RUNTIME",
  "operator_secret_ref": "os:core_oracle_operator.password",
  "runtime_secret_ref": "os:core_oracle_runtime.password",
  "tls_root_certificate": "/absolute/path/company-ca.pem",
  "tls_root_sha256": "REPLACE_WITH_THE_64_CHARACTER_SHA256_OF_THE_CA_FILE"
}
```

For a fresh personal home, run `branespace init --storage-engine oracle` with
`--home` and `--destination`. It creates a local principal without ID registration.
For the managed service, select the bundled provider explicitly:

```sh
branespace managed-service init \
  --home /absolute/path/managed-core \
  --storage-provider branespace.storage.oracle.bundled \
  --destination /absolute/path/oracle-core-destination.json
```

Oracle DDL commits implicitly. A started migration with an unconfirmed receipt
therefore remains closed for explicit, checksummed native readback and repair;
initialization or maintenance does not blindly repeat it. A bounded read-only
settling check follows completed DDL. Neither credential creation nor native DDL
is retried after an uncertain outcome. The [Oracle evidence](core-storage-coverage.md#oracle-implementation-batch-in-progress--2026-10-11)
records fresh setup, restricted runtime access, maintenance, recovery and TLS tests.

## MySQL destination

Install the `mysql` extra (**PyMySQL 1.2.3**). This profile requires **MySQL 8.4**,
InnoDB and `utf8mb4_0900_bin`. A DBA creates an empty dedicated database and two
distinct accounts. The migration account needs all privileges, with grant option,
on that exact database and no unrelated global authority. The runtime account
initially needs only login (`USAGE`); setup grants its exact table and two routine
privileges. Account host patterns are part of the selected account identity.
When binary logging is enabled, the DBA must allow creation of the adapter's
triggers and definer routines under the restricted operator (the disposable
rehearsal used `log_bin_trust_function_creators=ON`). Core does not change global
server policy or use a root account.

MySQL uses a database as its namespace. Keep ID in a separate logical database
if sharing the server; this adapter cannot adopt a catalog containing ID tables.
Core's engine support does not qualify MySQL as ID's own storage backend.
Configure a hostname-valid TLS listener. The CA file must be an absolute,
non-symlink regular file matching the supplied SHA-256 digest.

```json
{
  "host": "database.example.internal",
  "port": 3306,
  "database": "brane_core",
  "operator_user": "core_operator",
  "runtime_user": "core_runtime",
  "operator_account_host": "%",
  "runtime_account_host": "%",
  "operator_secret_ref": "os:core_mysql_operator.password",
  "runtime_secret_ref": "os:core_mysql_runtime.password",
  "tls_root_certificate": "/absolute/path/company-ca.pem",
  "tls_root_sha256": "REPLACE_WITH_THE_64_CHARACTER_SHA256_OF_THE_CA_FILE"
}
```

Choose account host patterns appropriate to the deployment; `%` is illustrative.
Personal CLI initialization uses `--storage-engine mysql`. Managed initialization
uses `--storage-provider branespace.storage.mysql.bundled`. Both also accept the
normal `--home` and `--destination` arguments. Native database setup accepts
passwords into owned OS-vault custody instead of requiring existing references.

MySQL DDL commits independently of application transactions. An uncertain
migration retains a started receipt and requires explicit exact repair. Typed
Core-only backup/restore retains the same deployment, a new history generation
and the existing review of unresolved/newer work; it does not roll back ID.

## SQL Server destination

Install the `sqlserver` extra (**pyodbc 5.3.0**) and register **Microsoft ODBC
Driver 18.1 or later** with the platform's driver manager. This profile requires
**SQL Server 2025 (major 17)** and `ALLOW_SNAPSHOT_ISOLATION ON` for the selected
database. The tested stack used ODBC **18.7.1.1** and server **17.0.5005.3**.
Missing native driver registration keeps the SQL Server setup choices unavailable.

A DBA provisions an empty database dedicated to this Core instance, using its
`dbo` schema. A separate maintenance login must be the recorded database owner
(`ALTER AUTHORIZATION ON DATABASE`); membership in the `db_owner` role alone is
insufficient. It must have no server administrator or database-creation privileges.
`TRUSTWORTHY` and cross-database ownership chaining stay off. The separate runtime
login/database user has default schema `dbo` and initially needs only `CONNECT`,
without ownership, inherited application roles, DDL, backup authority or access to
other application databases. Setup grants its exact Core object privileges. Use
named logins for both accounts; do not configure `sa`, `dbo` or a server administrator
as a Core login. SQL Server maps the actual database-owner login to `dbo` internally.

The driver uses strict encryption and normal certificate-chain, expiration and
hostname checks against the host's CA trust store. Configure that trust before
onboarding. An explicit certificate DNS name can be supplied for an IP-address
connection; this changes the expected name and does not disable validation.

```json
{
  "host": "database.example.internal",
  "port": 1433,
  "database": "branespace",
  "namespace": "dbo",
  "operator_user": "core_operator",
  "runtime_user": "core_runtime",
  "operator_secret_ref": "os:core_sqlserver_operator.password",
  "runtime_secret_ref": "os:core_sqlserver_runtime.password",
  "tls_server_name": "database.example.internal"
}
```

Personal initialization uses `--storage-engine sqlserver`; managed initialization
uses `--storage-provider branespace.storage.sqlserver.bundled`. The HTTP setup
form also supports both profiles and owned-vault password entry. Ordinary restart
needs only the runtime credential. Operator migration/restore access is separate.
ID and other applications need separate databases, optionally on the same server.
An ID deployment remains subject to its own adapter support and qualification.
Whole-database native backup/restore integration is still R&D work; the ownership
and HTTP setup checks do not qualify that recovery path.

Both Python database packages retain their released permissive license texts in
their distributions. Exact pinned package metadata and texts were inspected in
the [adapter R&D evidence](core-storage-coverage.md#mysql-and-sql-server-implementation-batch--2026-10-12).
Microsoft's native ODBC driver is an external prerequisite under its own license,
not a vendored part of the Core wheel. Native driver managers and database server
images also retain their own licensing; this is not redistribution clearance.

## Run and maintain

Service transport/issuer policy is a separate private file consumed by
`managed-service serve --configuration /absolute/path/service.json`. Its closed
schema is implemented by
`branespace/app/runtime/managed_service/configuration.py`. It contains no storage
passwords. Captains use the same selected namespace with independent bounded
operator admission; teammates join the authenticated HTTPS service without SQL
credentials. Runtime service connections cannot update the schema/header/lifecycle
control tables.

Starting this managed service requires both configured credential references:
the operator connection advances namespace generation under exclusive admission,
and ordinary data transactions use the restricted runtime connection. Reopening
storage for ordinary data access needs only the runtime reference. Service
startup does not run migrations or depend on a human identity session.

When sizing database connections, allow up to nine physical connections per
Oracle runtime pool and seven per PostgreSQL, MySQL, SQL Server or SQLite
runtime pool. Each pool admits at most two concurrent top-level operations that
can write. Oracle admits up to four top-level operations in total. The other
adapters normally admit two, with a third slot available for a read during
writer contention. The physical connection budgets include one nested read per
top-level operation and one independent confirmation read.

Before replacing Core artifact bytes, explicitly drain the namespace, stop the
service/supervisor and any other commands retaining this home, install the target
artifact, and maintain:

```sh
branespace managed-service drain \
  --home /absolute/path/managed-core \
  --configuration /absolute/path/service.json
branespace managed-service maintain --home /absolute/path/managed-core
```

The drain command can inspect the exact previous admission after an artifact
change; it does not admit that previous selection for serving. Maintenance must
hold both local process exclusion and the database namespace's exclusive barrier.
Each PostgreSQL migration and its checksum receipt commit together. Canonical
provider admission follows the complete schema, and local binding publication
follows that receipt. The initial store/history identity does not change.

The application coordinates that intent through `ManagedStorageMaintenance`,
captured from the selected adapter. The adapter owns native revision inspection,
migration checksums, the intersecting database barrier and runtime privilege
settlement. No connection or native migration session crosses that port. The host
retains local maintenance custody and, after restore enrollment, external history
exclusion across the adapter operation. Failure while settling runtime grants
keeps the namespace in recovery even if the upgrade receipt already committed.
Explicit recovery verifies that receipt before reopening. This maintenance port
and the managed startup factory also apply to explicitly admitted managed
packages. Destination coordinates and native restoration mechanics are
adapter-owned; the host retains archive provenance, review and external history
publication through the same captured factory boundary.

An interrupted maintenance operation remains closed. Retain the exact target
artifact and rerun `managed-service maintain`; it reconciles committed native
receipts, recovery phase and publication. Reinstalling earlier bytes does not
undo committed DDL or authorize an older provider. A changed applied checksum,
different destination, another pending target or missing canonical receipt is a
recovery failure, not permission to guess or fall back to SQLite.

These operations use cooperative trusted-process custody on the currently tested
POSIX development platforms. They do not isolate against database administrators,
provide automatic failover, detect every restored clone, or constitute production
qualification. The focused TLS/CLI tests in
`tests/integration/substrate/runtime/test_managed_storage_bootstrap.py` cover the
implemented initialization, role, destination and interrupted-maintenance behavior.

The [three-client maintenance rehearsal](core-storage-coverage.md#managed-maintenance-with-three-authenticated-clients--2026-10-12)
also exercises this sequence through actual ID, native HTTPS and the captain CLI
on fresh PostgreSQL. Existing and freshly signed-in clients using the supported
v1 contracts work after exact recovery; unsupported contracts receive
`upgrade_required`. A storage artifact revision does not by itself require every
teammate to reinstall. The service's declared wire contracts determine client
compatibility. This evidence does not authorize restarting an older service binary
against an upgraded namespace or replaying an interrupted external operation.
