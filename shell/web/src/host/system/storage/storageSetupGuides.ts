import type { StorageSetupChoice } from "../../../contracts/onboarding/storageSetup";

export interface StorageSetupGuide {
  readonly introduction: string;
  readonly formValues?: string;
  readonly sections: readonly {
    readonly title: string;
    readonly description: string;
    readonly sql?: string;
  }[];
  readonly references?: readonly { readonly label: string; readonly url: string }[];
}

// DBA-facing examples only. Never interpolate connection fields or passwords,
// and never submit these statements through the storage setup operations.
const GUIDES: Readonly<Record<string, StorageSetupGuide>> = {
  oracle: {
    introduction: "For a fresh setup, create a dedicated schema owner and separate runtime account in an existing Oracle PDB on database major version 23 (23ai or 26ai). Branespace creates its tables and grants limited runtime access during initialization.",
    formValues: "Example form values: Service name: FREEPDB1; Core schema owner and Migration account: BRANE_CORE; Runtime account: BRANE_RUNTIME. Substitute your actual PDB name in the SQL and its service name in the form.",
    sections: [
      {
        title: "1. Create Oracle accounts",
        description: "Run as SYSDBA in the target PDB. Adjust the owner’s example 2 GiB quota for your data and indexes. The runtime account does not need its own table quota.",
        sql: `-- Fresh accounts only. Replace password placeholders before running.
ALTER SESSION SET CONTAINER = FREEPDB1;

CREATE USER BRANE_CORE IDENTIFIED BY "<CORE_PASSWORD>"
  DEFAULT TABLESPACE USERS QUOTA 2G ON USERS;
GRANT CREATE SESSION, CREATE TABLE, CREATE VIEW, CREATE SEQUENCE,
  CREATE PROCEDURE, CREATE TRIGGER TO BRANE_CORE;

CREATE USER BRANE_RUNTIME IDENTIFIED BY "<RUNTIME_PASSWORD>"
  DEFAULT TABLESPACE USERS;
GRANT CREATE SESSION TO BRANE_RUNTIME;

GRANT EXECUTE ON SYS.DBMS_LOCK TO BRANE_CORE;
GRANT EXECUTE ON SYS.DBMS_LOCK TO BRANE_RUNTIME;
GRANT EXECUTE ON SYS.DBMS_CRYPTO TO BRANE_CORE;
GRANT SELECT ON SYS.V_$SYSTEM_PARAMETER TO BRANE_CORE;`,
      },
      {
        title: "2. Configure Oracle vector memory",
        description: "Related-item indexing needs a Vector Pool. If it is disabled at startup, enabling it live can fail with ORA-51950. As SYSDBA, save a nonzero root setting first. The fixed 128 MiB below is a small test configuration; the DBA must size the pool and PDB quota for the workload. Keep an existing suitable memory configuration.",
        sql: `-- Only when enabling a previously disabled Vector Pool.
ALTER SESSION SET CONTAINER = CDB$ROOT;
ALTER SYSTEM SET vector_memory_size = 128M SCOPE=SPFILE SID='*';

-- STOP: restart the Oracle database before the next section.
-- Use your deployment's normal restart procedure.`,
      },
      {
        title: "3. After the Oracle restart",
        description: "Wait for the database and target PDB to be open, then reconnect as SYSDBA. Verify the root pool before setting the PDB limit. Both queries should report 134217728 bytes for this example. Return here and run Test connection; Branespace migrations do not need to run first.",
        sql: `-- Run only after the database restart from section 2.
ALTER SESSION SET CONTAINER = CDB$ROOT;
SELECT name, value FROM v$system_parameter
  WHERE name = 'vector_memory_size';

ALTER SESSION SET CONTAINER = FREEPDB1;
ALTER SYSTEM SET vector_memory_size = 128M SCOPE=BOTH;
SELECT name, value FROM v$system_parameter
  WHERE name = 'vector_memory_size';`,
      },
    ],
    references: [
      { label: "Oracle vector memory setup and restart", url: "https://docs.oracle.com/en/database/oracle/agent-memory/26.6/guide/troubleshooting.html" },
      { label: "Oracle Vector Pool sizing", url: "https://docs.oracle.com/en/database/oracle/oracle-database/26/vecse/size-vector-pool.html" },
    ],
  },
  postgresql: {
    introduction: "Use PostgreSQL 17, a dedicated database, and two separate login roles. Leave the Core namespace absent: Branespace creates that schema and its tables during initialization.",
    formValues: "For this example, use Database name: branespace; Core namespace: brane_core; Migration account: brane_core; Runtime account: brane_runtime.",
    sections: [
      {
        title: "Plan for backups and recovery",
        description: "Use --native-tool-directory with the folder containing pg_dump and pg_restore. Both tools must report exactly PostgreSQL 17.11 without a packaging suffix. Ask your administrator for matching tools before storing data.",
      },
      {
        title: "Create PostgreSQL roles and database",
        description: "Run as a database administrator connected to an administration database such as postgres, outside a transaction. Replace both password placeholders. The migration role owns this dedicated database; the runtime role gets only login and connection access until Branespace grants its object permissions.",
        sql: `-- Fresh roles and database only. Replace password placeholders.
CREATE ROLE brane_core LOGIN PASSWORD '<CORE_PASSWORD>'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE brane_runtime LOGIN PASSWORD '<RUNTIME_PASSWORD>'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;

CREATE DATABASE branespace OWNER brane_core TEMPLATE template0;
REVOKE ALL ON DATABASE branespace FROM PUBLIC;
GRANT CONNECT ON DATABASE branespace TO brane_runtime;

-- Do not create the brane_core schema; Branespace creates it.`,
      },
      {
        title: "Native vector indexing",
        description: "The current native vector profile requires PostgreSQL 17 and pgvector 0.8.7, installed separately by the DBA. The extension, its schema, and the Core schema must have the same owner, with no other CREATE grantees on the extension schema. Basic storage setup does not install or upgrade extensions.",
      },
    ],
    references: [{ label: "PostgreSQL database provisioning", url: "https://www.postgresql.org/docs/17/sql-createdatabase.html" }],
  },
  mysql: {
    introduction: "Use MySQL 8.4 with InnoDB and an empty, dedicated database using utf8mb4_0900_bin collation. The migration account needs database-scoped privileges with grant option. The runtime account starts with login access only.",
    formValues: "For this example, use Core database: branespace; Migration account: brane_core; Runtime account: brane_runtime. Set both account host patterns to the client host you substitute below, as seen by MySQL.",
    sections: [
      {
        title: "Create MySQL accounts and database",
        description: "Run as a DBA. Replace both password placeholders and every <CORE_CLIENT_HOST> with the restricted host from which Core connects. This is the account’s client host, not the database server address. Keep the migration grant confined to this database.",
        sql: `-- Fresh accounts and database only. Replace all <...> placeholders.
CREATE DATABASE branespace
  CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;

CREATE USER 'brane_core'@'<CORE_CLIENT_HOST>'
  IDENTIFIED BY '<CORE_PASSWORD>';
CREATE USER 'brane_runtime'@'<CORE_CLIENT_HOST>'
  IDENTIFIED BY '<RUNTIME_PASSWORD>';

GRANT ALL PRIVILEGES ON branespace.*
  TO 'brane_core'@'<CORE_CLIENT_HOST>' WITH GRANT OPTION;
-- Branespace grants the runtime account its exact object permissions.`,
      },
      {
        title: "Check MySQL routine creation policy",
        description: "If binary logging is enabled, the DBA must allow the restricted migration account to create triggers and definer routines. This may require log_bin_trust_function_creators=ON, which is a server-wide policy decision. Branespace does not change it or need a root account. Check the current settings before initialization.",
        sql: `SELECT @@GLOBAL.log_bin AS binary_logging,
       @@GLOBAL.log_bin_trust_function_creators AS trust_function_creators;`,
      },
    ],
    references: [{ label: "MySQL stored routines and binary logging", url: "https://dev.mysql.com/doc/refman/8.4/en/stored-programs-logging.html" }],
  },
  sqlserver: {
    introduction: "Use SQL Server 2025 and a database dedicated to this Core instance, with schema dbo. The migration login must be the database’s recorded owner; db_owner role membership alone is insufficient. Keep ID and other applications in separate databases.",
    formValues: "For this example, use Core database: branespace; Core schema: dbo; Migration account: brane_core; Runtime account: brane_runtime.",
    sections: [
      {
        title: "Create SQL Server logins and database",
        description: "Run as a DBA in SSMS or sqlcmd, replacing both password placeholders. Neither Core login should be a server administrator or have server-wide database-creation authority. Snapshot isolation must be enabled; TRUSTWORTHY and database chaining stay off.",
        sql: `-- Fresh logins and database only. Replace password placeholders.
USE [master];
GO
CREATE LOGIN [brane_core] WITH PASSWORD = '<CORE_PASSWORD>', CHECK_POLICY = ON;
CREATE LOGIN [brane_runtime] WITH PASSWORD = '<RUNTIME_PASSWORD>', CHECK_POLICY = ON;
GO
CREATE DATABASE [branespace];
GO
ALTER DATABASE [branespace] SET ALLOW_SNAPSHOT_ISOLATION ON;
ALTER DATABASE [branespace] SET TRUSTWORTHY OFF;
ALTER DATABASE [branespace] SET DB_CHAINING OFF;
ALTER AUTHORIZATION ON DATABASE::[branespace] TO [brane_core];
GO
USE [branespace];
GO
CREATE USER [brane_runtime] FOR LOGIN [brane_runtime] WITH DEFAULT_SCHEMA = [dbo];
GRANT CONNECT TO [brane_runtime];
-- The database-owner login maps to dbo; do not create another owner user.`,
      },
      {
        title: "Check the server version and snapshot isolation",
        description: "In SSMS or sqlcmd, connect to the target Core database. The query below should return major version 17 and snapshot state ON. A compatibility level setting does not change the server version.",
        sql: `SELECT CONVERT(int, SERVERPROPERTY('ProductMajorVersion')) AS server_major,
       snapshot_isolation_state_desc AS snapshot_isolation
FROM sys.databases WHERE database_id = DB_ID();`,
      },
      {
        title: "SQL Server connection prerequisites",
        description: "Install and register Microsoft ODBC Driver 18.1 or later on the computer running Core. For TLS, configure the server certificate and trust its CA on that computer. An optional certificate DNS name must match the certificate. Backup media folders can be provisioned separately when configuring native backups.",
      },
    ],
    references: [
      { label: "SQL Server database ownership", url: "https://learn.microsoft.com/en-us/sql/t-sql/statements/alter-authorization-transact-sql?view=sql-server-ver17" },
      { label: "SQL Server snapshot isolation settings", url: "https://learn.microsoft.com/en-us/sql/t-sql/statements/alter-database-transact-sql-set-options?view=sql-server-ver17" },
    ],
  },
  sqlite: {
    introduction: "SQLite needs no database server, accounts, passwords, or DBA script. Branespace creates its local database in this Core home when you choose Create database storage.",
    sections: [{ title: "Local storage", description: "The account running Core needs write access to its home folder. Use a fresh home for a new instance; existing storage is handled through its maintenance or recovery workflow." }],
  },
};

const ADAPTER_GUIDE: StorageSetupGuide = {
  introduction: "Use the setup instructions supplied with this storage adapter. Its account, destination, and server requirements may differ from the bundled databases.",
  sections: [{ title: "Prepare the selected adapter", description: "Ask its administrator to provision the destination and accounts required by this adapter, then enter those details here. Test connection before continuing to review and create storage." }],
};

export function storageSetupGuide(choice: StorageSetupChoice): StorageSetupGuide {
  return choice.provider_id === `branespace.storage.${choice.engine}.bundled` && Object.hasOwn(GUIDES, choice.engine)
    ? GUIDES[choice.engine] : ADAPTER_GUIDE;
}
