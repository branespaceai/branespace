CREATE FUNCTION [__core__].core_json_number(@value nvarchar(max))
RETURNS nvarchar(max)
AS
BEGIN
    DECLARE @sign nvarchar(1)=N'',@exponent bigint=0,@position int,@scale bigint=0,@zeros bigint;
    IF LEFT(@value,1)=N'-' BEGIN SET @sign=N'-'; SET @value=SUBSTRING(@value,2,LEN(@value)); END;
    SET @position=CHARINDEX(N'e',LOWER(@value));
    IF @position>0 BEGIN
        SET @exponent=TRY_CONVERT(bigint,SUBSTRING(@value,@position+1,LEN(@value)));
        IF @exponent IS NULL OR @exponent NOT BETWEEN -1000000000 AND 1000000000 RETURN NULL;
        SET @value=LEFT(@value,@position-1);
    END;
    SET @position=CHARINDEX(N'.',@value);
    IF @position>0 BEGIN SET @scale=LEN(@value)-@position; SET @value=REPLACE(@value,N'.',N''); END;
    SET @position=PATINDEX(N'%[^0]%',@value COLLATE Latin1_General_100_BIN2_UTF8);
    IF @position=0 RETURN N'0';
    SET @value=SUBSTRING(@value,@position,LEN(@value));
    SET @zeros=PATINDEX(N'%[^0]%',REVERSE(@value) COLLATE Latin1_General_100_BIN2_UTF8)-1;
    SET @value=LEFT(@value,LEN(@value)-@zeros);
    RETURN @sign+@value+N'e'+CONVERT(nvarchar(32),@exponent+@zeros-@scale);
END
/
CREATE FUNCTION [__core__].core_json_equal(@left nvarchar(max),@right nvarchar(max))
RETURNS bit
AS
BEGIN
    IF @left IS NULL OR @right IS NULL RETURN NULL;
    IF ISJSON(@left,VALUE)<>1 OR ISJSON(@right,VALUE)<>1 RETURN 0;
    DECLARE @pending TABLE (id bigint IDENTITY(1,1),l nvarchar(max),r nvarchar(max),lt int,rt int);
    DECLARE @lentries TABLE ([key] nvarchar(4000),[value] nvarchar(max),[type] int);
    DECLARE @rentries TABLE ([key] nvarchar(4000),[value] nvarchar(max),[type] int);
    INSERT INTO @pending(l,r,lt,rt)
        SELECT l.value,r.value,l.type,r.type FROM OPENJSON(N'['+@left+N']') l CROSS JOIN OPENJSON(N'['+@right+N']') r;
    DECLARE @id bigint,@l nvarchar(max),@r nvarchar(max),@lt int,@rt int;
    WHILE EXISTS (SELECT 1 FROM @pending) BEGIN
        SELECT TOP (1) @id=id,@l=l,@r=r,@lt=lt,@rt=rt FROM @pending ORDER BY id DESC;
        DELETE FROM @pending WHERE id=@id;
        IF @lt<>@rt RETURN 0;
        IF @lt IN (1,3) AND CONVERT(varbinary(max),@l)<>CONVERT(varbinary(max),@r) RETURN 0;
        IF @lt=2 BEGIN
            SET @l=[__core__].core_json_number(@l); SET @r=[__core__].core_json_number(@r);
            IF @l IS NULL OR @r IS NULL OR CONVERT(varbinary(max),@l)<>CONVERT(varbinary(max),@r) RETURN 0;
        END;
        IF @lt IN (4,5) BEGIN
            DELETE FROM @lentries; DELETE FROM @rentries;
            INSERT INTO @lentries SELECT [key],[value],[type] FROM OPENJSON(@l);
            INSERT INTO @rentries SELECT [key],[value],[type] FROM OPENJSON(@r);
            IF EXISTS (SELECT CONVERT(varbinary(8000),[key]) FROM @lentries GROUP BY CONVERT(varbinary(8000),[key]) HAVING COUNT(*)>1)
               OR EXISTS (SELECT CONVERT(varbinary(8000),[key]) FROM @rentries GROUP BY CONVERT(varbinary(8000),[key]) HAVING COUNT(*)>1) RETURN 0;
            IF EXISTS (SELECT 1 FROM @lentries l FULL JOIN @rentries r
                ON CONVERT(varbinary(8000),l.[key])=CONVERT(varbinary(8000),r.[key])
                WHERE l.[key] IS NULL OR r.[key] IS NULL) RETURN 0;
            INSERT INTO @pending(l,r,lt,rt)
                SELECT l.value,r.value,l.type,r.type FROM @lentries l JOIN @rentries r
                ON CONVERT(varbinary(8000),l.[key])=CONVERT(varbinary(8000),r.[key]);
        END;
    END;
    RETURN 1;
