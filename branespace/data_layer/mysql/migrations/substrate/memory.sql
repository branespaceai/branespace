-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE memory_revectorization_job_authorizations (
    creation_order BIGINT AUTO_INCREMENT UNIQUE,
    job_id VARCHAR(36) PRIMARY KEY,
    provider_id LONGTEXT NOT NULL,
    provider_plugin_id LONGTEXT NOT NULL,
    memory_scope_id LONGTEXT NOT NULL,
    created_at LONGTEXT NOT NULL,
    updated_at LONGTEXT NOT NULL,
    authorization_digest VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(authorization_digest,'^sha256:[0-9a-f]{64}$','c')),
    provider_activated_manifest_digest VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(provider_activated_manifest_digest,'^sha256:[0-9a-f]{64}$','c')),
    provider_runtime_artifact_revision VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(provider_runtime_artifact_revision,'^sha256:[0-9a-f]{64}$','c')),
    memory_scope_digest VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(memory_scope_digest,'^sha256:[0-9a-f]{64}$','c')),
    authority_scope_digest VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(authority_scope_digest,'^sha256:[0-9a-f]{64}$','c')),
    binding_digest VARCHAR(71) NOT NULL CHECK (REGEXP_LIKE(binding_digest,'^sha256:[0-9a-f]{64}$','c')),
    last_acquired_at LONGTEXT,
    cancel_requested_at LONGTEXT,
    cutover_reserved_at LONGTEXT,
    invalidated_at LONGTEXT,
    authority_scope_schema_id VARCHAR(64) NOT NULL CHECK (authority_scope_schema_id='memory.revectorize.authority_scope.v1'),
    binding_schema_id VARCHAR(64) NOT NULL CHECK (binding_schema_id='memory.revectorize.binding.v1'),
    authorization_json LONGTEXT NOT NULL CHECK (JSON_VALID(authorization_json)=1),
    state VARCHAR(16) NOT NULL CHECK (state IN ('active','cancel_requested','cutover_reserved','invalidated')),
    acquisition_generation BIGINT DEFAULT 0 NOT NULL CHECK (acquisition_generation BETWEEN 0 AND 9223372036854775807),
    FOREIGN KEY (job_id) REFERENCES jobs(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE INDEX memory_authorizations_state ON memory_revectorization_job_authorizations (state,
    job_id)
/
CREATE TRIGGER memory_authorization_guard_ins BEFORE INSERT ON memory_revectorization_job_authorizations FOR EACH ROW
BEGIN
DECLARE valid BIGINT;
    IF FALSE THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorizations cannot be deleted'; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        ((NEW.acquisition_generation=0 AND NEW.last_acquired_at IS NULL) OR (NEW.acquisition_generation>0 AND NEW.last_acquired_at IS NOT NULL)) AND
        ((NEW.state='active' AND NEW.cancel_requested_at IS NULL AND NEW.cutover_reserved_at IS NULL AND NEW.invalidated_at IS NULL)
        OR (NEW.state='cancel_requested' AND NEW.cancel_requested_at IS NOT NULL AND NEW.cutover_reserved_at IS NULL AND NEW.invalidated_at IS NULL)
        OR (NEW.state='cutover_reserved' AND NEW.cancel_requested_at IS NULL AND NEW.cutover_reserved_at IS NOT NULL AND NEW.invalidated_at IS NULL)
        OR (NEW.state='invalidated' AND NEW.invalidated_at IS NOT NULL AND NOT (NEW.cancel_requested_at IS NOT NULL AND NEW.cutover_reserved_at IS NOT NULL)));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization state'; END IF;
    IF NEW.provider_id IS NULL OR CHAR_LENGTH(NEW.provider_id)=0 OR STRCMP(NEW.provider_id,TRIM(NEW.provider_id))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; IF NEW.provider_plugin_id IS NULL OR CHAR_LENGTH(NEW.provider_plugin_id)=0 OR STRCMP(NEW.provider_plugin_id,TRIM(NEW.provider_plugin_id))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; IF NEW.memory_scope_id IS NULL OR CHAR_LENGTH(NEW.memory_scope_id)=0 OR STRCMP(NEW.memory_scope_id,TRIM(NEW.memory_scope_id))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF;
    IF NEW.created_at IS NULL OR CHAR_LENGTH(NEW.created_at)=0 OR STRCMP(NEW.created_at,TRIM(NEW.created_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; IF NEW.updated_at IS NULL OR CHAR_LENGTH(NEW.updated_at)=0 OR STRCMP(NEW.updated_at,TRIM(NEW.updated_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF;
    IF NEW.last_acquired_at IS NOT NULL THEN IF NEW.last_acquired_at IS NULL OR CHAR_LENGTH(NEW.last_acquired_at)=0 OR STRCMP(NEW.last_acquired_at,TRIM(NEW.last_acquired_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    IF NEW.cancel_requested_at IS NOT NULL THEN IF NEW.cancel_requested_at IS NULL OR CHAR_LENGTH(NEW.cancel_requested_at)=0 OR STRCMP(NEW.cancel_requested_at,TRIM(NEW.cancel_requested_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    IF NEW.cutover_reserved_at IS NOT NULL THEN IF NEW.cutover_reserved_at IS NULL OR CHAR_LENGTH(NEW.cutover_reserved_at)=0 OR STRCMP(NEW.cutover_reserved_at,TRIM(NEW.cutover_reserved_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    IF NEW.invalidated_at IS NOT NULL THEN IF NEW.invalidated_at IS NULL OR CHAR_LENGTH(NEW.invalidated_at)=0 OR STRCMP(NEW.invalidated_at,TRIM(NEW.invalidated_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        ((CASE (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object')
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END)<=64 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END END)='memory.revectorize.job_authorization.v1'
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin) END)<=64 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin) END END)='memory.revectorize.v1'
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin) END END)=NEW.job_id
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.provider_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.provider_id')) COLLATE utf8mb4_0900_bin) END),NEW.provider_id)=0
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.provider_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.provider_plugin_id')) COLLATE utf8mb4_0900_bin) END),NEW.provider_plugin_id)=0
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin) END END)=NEW.provider_activated_manifest_digest
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin) END END)=NEW.provider_runtime_artifact_revision
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.memory_scope_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.memory_scope_id')) COLLATE utf8mb4_0900_bin) END),NEW.memory_scope_id)=0
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin) END END)=NEW.memory_scope_digest
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin) END END)=NEW.authority_scope_schema_id
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin) END END)=NEW.authority_scope_digest
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin) END END)=NEW.binding_schema_id
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin) END END)=NEW.binding_digest;
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization identity is inconsistent'; END IF;
    IF TRUE THEN
        IF NEW.state<>'active' OR NEW.acquisition_generation<>0
           OR NEW.last_acquired_at IS NOT NULL OR NEW.cancel_requested_at IS NOT NULL
           OR NEW.cutover_reserved_at IS NOT NULL OR NEW.invalidated_at IS NOT NULL
           OR STRCMP(NEW.created_at,NEW.updated_at)<>0 THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization must begin active';
        END IF;
        SELECT COUNT(*) INTO valid FROM jobs WHERE id=NEW.job_id
          AND STRCMP(job_type,'memory.revectorize.v1')=0 AND state IN ('queued','running')
          AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END)<=64 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END END)='memory.revectorize.job_metadata.v1'
          AND (CAST(JSON_EXTRACT(payload_json, '$.job_type') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.job_type') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.provider') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.provider') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.memory_scope') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.target_embedding') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.target_embedding') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.desired_settings_revision') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.desired_settings_revision') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.binding') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.binding') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.authority_scope') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope') AS JSON));
        IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization Job mismatch'; END IF;
    ELSE
        IF ((NEW.creation_order IS NOT NULL AND NEW.creation_order IS NOT NULL AND NEW.creation_order<>NEW.creation_order) OR (NEW.creation_order IS NULL AND NEW.creation_order IS NOT NULL) OR (NEW.creation_order IS NOT NULL AND NEW.creation_order IS NULL))
            OR ((NEW.job_id IS NOT NULL AND NEW.job_id IS NOT NULL AND NEW.job_id<>NEW.job_id) OR (NEW.job_id IS NULL AND NEW.job_id IS NOT NULL) OR (NEW.job_id IS NOT NULL AND NEW.job_id IS NULL))
            OR ((NEW.provider_id IS NOT NULL AND NEW.provider_id IS NOT NULL AND STRCMP(NEW.provider_id,NEW.provider_id)<>0) OR (NEW.provider_id IS NULL AND NEW.provider_id IS NOT NULL) OR (NEW.provider_id IS NOT NULL AND NEW.provider_id IS NULL))
            OR ((NEW.provider_plugin_id IS NOT NULL AND NEW.provider_plugin_id IS NOT NULL AND STRCMP(NEW.provider_plugin_id,NEW.provider_plugin_id)<>0) OR (NEW.provider_plugin_id IS NULL AND NEW.provider_plugin_id IS NOT NULL) OR (NEW.provider_plugin_id IS NOT NULL AND NEW.provider_plugin_id IS NULL))
            OR ((NEW.memory_scope_id IS NOT NULL AND NEW.memory_scope_id IS NOT NULL AND STRCMP(NEW.memory_scope_id,NEW.memory_scope_id)<>0) OR (NEW.memory_scope_id IS NULL AND NEW.memory_scope_id IS NOT NULL) OR (NEW.memory_scope_id IS NOT NULL AND NEW.memory_scope_id IS NULL))
            OR ((NEW.created_at IS NOT NULL AND NEW.created_at IS NOT NULL AND STRCMP(NEW.created_at,NEW.created_at)<>0) OR (NEW.created_at IS NULL AND NEW.created_at IS NOT NULL) OR (NEW.created_at IS NOT NULL AND NEW.created_at IS NULL))
            OR ((NEW.authorization_digest IS NOT NULL AND NEW.authorization_digest IS NOT NULL AND NEW.authorization_digest<>NEW.authorization_digest) OR (NEW.authorization_digest IS NULL AND NEW.authorization_digest IS NOT NULL) OR (NEW.authorization_digest IS NOT NULL AND NEW.authorization_digest IS NULL))
            OR ((NEW.provider_activated_manifest_digest IS NOT NULL AND NEW.provider_activated_manifest_digest IS NOT NULL AND NEW.provider_activated_manifest_digest<>NEW.provider_activated_manifest_digest) OR (NEW.provider_activated_manifest_digest IS NULL AND NEW.provider_activated_manifest_digest IS NOT NULL) OR (NEW.provider_activated_manifest_digest IS NOT NULL AND NEW.provider_activated_manifest_digest IS NULL))
            OR ((NEW.provider_runtime_artifact_revision IS NOT NULL AND NEW.provider_runtime_artifact_revision IS NOT NULL AND NEW.provider_runtime_artifact_revision<>NEW.provider_runtime_artifact_revision) OR (NEW.provider_runtime_artifact_revision IS NULL AND NEW.provider_runtime_artifact_revision IS NOT NULL) OR (NEW.provider_runtime_artifact_revision IS NOT NULL AND NEW.provider_runtime_artifact_revision IS NULL))
            OR ((NEW.memory_scope_digest IS NOT NULL AND NEW.memory_scope_digest IS NOT NULL AND NEW.memory_scope_digest<>NEW.memory_scope_digest) OR (NEW.memory_scope_digest IS NULL AND NEW.memory_scope_digest IS NOT NULL) OR (NEW.memory_scope_digest IS NOT NULL AND NEW.memory_scope_digest IS NULL))
            OR ((NEW.authority_scope_digest IS NOT NULL AND NEW.authority_scope_digest IS NOT NULL AND NEW.authority_scope_digest<>NEW.authority_scope_digest) OR (NEW.authority_scope_digest IS NULL AND NEW.authority_scope_digest IS NOT NULL) OR (NEW.authority_scope_digest IS NOT NULL AND NEW.authority_scope_digest IS NULL))
            OR ((NEW.binding_digest IS NOT NULL AND NEW.binding_digest IS NOT NULL AND NEW.binding_digest<>NEW.binding_digest) OR (NEW.binding_digest IS NULL AND NEW.binding_digest IS NOT NULL) OR (NEW.binding_digest IS NOT NULL AND NEW.binding_digest IS NULL))
            OR ((NEW.authority_scope_schema_id IS NOT NULL AND NEW.authority_scope_schema_id IS NOT NULL AND NEW.authority_scope_schema_id<>NEW.authority_scope_schema_id) OR (NEW.authority_scope_schema_id IS NULL AND NEW.authority_scope_schema_id IS NOT NULL) OR (NEW.authority_scope_schema_id IS NOT NULL AND NEW.authority_scope_schema_id IS NULL))
            OR ((NEW.binding_schema_id IS NOT NULL AND NEW.binding_schema_id IS NOT NULL AND NEW.binding_schema_id<>NEW.binding_schema_id) OR (NEW.binding_schema_id IS NULL AND NEW.binding_schema_id IS NOT NULL) OR (NEW.binding_schema_id IS NOT NULL AND NEW.binding_schema_id IS NULL))
            OR ((NEW.authorization_json IS NOT NULL AND NEW.authorization_json IS NOT NULL AND STRCMP(NEW.authorization_json,NEW.authorization_json)<>0) OR (NEW.authorization_json IS NULL AND NEW.authorization_json IS NOT NULL) OR (NEW.authorization_json IS NOT NULL AND NEW.authorization_json IS NULL)) THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization identity is immutable';
        END IF;
        IF NOT (NEW.state <=> NEW.state) THEN
            SET valid = 0;
            IF NEW.state='active' AND NEW.state='cutover_reserved' THEN
                SELECT COUNT(*) INTO valid FROM settings WHERE STRCMP(scope_type,'plugin')=0
                AND STRCMP(scope_id,NEW.provider_plugin_id)=0
                AND STRCMP(setting_key,'kernel.plugin_settings.document.v1')=0
                AND ((CASE (JSON_TYPE(JSON_EXTRACT(value_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(value_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object' AND (CASE (JSON_TYPE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin)) END)='string')
                AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.desired_settings_revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.desired_settings_revision')) COLLATE utf8mb4_0900_bin) END))=0;
            END IF;
            IF NOT (NEW.state='active' AND NEW.state IN ('cancel_requested','invalidated'))
              AND NOT (NEW.state IN ('cancel_requested','cutover_reserved') AND NEW.state='invalidated')
              AND NOT (NEW.state='active' AND NEW.state='cutover_reserved' AND valid>0) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization transition';
            END IF;
            IF ((NEW.acquisition_generation IS NOT NULL AND NEW.acquisition_generation IS NOT NULL AND NEW.acquisition_generation<>NEW.acquisition_generation) OR (NEW.acquisition_generation IS NULL AND NEW.acquisition_generation IS NOT NULL) OR (NEW.acquisition_generation IS NOT NULL AND NEW.acquisition_generation IS NULL)) OR ((NEW.last_acquired_at IS NOT NULL AND NEW.last_acquired_at IS NOT NULL AND STRCMP(NEW.last_acquired_at,NEW.last_acquired_at)<>0) OR (NEW.last_acquired_at IS NULL AND NEW.last_acquired_at IS NOT NULL) OR (NEW.last_acquired_at IS NOT NULL AND NEW.last_acquired_at IS NULL)) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory transition cannot acquire authority';
            END IF;
        END IF;
        IF NOT (NEW.cancel_requested_at <=> NEW.cancel_requested_at) OR NOT (NEW.cutover_reserved_at <=> NEW.cutover_reserved_at) OR NOT (NEW.invalidated_at <=> NEW.invalidated_at) THEN
            IF NOT (NEW.state='active' AND NEW.state='cancel_requested' AND NEW.cancel_requested_at IS NULL
                    AND NEW.cancel_requested_at IS NOT NULL AND NEW.cutover_reserved_at IS NULL AND NEW.invalidated_at IS NULL)
              AND NOT (NEW.state='active' AND NEW.state='cutover_reserved' AND NEW.cutover_reserved_at IS NULL
                    AND NEW.cutover_reserved_at IS NOT NULL AND NEW.cancel_requested_at IS NULL AND NEW.invalidated_at IS NULL)
              AND NOT (NEW.state IN ('active','cancel_requested','cutover_reserved') AND NEW.state='invalidated'
                    AND NEW.invalidated_at IS NULL AND NEW.invalidated_at IS NOT NULL
                    AND NOT ((NEW.cancel_requested_at IS NOT NULL AND NEW.cancel_requested_at IS NOT NULL AND STRCMP(NEW.cancel_requested_at,NEW.cancel_requested_at)<>0) OR (NEW.cancel_requested_at IS NULL AND NEW.cancel_requested_at IS NOT NULL) OR (NEW.cancel_requested_at IS NOT NULL AND NEW.cancel_requested_at IS NULL)) AND NOT ((NEW.cutover_reserved_at IS NOT NULL AND NEW.cutover_reserved_at IS NOT NULL AND STRCMP(NEW.cutover_reserved_at,NEW.cutover_reserved_at)<>0) OR (NEW.cutover_reserved_at IS NULL AND NEW.cutover_reserved_at IS NOT NULL) OR (NEW.cutover_reserved_at IS NOT NULL AND NEW.cutover_reserved_at IS NULL))) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization timestamps';
            END IF;
        END IF;
        IF NOT (NEW.acquisition_generation <=> NEW.acquisition_generation) OR NOT (NEW.last_acquired_at <=> NEW.last_acquired_at) THEN
            SELECT COUNT(*) INTO valid FROM jobs WHERE id=NEW.job_id
                AND STRCMP(job_type,'memory.revectorize.v1')=0 AND state IN ('queued','running');
            IF NOT (NEW.state<>'invalidated' AND NEW.state=NEW.state
                AND NEW.acquisition_generation=NEW.acquisition_generation+1 AND NEW.last_acquired_at IS NOT NULL
                AND NOT ((NEW.cancel_requested_at IS NOT NULL AND NEW.cancel_requested_at IS NOT NULL AND STRCMP(NEW.cancel_requested_at,NEW.cancel_requested_at)<>0) OR (NEW.cancel_requested_at IS NULL AND NEW.cancel_requested_at IS NOT NULL) OR (NEW.cancel_requested_at IS NOT NULL AND NEW.cancel_requested_at IS NULL)) AND NOT ((NEW.cutover_reserved_at IS NOT NULL AND NEW.cutover_reserved_at IS NOT NULL AND STRCMP(NEW.cutover_reserved_at,NEW.cutover_reserved_at)<>0) OR (NEW.cutover_reserved_at IS NULL AND NEW.cutover_reserved_at IS NOT NULL) OR (NEW.cutover_reserved_at IS NOT NULL AND NEW.cutover_reserved_at IS NULL)) AND NOT ((NEW.invalidated_at IS NOT NULL AND NEW.invalidated_at IS NOT NULL AND STRCMP(NEW.invalidated_at,NEW.invalidated_at)<>0) OR (NEW.invalidated_at IS NULL AND NEW.invalidated_at IS NOT NULL) OR (NEW.invalidated_at IS NOT NULL AND NEW.invalidated_at IS NULL)) AND valid=1) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization acquisition';
            END IF;
        END IF;
    END IF;
END
/
CREATE TRIGGER memory_authorization_guard_upd BEFORE UPDATE ON memory_revectorization_job_authorizations FOR EACH ROW
BEGIN
DECLARE valid BIGINT;
    IF FALSE THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorizations cannot be deleted'; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        ((NEW.acquisition_generation=0 AND NEW.last_acquired_at IS NULL) OR (NEW.acquisition_generation>0 AND NEW.last_acquired_at IS NOT NULL)) AND
        ((NEW.state='active' AND NEW.cancel_requested_at IS NULL AND NEW.cutover_reserved_at IS NULL AND NEW.invalidated_at IS NULL)
        OR (NEW.state='cancel_requested' AND NEW.cancel_requested_at IS NOT NULL AND NEW.cutover_reserved_at IS NULL AND NEW.invalidated_at IS NULL)
        OR (NEW.state='cutover_reserved' AND NEW.cancel_requested_at IS NULL AND NEW.cutover_reserved_at IS NOT NULL AND NEW.invalidated_at IS NULL)
        OR (NEW.state='invalidated' AND NEW.invalidated_at IS NOT NULL AND NOT (NEW.cancel_requested_at IS NOT NULL AND NEW.cutover_reserved_at IS NOT NULL)));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization state'; END IF;
    IF NEW.provider_id IS NULL OR CHAR_LENGTH(NEW.provider_id)=0 OR STRCMP(NEW.provider_id,TRIM(NEW.provider_id))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; IF NEW.provider_plugin_id IS NULL OR CHAR_LENGTH(NEW.provider_plugin_id)=0 OR STRCMP(NEW.provider_plugin_id,TRIM(NEW.provider_plugin_id))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; IF NEW.memory_scope_id IS NULL OR CHAR_LENGTH(NEW.memory_scope_id)=0 OR STRCMP(NEW.memory_scope_id,TRIM(NEW.memory_scope_id))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF;
    IF NEW.created_at IS NULL OR CHAR_LENGTH(NEW.created_at)=0 OR STRCMP(NEW.created_at,TRIM(NEW.created_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; IF NEW.updated_at IS NULL OR CHAR_LENGTH(NEW.updated_at)=0 OR STRCMP(NEW.updated_at,TRIM(NEW.updated_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF;
    IF NEW.last_acquired_at IS NOT NULL THEN IF NEW.last_acquired_at IS NULL OR CHAR_LENGTH(NEW.last_acquired_at)=0 OR STRCMP(NEW.last_acquired_at,TRIM(NEW.last_acquired_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    IF NEW.cancel_requested_at IS NOT NULL THEN IF NEW.cancel_requested_at IS NULL OR CHAR_LENGTH(NEW.cancel_requested_at)=0 OR STRCMP(NEW.cancel_requested_at,TRIM(NEW.cancel_requested_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    IF NEW.cutover_reserved_at IS NOT NULL THEN IF NEW.cutover_reserved_at IS NULL OR CHAR_LENGTH(NEW.cutover_reserved_at)=0 OR STRCMP(NEW.cutover_reserved_at,TRIM(NEW.cutover_reserved_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    IF NEW.invalidated_at IS NOT NULL THEN IF NEW.invalidated_at IS NULL OR CHAR_LENGTH(NEW.invalidated_at)=0 OR STRCMP(NEW.invalidated_at,TRIM(NEW.invalidated_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        ((CASE (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object')
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END)<=64 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END END)='memory.revectorize.job_authorization.v1'
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin) END)<=64 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin) END END)='memory.revectorize.v1'
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin) END END)=NEW.job_id
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.provider_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.provider_id')) COLLATE utf8mb4_0900_bin) END),NEW.provider_id)=0
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.provider_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.provider_plugin_id')) COLLATE utf8mb4_0900_bin) END),NEW.provider_plugin_id)=0
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin) END END)=NEW.provider_activated_manifest_digest
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin) END END)=NEW.provider_runtime_artifact_revision
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.memory_scope_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.memory_scope_id')) COLLATE utf8mb4_0900_bin) END),NEW.memory_scope_id)=0
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin) END END)=NEW.memory_scope_digest
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin) END END)=NEW.authority_scope_schema_id
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin) END END)=NEW.authority_scope_digest
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin) END END)=NEW.binding_schema_id
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(NEW.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(NEW.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin) END END)=NEW.binding_digest;
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization identity is inconsistent'; END IF;
    IF FALSE THEN
        IF NEW.state<>'active' OR NEW.acquisition_generation<>0
           OR NEW.last_acquired_at IS NOT NULL OR NEW.cancel_requested_at IS NOT NULL
           OR NEW.cutover_reserved_at IS NOT NULL OR NEW.invalidated_at IS NOT NULL
           OR STRCMP(NEW.created_at,NEW.updated_at)<>0 THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization must begin active';
        END IF;
        SELECT COUNT(*) INTO valid FROM jobs WHERE id=NEW.job_id
          AND STRCMP(job_type,'memory.revectorize.v1')=0 AND state IN ('queued','running')
          AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END)<=64 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END END)='memory.revectorize.job_metadata.v1'
          AND (CAST(JSON_EXTRACT(payload_json, '$.job_type') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.job_type') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.provider') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.provider') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.memory_scope') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.memory_scope') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.target_embedding') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.target_embedding') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.desired_settings_revision') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.desired_settings_revision') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.binding') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.binding') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.authority_scope') AS JSON) = CAST(JSON_EXTRACT(NEW.authorization_json, '$.authority_scope') AS JSON));
        IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization Job mismatch'; END IF;
    ELSE
        IF ((NEW.creation_order IS NOT NULL AND OLD.creation_order IS NOT NULL AND NEW.creation_order<>OLD.creation_order) OR (NEW.creation_order IS NULL AND OLD.creation_order IS NOT NULL) OR (NEW.creation_order IS NOT NULL AND OLD.creation_order IS NULL))
            OR ((NEW.job_id IS NOT NULL AND OLD.job_id IS NOT NULL AND NEW.job_id<>OLD.job_id) OR (NEW.job_id IS NULL AND OLD.job_id IS NOT NULL) OR (NEW.job_id IS NOT NULL AND OLD.job_id IS NULL))
            OR ((NEW.provider_id IS NOT NULL AND OLD.provider_id IS NOT NULL AND STRCMP(NEW.provider_id,OLD.provider_id)<>0) OR (NEW.provider_id IS NULL AND OLD.provider_id IS NOT NULL) OR (NEW.provider_id IS NOT NULL AND OLD.provider_id IS NULL))
            OR ((NEW.provider_plugin_id IS NOT NULL AND OLD.provider_plugin_id IS NOT NULL AND STRCMP(NEW.provider_plugin_id,OLD.provider_plugin_id)<>0) OR (NEW.provider_plugin_id IS NULL AND OLD.provider_plugin_id IS NOT NULL) OR (NEW.provider_plugin_id IS NOT NULL AND OLD.provider_plugin_id IS NULL))
            OR ((NEW.memory_scope_id IS NOT NULL AND OLD.memory_scope_id IS NOT NULL AND STRCMP(NEW.memory_scope_id,OLD.memory_scope_id)<>0) OR (NEW.memory_scope_id IS NULL AND OLD.memory_scope_id IS NOT NULL) OR (NEW.memory_scope_id IS NOT NULL AND OLD.memory_scope_id IS NULL))
            OR ((NEW.created_at IS NOT NULL AND OLD.created_at IS NOT NULL AND STRCMP(NEW.created_at,OLD.created_at)<>0) OR (NEW.created_at IS NULL AND OLD.created_at IS NOT NULL) OR (NEW.created_at IS NOT NULL AND OLD.created_at IS NULL))
            OR ((NEW.authorization_digest IS NOT NULL AND OLD.authorization_digest IS NOT NULL AND NEW.authorization_digest<>OLD.authorization_digest) OR (NEW.authorization_digest IS NULL AND OLD.authorization_digest IS NOT NULL) OR (NEW.authorization_digest IS NOT NULL AND OLD.authorization_digest IS NULL))
            OR ((NEW.provider_activated_manifest_digest IS NOT NULL AND OLD.provider_activated_manifest_digest IS NOT NULL AND NEW.provider_activated_manifest_digest<>OLD.provider_activated_manifest_digest) OR (NEW.provider_activated_manifest_digest IS NULL AND OLD.provider_activated_manifest_digest IS NOT NULL) OR (NEW.provider_activated_manifest_digest IS NOT NULL AND OLD.provider_activated_manifest_digest IS NULL))
            OR ((NEW.provider_runtime_artifact_revision IS NOT NULL AND OLD.provider_runtime_artifact_revision IS NOT NULL AND NEW.provider_runtime_artifact_revision<>OLD.provider_runtime_artifact_revision) OR (NEW.provider_runtime_artifact_revision IS NULL AND OLD.provider_runtime_artifact_revision IS NOT NULL) OR (NEW.provider_runtime_artifact_revision IS NOT NULL AND OLD.provider_runtime_artifact_revision IS NULL))
            OR ((NEW.memory_scope_digest IS NOT NULL AND OLD.memory_scope_digest IS NOT NULL AND NEW.memory_scope_digest<>OLD.memory_scope_digest) OR (NEW.memory_scope_digest IS NULL AND OLD.memory_scope_digest IS NOT NULL) OR (NEW.memory_scope_digest IS NOT NULL AND OLD.memory_scope_digest IS NULL))
            OR ((NEW.authority_scope_digest IS NOT NULL AND OLD.authority_scope_digest IS NOT NULL AND NEW.authority_scope_digest<>OLD.authority_scope_digest) OR (NEW.authority_scope_digest IS NULL AND OLD.authority_scope_digest IS NOT NULL) OR (NEW.authority_scope_digest IS NOT NULL AND OLD.authority_scope_digest IS NULL))
            OR ((NEW.binding_digest IS NOT NULL AND OLD.binding_digest IS NOT NULL AND NEW.binding_digest<>OLD.binding_digest) OR (NEW.binding_digest IS NULL AND OLD.binding_digest IS NOT NULL) OR (NEW.binding_digest IS NOT NULL AND OLD.binding_digest IS NULL))
            OR ((NEW.authority_scope_schema_id IS NOT NULL AND OLD.authority_scope_schema_id IS NOT NULL AND NEW.authority_scope_schema_id<>OLD.authority_scope_schema_id) OR (NEW.authority_scope_schema_id IS NULL AND OLD.authority_scope_schema_id IS NOT NULL) OR (NEW.authority_scope_schema_id IS NOT NULL AND OLD.authority_scope_schema_id IS NULL))
            OR ((NEW.binding_schema_id IS NOT NULL AND OLD.binding_schema_id IS NOT NULL AND NEW.binding_schema_id<>OLD.binding_schema_id) OR (NEW.binding_schema_id IS NULL AND OLD.binding_schema_id IS NOT NULL) OR (NEW.binding_schema_id IS NOT NULL AND OLD.binding_schema_id IS NULL))
            OR ((NEW.authorization_json IS NOT NULL AND OLD.authorization_json IS NOT NULL AND STRCMP(NEW.authorization_json,OLD.authorization_json)<>0) OR (NEW.authorization_json IS NULL AND OLD.authorization_json IS NOT NULL) OR (NEW.authorization_json IS NOT NULL AND OLD.authorization_json IS NULL)) THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization identity is immutable';
        END IF;
        IF NOT (NEW.state <=> OLD.state) THEN
            SET valid = 0;
            IF OLD.state='active' AND NEW.state='cutover_reserved' THEN
                SELECT COUNT(*) INTO valid FROM settings WHERE STRCMP(scope_type,'plugin')=0
                AND STRCMP(scope_id,OLD.provider_plugin_id)=0
                AND STRCMP(setting_key,'kernel.plugin_settings.document.v1')=0
                AND ((CASE (JSON_TYPE(JSON_EXTRACT(value_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(value_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object' AND (CASE (JSON_TYPE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin)) END)='string')
                AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.desired_settings_revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.desired_settings_revision')) COLLATE utf8mb4_0900_bin) END))=0;
            END IF;
            IF NOT (OLD.state='active' AND NEW.state IN ('cancel_requested','invalidated'))
              AND NOT (OLD.state IN ('cancel_requested','cutover_reserved') AND NEW.state='invalidated')
              AND NOT (OLD.state='active' AND NEW.state='cutover_reserved' AND valid>0) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization transition';
            END IF;
            IF ((NEW.acquisition_generation IS NOT NULL AND OLD.acquisition_generation IS NOT NULL AND NEW.acquisition_generation<>OLD.acquisition_generation) OR (NEW.acquisition_generation IS NULL AND OLD.acquisition_generation IS NOT NULL) OR (NEW.acquisition_generation IS NOT NULL AND OLD.acquisition_generation IS NULL)) OR ((NEW.last_acquired_at IS NOT NULL AND OLD.last_acquired_at IS NOT NULL AND STRCMP(NEW.last_acquired_at,OLD.last_acquired_at)<>0) OR (NEW.last_acquired_at IS NULL AND OLD.last_acquired_at IS NOT NULL) OR (NEW.last_acquired_at IS NOT NULL AND OLD.last_acquired_at IS NULL)) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory transition cannot acquire authority';
            END IF;
        END IF;
        IF NOT (NEW.cancel_requested_at <=> OLD.cancel_requested_at) OR NOT (NEW.cutover_reserved_at <=> OLD.cutover_reserved_at) OR NOT (NEW.invalidated_at <=> OLD.invalidated_at) THEN
            IF NOT (OLD.state='active' AND NEW.state='cancel_requested' AND OLD.cancel_requested_at IS NULL
                    AND NEW.cancel_requested_at IS NOT NULL AND NEW.cutover_reserved_at IS NULL AND NEW.invalidated_at IS NULL)
              AND NOT (OLD.state='active' AND NEW.state='cutover_reserved' AND OLD.cutover_reserved_at IS NULL
                    AND NEW.cutover_reserved_at IS NOT NULL AND NEW.cancel_requested_at IS NULL AND NEW.invalidated_at IS NULL)
              AND NOT (OLD.state IN ('active','cancel_requested','cutover_reserved') AND NEW.state='invalidated'
                    AND OLD.invalidated_at IS NULL AND NEW.invalidated_at IS NOT NULL
                    AND NOT ((NEW.cancel_requested_at IS NOT NULL AND OLD.cancel_requested_at IS NOT NULL AND STRCMP(NEW.cancel_requested_at,OLD.cancel_requested_at)<>0) OR (NEW.cancel_requested_at IS NULL AND OLD.cancel_requested_at IS NOT NULL) OR (NEW.cancel_requested_at IS NOT NULL AND OLD.cancel_requested_at IS NULL)) AND NOT ((NEW.cutover_reserved_at IS NOT NULL AND OLD.cutover_reserved_at IS NOT NULL AND STRCMP(NEW.cutover_reserved_at,OLD.cutover_reserved_at)<>0) OR (NEW.cutover_reserved_at IS NULL AND OLD.cutover_reserved_at IS NOT NULL) OR (NEW.cutover_reserved_at IS NOT NULL AND OLD.cutover_reserved_at IS NULL))) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization timestamps';
            END IF;
        END IF;
        IF NOT (NEW.acquisition_generation <=> OLD.acquisition_generation) OR NOT (NEW.last_acquired_at <=> OLD.last_acquired_at) THEN
            SELECT COUNT(*) INTO valid FROM jobs WHERE id=OLD.job_id
                AND STRCMP(job_type,'memory.revectorize.v1')=0 AND state IN ('queued','running');
            IF NOT (OLD.state<>'invalidated' AND NEW.state=OLD.state
                AND NEW.acquisition_generation=OLD.acquisition_generation+1 AND NEW.last_acquired_at IS NOT NULL
                AND NOT ((NEW.cancel_requested_at IS NOT NULL AND OLD.cancel_requested_at IS NOT NULL AND STRCMP(NEW.cancel_requested_at,OLD.cancel_requested_at)<>0) OR (NEW.cancel_requested_at IS NULL AND OLD.cancel_requested_at IS NOT NULL) OR (NEW.cancel_requested_at IS NOT NULL AND OLD.cancel_requested_at IS NULL)) AND NOT ((NEW.cutover_reserved_at IS NOT NULL AND OLD.cutover_reserved_at IS NOT NULL AND STRCMP(NEW.cutover_reserved_at,OLD.cutover_reserved_at)<>0) OR (NEW.cutover_reserved_at IS NULL AND OLD.cutover_reserved_at IS NOT NULL) OR (NEW.cutover_reserved_at IS NOT NULL AND OLD.cutover_reserved_at IS NULL)) AND NOT ((NEW.invalidated_at IS NOT NULL AND OLD.invalidated_at IS NOT NULL AND STRCMP(NEW.invalidated_at,OLD.invalidated_at)<>0) OR (NEW.invalidated_at IS NULL AND OLD.invalidated_at IS NOT NULL) OR (NEW.invalidated_at IS NOT NULL AND OLD.invalidated_at IS NULL)) AND valid=1) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization acquisition';
            END IF;
        END IF;
    END IF;
END
/
CREATE TRIGGER memory_authorization_guard_del BEFORE DELETE ON memory_revectorization_job_authorizations FOR EACH ROW
BEGIN
DECLARE valid BIGINT;
    IF TRUE THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorizations cannot be deleted'; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        ((OLD.acquisition_generation=0 AND OLD.last_acquired_at IS NULL) OR (OLD.acquisition_generation>0 AND OLD.last_acquired_at IS NOT NULL)) AND
        ((OLD.state='active' AND OLD.cancel_requested_at IS NULL AND OLD.cutover_reserved_at IS NULL AND OLD.invalidated_at IS NULL)
        OR (OLD.state='cancel_requested' AND OLD.cancel_requested_at IS NOT NULL AND OLD.cutover_reserved_at IS NULL AND OLD.invalidated_at IS NULL)
        OR (OLD.state='cutover_reserved' AND OLD.cancel_requested_at IS NULL AND OLD.cutover_reserved_at IS NOT NULL AND OLD.invalidated_at IS NULL)
        OR (OLD.state='invalidated' AND OLD.invalidated_at IS NOT NULL AND NOT (OLD.cancel_requested_at IS NOT NULL AND OLD.cutover_reserved_at IS NOT NULL)));
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization state'; END IF;
    IF OLD.provider_id IS NULL OR CHAR_LENGTH(OLD.provider_id)=0 OR STRCMP(OLD.provider_id,TRIM(OLD.provider_id))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; IF OLD.provider_plugin_id IS NULL OR CHAR_LENGTH(OLD.provider_plugin_id)=0 OR STRCMP(OLD.provider_plugin_id,TRIM(OLD.provider_plugin_id))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; IF OLD.memory_scope_id IS NULL OR CHAR_LENGTH(OLD.memory_scope_id)=0 OR STRCMP(OLD.memory_scope_id,TRIM(OLD.memory_scope_id))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF;
    IF OLD.created_at IS NULL OR CHAR_LENGTH(OLD.created_at)=0 OR STRCMP(OLD.created_at,TRIM(OLD.created_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; IF OLD.updated_at IS NULL OR CHAR_LENGTH(OLD.updated_at)=0 OR STRCMP(OLD.updated_at,TRIM(OLD.updated_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF;
    IF OLD.last_acquired_at IS NOT NULL THEN IF OLD.last_acquired_at IS NULL OR CHAR_LENGTH(OLD.last_acquired_at)=0 OR STRCMP(OLD.last_acquired_at,TRIM(OLD.last_acquired_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    IF OLD.cancel_requested_at IS NOT NULL THEN IF OLD.cancel_requested_at IS NULL OR CHAR_LENGTH(OLD.cancel_requested_at)=0 OR STRCMP(OLD.cancel_requested_at,TRIM(OLD.cancel_requested_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    IF OLD.cutover_reserved_at IS NOT NULL THEN IF OLD.cutover_reserved_at IS NULL OR CHAR_LENGTH(OLD.cutover_reserved_at)=0 OR STRCMP(OLD.cutover_reserved_at,TRIM(OLD.cutover_reserved_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    IF OLD.invalidated_at IS NOT NULL THEN IF OLD.invalidated_at IS NULL OR CHAR_LENGTH(OLD.invalidated_at)=0 OR STRCMP(OLD.invalidated_at,TRIM(OLD.invalidated_at))<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization text is invalid'; END IF; END IF;
    SELECT COUNT(*) INTO valid FROM dual WHERE
        ((CASE (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object')
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END)<=64 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END END)='memory.revectorize.job_authorization.v1'
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin) END)<=64 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.job_type')) COLLATE utf8mb4_0900_bin) END END)='memory.revectorize.v1'
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.job_id')) COLLATE utf8mb4_0900_bin) END END)=OLD.job_id
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.provider.provider_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.provider.provider_id')) COLLATE utf8mb4_0900_bin) END),OLD.provider_id)=0
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.provider.provider_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.provider.provider_plugin_id')) COLLATE utf8mb4_0900_bin) END),OLD.provider_plugin_id)=0
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.provider.activated_manifest_digest')) COLLATE utf8mb4_0900_bin) END END)=OLD.provider_activated_manifest_digest
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.provider.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin) END END)=OLD.provider_runtime_artifact_revision
        AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.memory_scope.memory_scope_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.memory_scope.memory_scope_id')) COLLATE utf8mb4_0900_bin) END),OLD.memory_scope_id)=0
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.memory_scope.digest')) COLLATE utf8mb4_0900_bin) END END)=OLD.memory_scope_digest
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.authority_scope.schema_id')) COLLATE utf8mb4_0900_bin) END END)=OLD.authority_scope_schema_id
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.authority_scope.digest')) COLLATE utf8mb4_0900_bin) END END)=OLD.authority_scope_digest
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.binding.schema_id')) COLLATE utf8mb4_0900_bin) END END)=OLD.binding_schema_id
        AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.binding.digest')) COLLATE utf8mb4_0900_bin) END END)=OLD.binding_digest;
    IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization identity is inconsistent'; END IF;
    IF FALSE THEN
        IF OLD.state<>'active' OR OLD.acquisition_generation<>0
           OR OLD.last_acquired_at IS NOT NULL OR OLD.cancel_requested_at IS NOT NULL
           OR OLD.cutover_reserved_at IS NOT NULL OR OLD.invalidated_at IS NOT NULL
           OR STRCMP(OLD.created_at,OLD.updated_at)<>0 THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization must begin active';
        END IF;
        SELECT COUNT(*) INTO valid FROM jobs WHERE id=OLD.job_id
          AND STRCMP(job_type,'memory.revectorize.v1')=0 AND state IN ('queued','running')
          AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END)<=64 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.schema_id')) COLLATE utf8mb4_0900_bin) END END)='memory.revectorize.job_metadata.v1'
          AND (CAST(JSON_EXTRACT(payload_json, '$.job_type') AS JSON) = CAST(JSON_EXTRACT(OLD.authorization_json, '$.job_type') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.provider') AS JSON) = CAST(JSON_EXTRACT(OLD.authorization_json, '$.provider') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.memory_scope') AS JSON) = CAST(JSON_EXTRACT(OLD.authorization_json, '$.memory_scope') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.target_embedding') AS JSON) = CAST(JSON_EXTRACT(OLD.authorization_json, '$.target_embedding') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.desired_settings_revision') AS JSON) = CAST(JSON_EXTRACT(OLD.authorization_json, '$.desired_settings_revision') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.binding') AS JSON) = CAST(JSON_EXTRACT(OLD.authorization_json, '$.binding') AS JSON))
          AND (CAST(JSON_EXTRACT(payload_json, '$.authority_scope') AS JSON) = CAST(JSON_EXTRACT(OLD.authorization_json, '$.authority_scope') AS JSON));
        IF valid<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization Job mismatch'; END IF;
    ELSE
        IF ((OLD.creation_order IS NOT NULL AND OLD.creation_order IS NOT NULL AND OLD.creation_order<>OLD.creation_order) OR (OLD.creation_order IS NULL AND OLD.creation_order IS NOT NULL) OR (OLD.creation_order IS NOT NULL AND OLD.creation_order IS NULL))
            OR ((OLD.job_id IS NOT NULL AND OLD.job_id IS NOT NULL AND OLD.job_id<>OLD.job_id) OR (OLD.job_id IS NULL AND OLD.job_id IS NOT NULL) OR (OLD.job_id IS NOT NULL AND OLD.job_id IS NULL))
            OR ((OLD.provider_id IS NOT NULL AND OLD.provider_id IS NOT NULL AND STRCMP(OLD.provider_id,OLD.provider_id)<>0) OR (OLD.provider_id IS NULL AND OLD.provider_id IS NOT NULL) OR (OLD.provider_id IS NOT NULL AND OLD.provider_id IS NULL))
            OR ((OLD.provider_plugin_id IS NOT NULL AND OLD.provider_plugin_id IS NOT NULL AND STRCMP(OLD.provider_plugin_id,OLD.provider_plugin_id)<>0) OR (OLD.provider_plugin_id IS NULL AND OLD.provider_plugin_id IS NOT NULL) OR (OLD.provider_plugin_id IS NOT NULL AND OLD.provider_plugin_id IS NULL))
            OR ((OLD.memory_scope_id IS NOT NULL AND OLD.memory_scope_id IS NOT NULL AND STRCMP(OLD.memory_scope_id,OLD.memory_scope_id)<>0) OR (OLD.memory_scope_id IS NULL AND OLD.memory_scope_id IS NOT NULL) OR (OLD.memory_scope_id IS NOT NULL AND OLD.memory_scope_id IS NULL))
            OR ((OLD.created_at IS NOT NULL AND OLD.created_at IS NOT NULL AND STRCMP(OLD.created_at,OLD.created_at)<>0) OR (OLD.created_at IS NULL AND OLD.created_at IS NOT NULL) OR (OLD.created_at IS NOT NULL AND OLD.created_at IS NULL))
            OR ((OLD.authorization_digest IS NOT NULL AND OLD.authorization_digest IS NOT NULL AND OLD.authorization_digest<>OLD.authorization_digest) OR (OLD.authorization_digest IS NULL AND OLD.authorization_digest IS NOT NULL) OR (OLD.authorization_digest IS NOT NULL AND OLD.authorization_digest IS NULL))
            OR ((OLD.provider_activated_manifest_digest IS NOT NULL AND OLD.provider_activated_manifest_digest IS NOT NULL AND OLD.provider_activated_manifest_digest<>OLD.provider_activated_manifest_digest) OR (OLD.provider_activated_manifest_digest IS NULL AND OLD.provider_activated_manifest_digest IS NOT NULL) OR (OLD.provider_activated_manifest_digest IS NOT NULL AND OLD.provider_activated_manifest_digest IS NULL))
            OR ((OLD.provider_runtime_artifact_revision IS NOT NULL AND OLD.provider_runtime_artifact_revision IS NOT NULL AND OLD.provider_runtime_artifact_revision<>OLD.provider_runtime_artifact_revision) OR (OLD.provider_runtime_artifact_revision IS NULL AND OLD.provider_runtime_artifact_revision IS NOT NULL) OR (OLD.provider_runtime_artifact_revision IS NOT NULL AND OLD.provider_runtime_artifact_revision IS NULL))
            OR ((OLD.memory_scope_digest IS NOT NULL AND OLD.memory_scope_digest IS NOT NULL AND OLD.memory_scope_digest<>OLD.memory_scope_digest) OR (OLD.memory_scope_digest IS NULL AND OLD.memory_scope_digest IS NOT NULL) OR (OLD.memory_scope_digest IS NOT NULL AND OLD.memory_scope_digest IS NULL))
            OR ((OLD.authority_scope_digest IS NOT NULL AND OLD.authority_scope_digest IS NOT NULL AND OLD.authority_scope_digest<>OLD.authority_scope_digest) OR (OLD.authority_scope_digest IS NULL AND OLD.authority_scope_digest IS NOT NULL) OR (OLD.authority_scope_digest IS NOT NULL AND OLD.authority_scope_digest IS NULL))
            OR ((OLD.binding_digest IS NOT NULL AND OLD.binding_digest IS NOT NULL AND OLD.binding_digest<>OLD.binding_digest) OR (OLD.binding_digest IS NULL AND OLD.binding_digest IS NOT NULL) OR (OLD.binding_digest IS NOT NULL AND OLD.binding_digest IS NULL))
            OR ((OLD.authority_scope_schema_id IS NOT NULL AND OLD.authority_scope_schema_id IS NOT NULL AND OLD.authority_scope_schema_id<>OLD.authority_scope_schema_id) OR (OLD.authority_scope_schema_id IS NULL AND OLD.authority_scope_schema_id IS NOT NULL) OR (OLD.authority_scope_schema_id IS NOT NULL AND OLD.authority_scope_schema_id IS NULL))
            OR ((OLD.binding_schema_id IS NOT NULL AND OLD.binding_schema_id IS NOT NULL AND OLD.binding_schema_id<>OLD.binding_schema_id) OR (OLD.binding_schema_id IS NULL AND OLD.binding_schema_id IS NOT NULL) OR (OLD.binding_schema_id IS NOT NULL AND OLD.binding_schema_id IS NULL))
            OR ((OLD.authorization_json IS NOT NULL AND OLD.authorization_json IS NOT NULL AND STRCMP(OLD.authorization_json,OLD.authorization_json)<>0) OR (OLD.authorization_json IS NULL AND OLD.authorization_json IS NOT NULL) OR (OLD.authorization_json IS NOT NULL AND OLD.authorization_json IS NULL)) THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization identity is immutable';
        END IF;
        IF NOT (OLD.state <=> OLD.state) THEN
            SET valid = 0;
            IF OLD.state='active' AND OLD.state='cutover_reserved' THEN
                SELECT COUNT(*) INTO valid FROM settings WHERE STRCMP(scope_type,'plugin')=0
                AND STRCMP(scope_id,OLD.provider_plugin_id)=0
                AND STRCMP(setting_key,'kernel.plugin_settings.document.v1')=0
                AND ((CASE (JSON_TYPE(JSON_EXTRACT(value_json, '$')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(value_json, '$')) COLLATE utf8mb4_0900_bin)) END)='object' AND (CASE (JSON_TYPE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin)) END)='string')
                AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(value_json, '$.revision')) COLLATE utf8mb4_0900_bin) END),(CASE WHEN (JSON_TYPE(JSON_EXTRACT(OLD.authorization_json, '$.desired_settings_revision')) COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(OLD.authorization_json, '$.desired_settings_revision')) COLLATE utf8mb4_0900_bin) END))=0;
            END IF;
            IF NOT (OLD.state='active' AND OLD.state IN ('cancel_requested','invalidated'))
              AND NOT (OLD.state IN ('cancel_requested','cutover_reserved') AND OLD.state='invalidated')
              AND NOT (OLD.state='active' AND OLD.state='cutover_reserved' AND valid>0) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization transition';
            END IF;
            IF ((OLD.acquisition_generation IS NOT NULL AND OLD.acquisition_generation IS NOT NULL AND OLD.acquisition_generation<>OLD.acquisition_generation) OR (OLD.acquisition_generation IS NULL AND OLD.acquisition_generation IS NOT NULL) OR (OLD.acquisition_generation IS NOT NULL AND OLD.acquisition_generation IS NULL)) OR ((OLD.last_acquired_at IS NOT NULL AND OLD.last_acquired_at IS NOT NULL AND STRCMP(OLD.last_acquired_at,OLD.last_acquired_at)<>0) OR (OLD.last_acquired_at IS NULL AND OLD.last_acquired_at IS NOT NULL) OR (OLD.last_acquired_at IS NOT NULL AND OLD.last_acquired_at IS NULL)) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory transition cannot acquire authority';
            END IF;
        END IF;
        IF NOT (OLD.cancel_requested_at <=> OLD.cancel_requested_at) OR NOT (OLD.cutover_reserved_at <=> OLD.cutover_reserved_at) OR NOT (OLD.invalidated_at <=> OLD.invalidated_at) THEN
            IF NOT (OLD.state='active' AND OLD.state='cancel_requested' AND OLD.cancel_requested_at IS NULL
                    AND OLD.cancel_requested_at IS NOT NULL AND OLD.cutover_reserved_at IS NULL AND OLD.invalidated_at IS NULL)
              AND NOT (OLD.state='active' AND OLD.state='cutover_reserved' AND OLD.cutover_reserved_at IS NULL
                    AND OLD.cutover_reserved_at IS NOT NULL AND OLD.cancel_requested_at IS NULL AND OLD.invalidated_at IS NULL)
              AND NOT (OLD.state IN ('active','cancel_requested','cutover_reserved') AND OLD.state='invalidated'
                    AND OLD.invalidated_at IS NULL AND OLD.invalidated_at IS NOT NULL
                    AND NOT ((OLD.cancel_requested_at IS NOT NULL AND OLD.cancel_requested_at IS NOT NULL AND STRCMP(OLD.cancel_requested_at,OLD.cancel_requested_at)<>0) OR (OLD.cancel_requested_at IS NULL AND OLD.cancel_requested_at IS NOT NULL) OR (OLD.cancel_requested_at IS NOT NULL AND OLD.cancel_requested_at IS NULL)) AND NOT ((OLD.cutover_reserved_at IS NOT NULL AND OLD.cutover_reserved_at IS NOT NULL AND STRCMP(OLD.cutover_reserved_at,OLD.cutover_reserved_at)<>0) OR (OLD.cutover_reserved_at IS NULL AND OLD.cutover_reserved_at IS NOT NULL) OR (OLD.cutover_reserved_at IS NOT NULL AND OLD.cutover_reserved_at IS NULL))) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization timestamps';
            END IF;
        END IF;
        IF NOT (OLD.acquisition_generation <=> OLD.acquisition_generation) OR NOT (OLD.last_acquired_at <=> OLD.last_acquired_at) THEN
            SELECT COUNT(*) INTO valid FROM jobs WHERE id=OLD.job_id
                AND STRCMP(job_type,'memory.revectorize.v1')=0 AND state IN ('queued','running');
            IF NOT (OLD.state<>'invalidated' AND OLD.state=OLD.state
                AND OLD.acquisition_generation=OLD.acquisition_generation+1 AND OLD.last_acquired_at IS NOT NULL
                AND NOT ((OLD.cancel_requested_at IS NOT NULL AND OLD.cancel_requested_at IS NOT NULL AND STRCMP(OLD.cancel_requested_at,OLD.cancel_requested_at)<>0) OR (OLD.cancel_requested_at IS NULL AND OLD.cancel_requested_at IS NOT NULL) OR (OLD.cancel_requested_at IS NOT NULL AND OLD.cancel_requested_at IS NULL)) AND NOT ((OLD.cutover_reserved_at IS NOT NULL AND OLD.cutover_reserved_at IS NOT NULL AND STRCMP(OLD.cutover_reserved_at,OLD.cutover_reserved_at)<>0) OR (OLD.cutover_reserved_at IS NULL AND OLD.cutover_reserved_at IS NOT NULL) OR (OLD.cutover_reserved_at IS NOT NULL AND OLD.cutover_reserved_at IS NULL)) AND NOT ((OLD.invalidated_at IS NOT NULL AND OLD.invalidated_at IS NOT NULL AND STRCMP(OLD.invalidated_at,OLD.invalidated_at)<>0) OR (OLD.invalidated_at IS NULL AND OLD.invalidated_at IS NOT NULL) OR (OLD.invalidated_at IS NOT NULL AND OLD.invalidated_at IS NULL)) AND valid=1) THEN
                SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Invalid Memory authorization acquisition';
            END IF;
        END IF;
    END IF;
END
/
CREATE TRIGGER memory_one_live_build_insert BEFORE INSERT ON memory_revectorization_job_authorizations FOR EACH ROW
BEGIN
    DECLARE active_count BIGINT;
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory writer is unavailable'; END IF;
    IF NEW.state<>'invalidated' THEN
        SELECT COUNT(*) INTO active_count FROM memory_revectorization_job_authorizations
        WHERE state<>'invalidated' AND provider_plugin_id=NEW.provider_plugin_id AND memory_scope_id=NEW.memory_scope_id;
        IF active_count<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20027,MESSAGE_TEXT='A Memory build is already active'; END IF;
    END IF;
END
/
CREATE TRIGGER memory_one_live_build_update BEFORE UPDATE ON memory_revectorization_job_authorizations FOR EACH ROW
BEGIN
    DECLARE active_count BIGINT;
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory writer is unavailable'; END IF;
    IF NEW.state<>'invalidated' THEN
        SELECT COUNT(*) INTO active_count FROM memory_revectorization_job_authorizations
        WHERE state<>'invalidated' AND job_id<>OLD.job_id AND provider_plugin_id=NEW.provider_plugin_id AND memory_scope_id=NEW.memory_scope_id;
        IF active_count<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20027,MESSAGE_TEXT='A Memory build is already active'; END IF;
    END IF;
END
/
CREATE TRIGGER memory_job_guard_ins BEFORE INSERT ON jobs FOR EACH ROW
guard_block: BEGIN
DECLARE present BIGINT;
DECLARE invalidated BIGINT;

    IF FALSE AND NOT (NOT (NEW.id <=> NEW.id) OR NOT (NEW.job_type <=> NEW.job_type) OR NOT (NEW.payload_json <=> NEW.payload_json) OR NOT (NEW.state <=> NEW.state)) THEN LEAVE guard_block; END IF;
    IF FALSE THEN
        SELECT COUNT(*) INTO present FROM memory_revectorization_job_authorizations WHERE job_id=NEW.id;
        IF present>0 AND (NEW.id<>NEW.id OR STRCMP(NEW.job_type,NEW.job_type)<>0
                OR STRCMP(NEW.payload_json,NEW.payload_json)<>0) THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Authorized Memory Job identity is immutable';
        END IF;
    END IF;
    IF NEW.state IN ('completed','failed','cancelled') THEN
        IF TRUE AND STRCMP(NEW.job_type,'memory.revectorize.v1')=0 THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory Job cannot begin terminal';
        ELSEIF FALSE AND (STRCMP(NEW.job_type,'memory.revectorize.v1')=0
                OR STRCMP(NEW.job_type,'memory.revectorize.v1')=0) THEN
            SELECT COUNT(*) INTO invalidated FROM memory_revectorization_job_authorizations WHERE job_id=NEW.id AND state='invalidated';
            IF invalidated<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization must be invalidated first'; END IF;
        END IF;
    END IF;
END
/
CREATE TRIGGER memory_job_guard_upd BEFORE UPDATE ON jobs FOR EACH ROW
guard_block: BEGIN
DECLARE present BIGINT;
DECLARE invalidated BIGINT;

    IF TRUE AND NOT (NOT (NEW.id <=> OLD.id) OR NOT (NEW.job_type <=> OLD.job_type) OR NOT (NEW.payload_json <=> OLD.payload_json) OR NOT (NEW.state <=> OLD.state)) THEN LEAVE guard_block; END IF;
    IF TRUE THEN
        SELECT COUNT(*) INTO present FROM memory_revectorization_job_authorizations WHERE job_id=OLD.id;
        IF present>0 AND (NEW.id<>OLD.id OR STRCMP(NEW.job_type,OLD.job_type)<>0
                OR STRCMP(NEW.payload_json,OLD.payload_json)<>0) THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Authorized Memory Job identity is immutable';
        END IF;
    END IF;
    IF NEW.state IN ('completed','failed','cancelled') THEN
        IF FALSE AND STRCMP(NEW.job_type,'memory.revectorize.v1')=0 THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory Job cannot begin terminal';
        ELSEIF TRUE AND (STRCMP(OLD.job_type,'memory.revectorize.v1')=0
                OR STRCMP(NEW.job_type,'memory.revectorize.v1')=0) THEN
            SELECT COUNT(*) INTO invalidated FROM memory_revectorization_job_authorizations WHERE job_id=OLD.id AND state='invalidated';
            IF invalidated<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory authorization must be invalidated first'; END IF;
        END IF;
    END IF;
END
/
CREATE TRIGGER memory_cutover_settings_guard_ins BEFORE INSERT ON settings FOR EACH ROW
guard_block: BEGIN
DECLARE reserved_count BIGINT;

    IF FALSE AND NOT (NOT (NEW.scope_type <=> NEW.scope_type) OR NOT (NEW.scope_id <=> NEW.scope_id) OR NOT (NEW.setting_key <=> NEW.setting_key) OR NOT (NEW.value_json <=> NEW.value_json)) THEN LEAVE guard_block; END IF;
    IF FALSE OR FALSE THEN
        IF STRCMP(NEW.scope_type,'plugin')=0 AND STRCMP(NEW.setting_key,'kernel.plugin_settings.document.v1')=0 THEN
            SELECT COUNT(*) INTO reserved_count FROM memory_revectorization_job_authorizations
                WHERE state='cutover_reserved' AND STRCMP(provider_plugin_id,NEW.scope_id)=0;
            IF reserved_count>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory cutover reserves plugin settings'; END IF;
        END IF;
    END IF;
    IF FALSE OR TRUE THEN
        IF STRCMP(NEW.scope_type,'plugin')=0 AND STRCMP(NEW.setting_key,'kernel.plugin_settings.document.v1')=0 THEN
            SELECT COUNT(*) INTO reserved_count FROM memory_revectorization_job_authorizations
                WHERE state='cutover_reserved' AND STRCMP(provider_plugin_id,NEW.scope_id)=0;
            IF reserved_count>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory cutover reserves plugin settings'; END IF;
        END IF;
    END IF;
END
/
CREATE TRIGGER memory_cutover_settings_guard_upd BEFORE UPDATE ON settings FOR EACH ROW
guard_block: BEGIN
DECLARE reserved_count BIGINT;

    IF TRUE AND NOT (NOT (NEW.scope_type <=> OLD.scope_type) OR NOT (NEW.scope_id <=> OLD.scope_id) OR NOT (NEW.setting_key <=> OLD.setting_key) OR NOT (NEW.value_json <=> OLD.value_json)) THEN LEAVE guard_block; END IF;
    IF TRUE OR FALSE THEN
        IF STRCMP(OLD.scope_type,'plugin')=0 AND STRCMP(OLD.setting_key,'kernel.plugin_settings.document.v1')=0 THEN
            SELECT COUNT(*) INTO reserved_count FROM memory_revectorization_job_authorizations
                WHERE state='cutover_reserved' AND STRCMP(provider_plugin_id,OLD.scope_id)=0;
            IF reserved_count>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory cutover reserves plugin settings'; END IF;
        END IF;
    END IF;
    IF TRUE OR FALSE THEN
        IF STRCMP(NEW.scope_type,'plugin')=0 AND STRCMP(NEW.setting_key,'kernel.plugin_settings.document.v1')=0 THEN
            SELECT COUNT(*) INTO reserved_count FROM memory_revectorization_job_authorizations
                WHERE state='cutover_reserved' AND STRCMP(provider_plugin_id,NEW.scope_id)=0;
            IF reserved_count>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory cutover reserves plugin settings'; END IF;
        END IF;
    END IF;
END
/
CREATE TRIGGER memory_cutover_settings_guard_del BEFORE DELETE ON settings FOR EACH ROW
guard_block: BEGIN
DECLARE reserved_count BIGINT;

    IF FALSE AND NOT (NOT (OLD.scope_type <=> OLD.scope_type) OR NOT (OLD.scope_id <=> OLD.scope_id) OR NOT (OLD.setting_key <=> OLD.setting_key) OR NOT (OLD.value_json <=> OLD.value_json)) THEN LEAVE guard_block; END IF;
    IF FALSE OR TRUE THEN
        IF STRCMP(OLD.scope_type,'plugin')=0 AND STRCMP(OLD.setting_key,'kernel.plugin_settings.document.v1')=0 THEN
            SELECT COUNT(*) INTO reserved_count FROM memory_revectorization_job_authorizations
                WHERE state='cutover_reserved' AND STRCMP(provider_plugin_id,OLD.scope_id)=0;
            IF reserved_count>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory cutover reserves plugin settings'; END IF;
        END IF;
    END IF;
    IF FALSE OR FALSE THEN
        IF STRCMP(OLD.scope_type,'plugin')=0 AND STRCMP(OLD.setting_key,'kernel.plugin_settings.document.v1')=0 THEN
            SELECT COUNT(*) INTO reserved_count FROM memory_revectorization_job_authorizations
                WHERE state='cutover_reserved' AND STRCMP(provider_plugin_id,OLD.scope_id)=0;
            IF reserved_count>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20028,MESSAGE_TEXT='Memory cutover reserves plugin settings'; END IF;
        END IF;
    END IF;
END
/