END
/
CREATE FUNCTION [__core__].core_json_type(
    @document nvarchar(max), @parent nvarchar(4000), @key nvarchar(4000)
) RETURNS tinyint AS
BEGIN
    IF ISJSON(@document,VALUE)<>1 RETURN NULL;
    IF @parent IS NULL
        RETURN (SELECT [type] FROM OPENJSON(CONCAT(N'[',@document,N']')));
    RETURN (SELECT [type] FROM OPENJSON(@document,@parent)
        WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),@key));
END
/
CREATE FUNCTION [__core__].core_json_scalar(
    @document nvarchar(max), @parent nvarchar(4000), @key nvarchar(4000),
    @types varchar(11)
) RETURNS nvarchar(max) AS
BEGIN
    IF ISJSON(@document,VALUE)<>1 RETURN NULL;
    IF @parent IS NULL
        RETURN (SELECT [value] FROM OPENJSON(CONCAT(N'[',@document,N']'))
            WHERE CHARINDEX(','+CONVERT(varchar(1),[type])+',',','+@types+',')>0);
    RETURN (SELECT [value] FROM OPENJSON(@document,@parent)
        WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),@key)
        AND CHARINDEX(','+CONVERT(varchar(1),[type])+',',','+@types+',')>0);
END
/
CREATE FUNCTION [__core__].core_json_fragment(
    @document nvarchar(max), @parent nvarchar(4000), @key nvarchar(4000)
) RETURNS nvarchar(max) AS
BEGIN
    DECLARE @type tinyint=[__core__].core_json_type(@document,@parent,@key);
    IF @type IS NULL RETURN NULL;
    IF @type=0 RETURN N'null';
    DECLARE @value nvarchar(max)=[__core__].core_json_scalar(@document,@parent,@key,'1,2,3,4,5');
    IF @type=1 RETURN N'"'+STRING_ESCAPE(@value,'json')+N'"';
    RETURN @value;
END
/
CREATE TABLE core_write_serialization (
    singleton TINYINT PRIMARY KEY NONCLUSTERED CHECK (singleton = 1),
    event_head BIGINT NOT NULL CHECK (event_head BETWEEN 0 AND 9223372036854775807)
)
/
INSERT INTO core_write_serialization VALUES (1, 0)
/
CREATE TABLE events (
    sequence BIGINT NOT NULL DEFAULT 0 PRIMARY KEY NONCLUSTERED CHECK (sequence BETWEEN 1 AND 9223372036854775807),
    id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (id = TRIM(id)),
    event_type nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (event_type = TRIM(event_type)),
    actor_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (actor_id = TRIM(actor_id)),
    source nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (source = TRIM(source)),
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL
)
/
CREATE UNIQUE INDEX events_u1 ON events(id)
/
CREATE INDEX events_event_type_idx ON events (event_type)
/
CREATE TABLE branes (
    id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED CHECK (id = TRIM(id)),
    brane_type nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (brane_type = TRIM(brane_type)),
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    FOREIGN KEY (source_event_id) REFERENCES events(id)
)
/
CREATE INDEX branes_type_created_idx ON branes (brane_type,
    created_at)
/
CREATE TABLE relations (
    id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    relation_type nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    weight float DEFAULT 1 NOT NULL CHECK (weight >= 0 AND weight <= 1.7976931348623157e308),
    schema_version BIGINT DEFAULT 1 NOT NULL CHECK (schema_version > 0),
    FOREIGN KEY (source_event_id) REFERENCES events(id)
)
/
CREATE TABLE relation_participants (
    relation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    position BIGINT NOT NULL CHECK (position > 0),
    role nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    target_type nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (target_type IN (
        'brane', 'event', 'job', 'run', 'move', 'object', 'plugin', 'capability', 'policy', 'device'
    )),
    target_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY NONCLUSTERED (relation_id, position),
    participant_identity AS CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),CONCAT(LEN(relation_id),N':',relation_id,LEN(target_type),N':',target_type,LEN(target_id),N':',target_id)))) PERSISTED,
    FOREIGN KEY (relation_id) REFERENCES relations(id) ON DELETE CASCADE
)
/
CREATE UNIQUE INDEX relation_participant_identity ON relation_participants(participant_identity)
/
CREATE INDEX relation_participants_target_idx ON relation_participants (target_type,
    target_id)
/
CREATE TABLE command_idempotency (
    storage_key BINARY(32) PRIMARY KEY NONCLUSTERED,
    command_name nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    command_origin nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    authority_scope nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    caller_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    capability_name nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    requested_provider_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    profile_namespace nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8,
    idempotency_key nvarchar(128) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    request_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL
        CHECK (REGEXP_LIKE(request_digest, '^sha256:[0-9a-f]{64}$', 'c')),
    state nvarchar(11) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('in_progress', 'completed', 'failed')),
    selected_provider_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    invocation_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    trace_event_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    trace_event_sequence BIGINT CHECK (trace_event_sequence > 0),
    failure_category nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8,
    failure_reason nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8,
    created_at nvarchar(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    updated_at nvarchar(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    expires_at nvarchar(20) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    CHECK ((trace_event_id IS NULL AND trace_event_sequence IS NULL)
        OR (trace_event_id IS NOT NULL AND trace_event_sequence IS NOT NULL))
)
/
CREATE INDEX command_idempotency_expiry_idx ON command_idempotency (expires_at)
/
CREATE TABLE core_storage_identity (
    singleton TINYINT PRIMARY KEY NONCLUSTERED CHECK (singleton=1),
    store_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    history_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    initialization_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    bootstrap_digest nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (store_id) REFERENCES branes(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(store_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX core_storage_identity_u1 ON core_storage_identity(store_id)
/
CREATE UNIQUE INDEX core_storage_identity_u2 ON core_storage_identity(history_id)
/
CREATE UNIQUE INDEX core_storage_identity_u3 ON core_storage_identity(initialization_id)
/
CREATE UNIQUE INDEX core_storage_identity_u4 ON core_storage_identity(source_event_id)
/
CREATE TABLE core_storage_history_receipts (
    receipt_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    kind nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (kind IN ('anchor', 'history')),
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    payload_digest nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (receipt_id) REFERENCES branes(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(receipt_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX core_storage_history_receipts_u1 ON core_storage_history_receipts(source_event_id)
/
CREATE TABLE core_history_deletion_exclusions (
    history_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    conversation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    payload_digest nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY NONCLUSTERED (history_id, conversation_id),
    FOREIGN KEY (history_id) REFERENCES branes(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(history_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX core_history_deletion_exclusions_u1 ON core_history_deletion_exclusions(source_event_id)
/
CREATE TABLE local_identity_bindings (
    local_binding nvarchar(19) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED CHECK (local_binding='local.node.operator'),
    principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    private_space_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    ownership_relation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    CHECK (principal_id <> private_space_id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (ownership_relation_id) REFERENCES relations(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(principal_id)<=72),
    CHECK (DATALENGTH(private_space_id)<=72),
    CHECK (DATALENGTH(ownership_relation_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX local_identity_bindings_u1 ON local_identity_bindings(principal_id)
/
CREATE UNIQUE INDEX local_identity_bindings_u2 ON local_identity_bindings(private_space_id)
/
CREATE UNIQUE INDEX local_identity_bindings_u3 ON local_identity_bindings(ownership_relation_id)
/
CREATE UNIQUE INDEX local_identity_bindings_u4 ON local_identity_bindings(source_event_id)
/
CREATE TABLE resource_ownerships (
    resource_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    private_space_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    ownership_relation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    CHECK (resource_id <> principal_id AND resource_id <> private_space_id),
    CHECK (principal_id <> private_space_id),
    FOREIGN KEY (resource_id) REFERENCES branes(id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (ownership_relation_id) REFERENCES relations(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(resource_id)<=72),
    CHECK (DATALENGTH(principal_id)<=72),
    CHECK (DATALENGTH(private_space_id)<=72),
    CHECK (DATALENGTH(ownership_relation_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX resource_ownerships_u1 ON resource_ownerships(ownership_relation_id)
/
CREATE UNIQUE INDEX resource_ownerships_u2 ON resource_ownerships(source_event_id)
/
CREATE INDEX resource_ownerships_scope_idx
    ON resource_ownerships(principal_id, private_space_id, resource_id)
/
CREATE TABLE managed_memberships (
    context_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    private_space_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    ownership_relation_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    binding_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('active','revoked')),
    revision BIGINT NOT NULL CHECK (revision >= 1),
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY NONCLUSTERED (context_id, principal_id),
    CHECK (principal_id <> private_space_id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (ownership_relation_id) REFERENCES relations(id),
    FOREIGN KEY (binding_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(principal_id)<=72),
    CHECK (DATALENGTH(private_space_id)<=72),
    CHECK (DATALENGTH(ownership_relation_id)<=72),
    CHECK (DATALENGTH(binding_event_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX managed_memberships_u1 ON managed_memberships(private_space_id)
/
CREATE UNIQUE INDEX managed_memberships_u2 ON managed_memberships(binding_event_id)
/
CREATE TABLE managed_identity_bindings (
    binding_key BINARY(32) PRIMARY KEY NONCLUSTERED,
    context_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    issuer nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    subject nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (context_id, principal_id) REFERENCES managed_memberships(context_id, principal_id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(principal_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX managed_identity_bindings_u1 ON managed_identity_bindings(source_event_id)
/
CREATE TABLE connections (
    connection_id nvarchar(37) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    display_name nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    connection_type_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    declaring_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    connection_type_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    settings_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(settings_json,VALUE)=1),
    secret_refs_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(secret_refs_json,VALUE)=1),
    status nvarchar(8) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (status IN ('active', 'disabled', 'deleted')),
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    disabled_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    deleted_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    CHECK (
        (status='active' AND disabled_at IS NULL AND deleted_at IS NULL)
        OR (status='disabled' AND disabled_at IS NOT NULL AND deleted_at IS NULL)
        OR (status='deleted' AND deleted_at IS NOT NULL)
    )
)
/
CREATE TABLE connection_defaults (
    type_key BINARY(32) PRIMARY KEY NONCLUSTERED,
    connection_type_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    connection_id nvarchar(37) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    set_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    FOREIGN KEY (connection_id) REFERENCES connections(connection_id)
)
/
CREATE TABLE permission_grants (
    coordinate_key BINARY(32) PRIMARY KEY NONCLUSTERED,
    caller_key BINARY(32) NOT NULL,
    capability_key BINARY(32) NOT NULL,
    scope_key BINARY(32) NOT NULL,
    caller_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    capability_name nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    risk_class nvarchar(32) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (risk_class IN
        ('low', 'medium', 'high', 'critical', 'physical.observe', 'physical.simulate', 'physical.actuate', 'physical.emergency_stop')),
    granted_by nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    granted_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    status nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (status IN ('active', 'revoked')),
    revoked_by nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    revoked_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    CHECK ((status='active' AND revoked_by IS NULL AND revoked_at IS NULL)
        OR (status='revoked' AND revoked_at IS NOT NULL))
)
/
CREATE INDEX permission_grants_caller_idx ON permission_grants (caller_key,
    status)
/
CREATE INDEX permission_grants_capability_idx ON permission_grants (capability_key,
    status)
/
CREATE INDEX permission_grants_scope_idx ON permission_grants (scope_key,
    status)
/
CREATE TABLE scoped_permission_grants (
    coordinate_key BINARY(32) PRIMARY KEY NONCLUSTERED,
    caller_key BINARY(32) NOT NULL,
    capability_key BINARY(32) NOT NULL,
    scope_key BINARY(32) NOT NULL,
    caller_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    capability_name nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    risk_class nvarchar(32) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (risk_class IN
        ('low', 'medium', 'high', 'critical', 'physical.observe', 'physical.simulate', 'physical.actuate', 'physical.emergency_stop')),
    authority_scope_schema_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    authority_scope_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    authority_scope_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(authority_scope_json,VALUE)=1),
    granted_by nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    granted_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    status nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (status IN ('active', 'revoked')),
    revoked_by nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    revoked_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    CHECK ((status='active' AND revoked_by IS NULL AND revoked_at IS NULL)
        OR (status='revoked' AND revoked_at IS NOT NULL))
)
/
CREATE INDEX scoped_permission_grants_caller_idx ON scoped_permission_grants (caller_key,
    status)
/
CREATE INDEX scoped_permission_grants_capability_idx ON scoped_permission_grants (capability_key,
    status)
/
CREATE INDEX scoped_permission_grants_scope_idx ON scoped_permission_grants (scope_key,
    status)
/
CREATE TABLE jobs (
    id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    job_type nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    job_type_key BINARY(32) NOT NULL,
    state nvarchar(9) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('queued','running','completed','failed','cancelled')),
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL
)
/
CREATE INDEX jobs_created_idx ON jobs (created_at,
    id)
/
CREATE INDEX jobs_type_created_idx ON jobs (job_type_key,
    created_at,
    id)
/
CREATE TABLE runs (
    id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    job_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(9) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('queued','running','completed','failed','cancelled')),
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    FOREIGN KEY (job_id) REFERENCES jobs(id)
)
/
CREATE INDEX runs_job_created_idx ON runs (job_id,
    created_at,
    id)
/
CREATE TABLE moves (
    id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    run_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    sequence BIGINT NOT NULL CHECK (sequence BETWEEN 1 AND 9223372036854775807),
    move_type nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(9) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('pending','running','completed','failed','skipped')),
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    FOREIGN KEY (run_id) REFERENCES runs(id)
)
/
CREATE UNIQUE INDEX moves_u1 ON moves(run_id,sequence)
/
CREATE TABLE plugin_lifecycle (
    plugin_key BINARY(32) PRIMARY KEY NONCLUSTERED,
    plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    name nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    version nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_root nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    manifest_path nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(9) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('installed','enabled','disabled')),
    installed_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL
)
/
CREATE TABLE settings (
    coordinate_key BINARY(32) PRIMARY KEY NONCLUSTERED,
    scope_key BINARY(32) NOT NULL,
    document_key BINARY(32) NOT NULL,
    scope_type nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    scope_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    setting_key nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    value_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(value_json,VALUE)=1),
    created_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL,
    updated_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 DEFAULT (CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z') NOT NULL
)
/
CREATE INDEX settings_scope_idx ON settings (scope_key)
/
CREATE INDEX settings_document_idx ON settings (document_key)
/
