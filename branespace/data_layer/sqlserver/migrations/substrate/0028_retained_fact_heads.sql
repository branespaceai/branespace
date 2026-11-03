-- Rebuildable exact dependency revisions; canonical events remain authority.
/
CREATE FUNCTION [__core__].core_scoped_grant_coordinate(@caller_plugin_id nvarchar(max),@capability_name nvarchar(max),@risk_class nvarchar(max),@authority_scope_schema_id nvarchar(max),@authority_scope_digest nvarchar(max)) RETURNS binary(32) WITH SCHEMABINDING AS
BEGIN
    IF @caller_plugin_id IS NULL OR @capability_name IS NULL OR @risk_class IS NULL OR @authority_scope_schema_id IS NULL OR @authority_scope_digest IS NULL RETURN NULL;
    RETURN CONVERT(binary(32),HASHBYTES('SHA2_256',
        CAST(CONVERT(binary(8),DATALENGTH(@caller_plugin_id)) AS varbinary(max)) +
        CONVERT(varbinary(max),@caller_plugin_id) +
        CONVERT(binary(8),DATALENGTH(@capability_name)) +
        CONVERT(varbinary(max),@capability_name) +
        CONVERT(binary(8),DATALENGTH(@risk_class)) +
        CONVERT(varbinary(max),@risk_class) +
        CONVERT(binary(8),DATALENGTH(@authority_scope_schema_id)) +
        CONVERT(varbinary(max),@authority_scope_schema_id) +
        CONVERT(binary(8),DATALENGTH(@authority_scope_digest)) +
        CONVERT(varbinary(max),@authority_scope_digest)));
END
/
CREATE TABLE local_identity_fact_state (
    singleton bigint NOT NULL PRIMARY KEY NONCLUSTERED CHECK (singleton=1),
    revision bigint NOT NULL CHECK (revision>=0)
)
/
INSERT INTO local_identity_fact_state VALUES (1,0)
/
CREATE TABLE scoped_grant_invalid_state (
    singleton bigint NOT NULL PRIMARY KEY NONCLUSTERED CHECK (singleton=1),
    revision bigint NOT NULL CHECK (revision>=0)
)
/
INSERT INTO scoped_grant_invalid_state VALUES (1,0)
/
CREATE TABLE scoped_grant_fact_state (
    coordinate_key binary(32) NOT NULL PRIMARY KEY NONCLUSTERED,
    caller_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    capability_name nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    risk_class nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    authority_scope_schema_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    authority_scope_digest nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    revision bigint NOT NULL CHECK (revision>=0)
)
/
WITH initial_keys AS (
    SELECT caller_plugin_id, capability_name, risk_class, authority_scope_schema_id, authority_scope_digest FROM scoped_permission_grants
    UNION ALL SELECT j.caller_plugin_id,j.capability_name,j.risk_class,j.authority_scope_schema_id,j.authority_scope_digest FROM events e
    CROSS APPLY (SELECT
            MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'caller_plugin_id') AND [type]=1 THEN [value] END) AS caller_plugin_id,
            COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'caller_plugin_id') THEN 1 END) AS count_caller_plugin_id,
            MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'capability_name') AND [type]=1 THEN [value] END) AS capability_name,
            COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'capability_name') THEN 1 END) AS count_capability_name,
            MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'risk_class') AND [type]=1 THEN [value] END) AS risk_class,
            COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'risk_class') THEN 1 END) AS count_risk_class,
            MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'authority_scope_schema_id') AND [type]=1 THEN [value] END) AS authority_scope_schema_id,
            COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'authority_scope_schema_id') THEN 1 END) AS count_authority_scope_schema_id,
            MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'authority_scope_digest') AND [type]=1 THEN [value] END) AS authority_scope_digest,
            COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'authority_scope_digest') THEN 1 END) AS count_authority_scope_digest
        FROM OPENJSON(CASE WHEN ISJSON(e.payload_json,OBJECT)=1 THEN e.payload_json ELSE N'{}' END)) j
    WHERE e.event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') AND j.caller_plugin_id IS NOT NULL AND j.count_caller_plugin_id=1 AND j.capability_name IS NOT NULL AND j.count_capability_name=1 AND j.risk_class IS NOT NULL AND j.count_risk_class=1 AND j.authority_scope_schema_id IS NOT NULL AND j.count_authority_scope_schema_id=1 AND j.authority_scope_digest IS NOT NULL AND j.count_authority_scope_digest=1
)
INSERT INTO scoped_grant_fact_state
SELECT DISTINCT [__core__].core_scoped_grant_coordinate(k.caller_plugin_id,k.capability_name,k.risk_class,k.authority_scope_schema_id,k.authority_scope_digest),k.caller_plugin_id,k.capability_name,k.risk_class,k.authority_scope_schema_id,k.authority_scope_digest,0 FROM initial_keys k
/
CREATE TRIGGER identity_fact_binding_change ON local_identity_bindings AFTER INSERT,UPDATE,DELETE AS
BEGIN
    SET XACT_ABORT OFF; SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM inserted) OR EXISTS (SELECT 1 FROM deleted)
    BEGIN
        UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
        IF @@ROWCOUNT<>1 THROW 50025,'fact revision state is unavailable',1;
    END
END
/
CREATE TRIGGER identity_fact_brane_change ON branes AFTER INSERT,UPDATE,DELETE AS
BEGIN
    SET XACT_ABORT OFF; SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM (SELECT * FROM inserted UNION ALL SELECT * FROM deleted) x JOIN local_identity_bindings b ON x.id IN (b.principal_id,b.private_space_id))
    BEGIN
        UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
        IF @@ROWCOUNT<>1 THROW 50025,'fact revision state is unavailable',1;
    END
END
/
CREATE TRIGGER identity_fact_relation_change ON relations AFTER INSERT,UPDATE AS
BEGIN
    SET XACT_ABORT OFF; SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM (SELECT * FROM inserted UNION ALL SELECT * FROM deleted) x CROSS JOIN local_identity_bindings b WHERE x.id=b.ownership_relation_id OR (x.relation_type='kernel.identity.owns_private_space.v1' AND EXISTS (SELECT 1 FROM relation_participants p WHERE p.relation_id=x.id AND p.position=2 AND p.role='space' AND p.target_type='brane' AND p.target_id=b.private_space_id)))
    BEGIN
        UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
        IF @@ROWCOUNT<>1 THROW 50025,'fact revision state is unavailable',1;
    END
END
/
CREATE TRIGGER identity_fact_relation_delete ON relations INSTEAD OF DELETE AS
BEGIN
    SET XACT_ABORT OFF; SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM deleted x CROSS JOIN local_identity_bindings b WHERE x.id=b.ownership_relation_id OR (x.relation_type='kernel.identity.owns_private_space.v1' AND EXISTS (SELECT 1 FROM relation_participants p WHERE p.relation_id=x.id AND p.position=2 AND p.role='space' AND p.target_type='brane' AND p.target_id=b.private_space_id)))
    BEGIN
        UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
        IF @@ROWCOUNT<>1 THROW 50025,'fact revision state is unavailable',1;
    END
    DELETE r FROM relations r JOIN deleted d ON r.id=d.id;
END
/
CREATE TRIGGER identity_fact_participant_change ON relation_participants AFTER INSERT,UPDATE,DELETE AS
BEGIN
    SET XACT_ABORT OFF; SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM (SELECT * FROM inserted UNION ALL SELECT * FROM deleted) x CROSS JOIN local_identity_bindings b
        WHERE x.relation_id=b.ownership_relation_id OR EXISTS (
            SELECT 1 FROM relations r WHERE r.id=x.relation_id
            AND r.relation_type='kernel.identity.owns_private_space.v1' AND EXISTS (
                SELECT 1 FROM (SELECT relation_id,position,role,target_type,target_id FROM relation_participants
                    UNION ALL SELECT relation_id,position,role,target_type,target_id FROM inserted
                    UNION ALL SELECT relation_id,position,role,target_type,target_id FROM deleted) p
                WHERE p.relation_id=r.id AND p.position=2 AND p.role='space'
                    AND p.target_type='brane' AND p.target_id=b.private_space_id)))
    BEGIN
        UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
        IF @@ROWCOUNT<>1 THROW 50025,'fact revision state is unavailable',1;
    END
END
/
CREATE TRIGGER identity_fact_event_insert ON events AFTER INSERT AS
BEGIN
    SET XACT_ABORT OFF; SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM inserted WHERE event_type='kernel.identity.local_initialized.v1')
    BEGIN
        UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
        IF @@ROWCOUNT<>1 THROW 50025,'fact revision state is unavailable',1;
    END
END
/
CREATE TRIGGER scoped_grant_fact_change ON scoped_permission_grants AFTER INSERT,UPDATE,DELETE AS
BEGIN
    SET XACT_ABORT OFF; SET NOCOUNT ON;
    IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN;
    IF NOT EXISTS (SELECT 1 FROM scoped_grant_invalid_state WITH (HOLDLOCK) WHERE singleton=1)
        THROW 50025,'grant invalid revision state is unavailable',1;
    DECLARE @keys TABLE (coordinate_key binary(32) NOT NULL,
        caller_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
        capability_name nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
        risk_class nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
        authority_scope_schema_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
        authority_scope_digest nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
        was_old bit NOT NULL,
        PRIMARY KEY (coordinate_key));
    INSERT INTO @keys
    SELECT [__core__].core_scoped_grant_coordinate(x.caller_plugin_id,x.capability_name,x.risk_class,x.authority_scope_schema_id,x.authority_scope_digest),x.caller_plugin_id,x.capability_name,x.risk_class,x.authority_scope_schema_id,x.authority_scope_digest,CONVERT(bit,MAX(x.was_old))
    FROM (SELECT caller_plugin_id, capability_name, risk_class, authority_scope_schema_id, authority_scope_digest,0 AS was_old FROM inserted UNION ALL SELECT caller_plugin_id, capability_name, risk_class, authority_scope_schema_id, authority_scope_digest,1 FROM deleted) x
    GROUP BY [__core__].core_scoped_grant_coordinate(x.caller_plugin_id,x.capability_name,x.risk_class,x.authority_scope_schema_id,x.authority_scope_digest),x.caller_plugin_id,x.capability_name,x.risk_class,x.authority_scope_schema_id,x.authority_scope_digest;
    IF EXISTS (SELECT 1 FROM @keys k JOIN scoped_grant_fact_state h WITH (UPDLOCK,HOLDLOCK) ON h.coordinate_key=k.coordinate_key WHERE NOT (CONVERT(varbinary(max),h.caller_plugin_id)=CONVERT(varbinary(max),k.caller_plugin_id) AND CONVERT(varbinary(max),h.capability_name)=CONVERT(varbinary(max),k.capability_name) AND CONVERT(varbinary(max),h.risk_class)=CONVERT(varbinary(max),k.risk_class) AND CONVERT(varbinary(max),h.authority_scope_schema_id)=CONVERT(varbinary(max),k.authority_scope_schema_id) AND CONVERT(varbinary(max),h.authority_scope_digest)=CONVERT(varbinary(max),k.authority_scope_digest))) THROW 50025,'grant fact revision coordinate differs',1;
    IF EXISTS (SELECT 1 FROM @keys k WHERE k.was_old=1 AND NOT EXISTS
        (SELECT 1 FROM scoped_grant_fact_state h WITH (UPDLOCK,HOLDLOCK) WHERE h.coordinate_key=k.coordinate_key))
        THROW 50025,'grant fact revision state is unavailable',1;
    IF EXISTS (SELECT 1 FROM @keys k WHERE NOT EXISTS
        (SELECT 1 FROM scoped_grant_fact_state h WITH (UPDLOCK,HOLDLOCK) WHERE h.coordinate_key=k.coordinate_key)
        AND (EXISTS (SELECT 1 FROM events e CROSS APPLY (SELECT
            MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'caller_plugin_id') AND [type]=1 THEN [value] END) AS caller_plugin_id,
            COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'caller_plugin_id') THEN 1 END) AS count_caller_plugin_id,
            MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'capability_name') AND [type]=1 THEN [value] END) AS capability_name,
            COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'capability_name') THEN 1 END) AS count_capability_name,
            MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'risk_class') AND [type]=1 THEN [value] END) AS risk_class,
            COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'risk_class') THEN 1 END) AS count_risk_class,
            MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'authority_scope_schema_id') AND [type]=1 THEN [value] END) AS authority_scope_schema_id,
            COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'authority_scope_schema_id') THEN 1 END) AS count_authority_scope_schema_id,
            MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'authority_scope_digest') AND [type]=1 THEN [value] END) AS authority_scope_digest,
            COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'authority_scope_digest') THEN 1 END) AS count_authority_scope_digest
        FROM OPENJSON(CASE WHEN ISJSON(e.payload_json,OBJECT)=1 THEN e.payload_json ELSE N'{}' END)) j WHERE e.event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') AND j.caller_plugin_id IS NOT NULL AND j.count_caller_plugin_id=1 AND j.capability_name IS NOT NULL AND j.count_capability_name=1 AND j.risk_class IS NOT NULL AND j.count_risk_class=1 AND j.authority_scope_schema_id IS NOT NULL AND j.count_authority_scope_schema_id=1 AND j.authority_scope_digest IS NOT NULL AND j.count_authority_scope_digest=1 AND CONVERT(varbinary(max),j.caller_plugin_id)=CONVERT(varbinary(max),k.caller_plugin_id) AND CONVERT(varbinary(max),j.capability_name)=CONVERT(varbinary(max),k.capability_name) AND CONVERT(varbinary(max),j.risk_class)=CONVERT(varbinary(max),k.risk_class) AND CONVERT(varbinary(max),j.authority_scope_schema_id)=CONVERT(varbinary(max),k.authority_scope_schema_id) AND CONVERT(varbinary(max),j.authority_scope_digest)=CONVERT(varbinary(max),k.authority_scope_digest)) OR EXISTS (SELECT 1 FROM scoped_permission_grants g
            WHERE CONVERT(varbinary(max),g.caller_plugin_id)=CONVERT(varbinary(max),k.caller_plugin_id) AND CONVERT(varbinary(max),g.capability_name)=CONVERT(varbinary(max),k.capability_name) AND CONVERT(varbinary(max),g.risk_class)=CONVERT(varbinary(max),k.risk_class) AND CONVERT(varbinary(max),g.authority_scope_schema_id)=CONVERT(varbinary(max),k.authority_scope_schema_id) AND CONVERT(varbinary(max),g.authority_scope_digest)=CONVERT(varbinary(max),k.authority_scope_digest) AND NOT EXISTS (SELECT 1 FROM inserted i WHERE i.coordinate_key=g.coordinate_key))))
        THROW 50025,'grant fact revision state is unavailable',1;
    UPDATE h SET revision=h.revision+1 FROM scoped_grant_fact_state h JOIN @keys k ON k.coordinate_key=h.coordinate_key;
    INSERT INTO scoped_grant_fact_state
    SELECT k.coordinate_key,k.caller_plugin_id,k.capability_name,k.risk_class,k.authority_scope_schema_id,k.authority_scope_digest,1 FROM @keys k
    WHERE NOT EXISTS (SELECT 1 FROM scoped_grant_fact_state h WITH (UPDLOCK,HOLDLOCK) WHERE h.coordinate_key=k.coordinate_key);
END
/
CREATE TRIGGER scoped_grant_fact_event_insert ON events AFTER INSERT AS
BEGIN
    SET XACT_ABORT OFF; SET NOCOUNT ON;
    IF NOT EXISTS (SELECT 1 FROM inserted WHERE event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked')) RETURN;
    IF NOT EXISTS (SELECT 1 FROM scoped_grant_invalid_state WITH (HOLDLOCK) WHERE singleton=1)
        THROW 50025,'grant invalid revision state is unavailable',1;
    DECLARE @facts TABLE (sequence bigint NOT NULL,coordinate_key binary(32),
        caller_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
        capability_name nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
        risk_class nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
        authority_scope_schema_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
        authority_scope_digest nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8);
    INSERT INTO @facts SELECT e.sequence,CASE WHEN j.caller_plugin_id IS NOT NULL AND j.count_caller_plugin_id=1 AND j.capability_name IS NOT NULL AND j.count_capability_name=1 AND j.risk_class IS NOT NULL AND j.count_risk_class=1 AND j.authority_scope_schema_id IS NOT NULL AND j.count_authority_scope_schema_id=1 AND j.authority_scope_digest IS NOT NULL AND j.count_authority_scope_digest=1 THEN [__core__].core_scoped_grant_coordinate(j.caller_plugin_id,j.capability_name,j.risk_class,j.authority_scope_schema_id,j.authority_scope_digest) END,j.caller_plugin_id,j.capability_name,j.risk_class,j.authority_scope_schema_id,j.authority_scope_digest
    FROM inserted e CROSS APPLY (SELECT
            MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'caller_plugin_id') AND [type]=1 THEN [value] END) AS caller_plugin_id,
            COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'caller_plugin_id') THEN 1 END) AS count_caller_plugin_id,
            MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'capability_name') AND [type]=1 THEN [value] END) AS capability_name,
            COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'capability_name') THEN 1 END) AS count_capability_name,
            MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'risk_class') AND [type]=1 THEN [value] END) AS risk_class,
            COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'risk_class') THEN 1 END) AS count_risk_class,
            MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'authority_scope_schema_id') AND [type]=1 THEN [value] END) AS authority_scope_schema_id,
            COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'authority_scope_schema_id') THEN 1 END) AS count_authority_scope_schema_id,
            MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'authority_scope_digest') AND [type]=1 THEN [value] END) AS authority_scope_digest,
            COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'authority_scope_digest') THEN 1 END) AS count_authority_scope_digest
        FROM OPENJSON(CASE WHEN ISJSON(e.payload_json,OBJECT)=1 THEN e.payload_json ELSE N'{}' END)) j WHERE e.event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked');
    IF EXISTS (SELECT 1 FROM @facts WHERE coordinate_key IS NULL)
    BEGIN
        UPDATE scoped_grant_invalid_state SET revision=revision+1 WHERE singleton=1;
        IF @@ROWCOUNT<>1 THROW 50025,'fact revision state is unavailable',1;
    END
    DECLARE @keys TABLE (coordinate_key binary(32) NOT NULL,
        caller_plugin_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
        capability_name nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
        risk_class nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
        authority_scope_schema_id nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
        authority_scope_digest nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
        PRIMARY KEY (coordinate_key));
    INSERT INTO @keys SELECT DISTINCT coordinate_key,caller_plugin_id, capability_name, risk_class, authority_scope_schema_id, authority_scope_digest FROM @facts WHERE coordinate_key IS NOT NULL;
    IF EXISTS (SELECT 1 FROM @keys k JOIN scoped_grant_fact_state h WITH (UPDLOCK,HOLDLOCK) ON h.coordinate_key=k.coordinate_key WHERE NOT (CONVERT(varbinary(max),h.caller_plugin_id)=CONVERT(varbinary(max),k.caller_plugin_id) AND CONVERT(varbinary(max),h.capability_name)=CONVERT(varbinary(max),k.capability_name) AND CONVERT(varbinary(max),h.risk_class)=CONVERT(varbinary(max),k.risk_class) AND CONVERT(varbinary(max),h.authority_scope_schema_id)=CONVERT(varbinary(max),k.authority_scope_schema_id) AND CONVERT(varbinary(max),h.authority_scope_digest)=CONVERT(varbinary(max),k.authority_scope_digest))) THROW 50025,'grant fact revision coordinate differs',1;
    IF EXISTS (SELECT 1 FROM @keys k WHERE NOT EXISTS
        (SELECT 1 FROM scoped_grant_fact_state h WITH (UPDLOCK,HOLDLOCK) WHERE h.coordinate_key=k.coordinate_key)
        AND (EXISTS (SELECT 1 FROM events e CROSS APPLY (SELECT
            MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'caller_plugin_id') AND [type]=1 THEN [value] END) AS caller_plugin_id,
            COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'caller_plugin_id') THEN 1 END) AS count_caller_plugin_id,
            MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'capability_name') AND [type]=1 THEN [value] END) AS capability_name,
            COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'capability_name') THEN 1 END) AS count_capability_name,
            MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'risk_class') AND [type]=1 THEN [value] END) AS risk_class,
            COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'risk_class') THEN 1 END) AS count_risk_class,
            MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'authority_scope_schema_id') AND [type]=1 THEN [value] END) AS authority_scope_schema_id,
            COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'authority_scope_schema_id') THEN 1 END) AS count_authority_scope_schema_id,
            MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'authority_scope_digest') AND [type]=1 THEN [value] END) AS authority_scope_digest,
            COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'authority_scope_digest') THEN 1 END) AS count_authority_scope_digest
        FROM OPENJSON(CASE WHEN ISJSON(e.payload_json,OBJECT)=1 THEN e.payload_json ELSE N'{}' END)) j WHERE e.event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') AND NOT EXISTS (SELECT 1 FROM inserted i WHERE i.sequence=e.sequence) AND j.caller_plugin_id IS NOT NULL AND j.count_caller_plugin_id=1 AND j.capability_name IS NOT NULL AND j.count_capability_name=1 AND j.risk_class IS NOT NULL AND j.count_risk_class=1 AND j.authority_scope_schema_id IS NOT NULL AND j.count_authority_scope_schema_id=1 AND j.authority_scope_digest IS NOT NULL AND j.count_authority_scope_digest=1 AND CONVERT(varbinary(max),j.caller_plugin_id)=CONVERT(varbinary(max),k.caller_plugin_id) AND CONVERT(varbinary(max),j.capability_name)=CONVERT(varbinary(max),k.capability_name) AND CONVERT(varbinary(max),j.risk_class)=CONVERT(varbinary(max),k.risk_class) AND CONVERT(varbinary(max),j.authority_scope_schema_id)=CONVERT(varbinary(max),k.authority_scope_schema_id) AND CONVERT(varbinary(max),j.authority_scope_digest)=CONVERT(varbinary(max),k.authority_scope_digest)) OR EXISTS (SELECT 1 FROM scoped_permission_grants g WHERE CONVERT(varbinary(max),g.caller_plugin_id)=CONVERT(varbinary(max),k.caller_plugin_id) AND CONVERT(varbinary(max),g.capability_name)=CONVERT(varbinary(max),k.capability_name) AND CONVERT(varbinary(max),g.risk_class)=CONVERT(varbinary(max),k.risk_class) AND CONVERT(varbinary(max),g.authority_scope_schema_id)=CONVERT(varbinary(max),k.authority_scope_schema_id) AND CONVERT(varbinary(max),g.authority_scope_digest)=CONVERT(varbinary(max),k.authority_scope_digest))))
        THROW 50025,'grant fact revision state is unavailable',1;
    UPDATE h SET revision=h.revision+1 FROM scoped_grant_fact_state h JOIN @keys k ON k.coordinate_key=h.coordinate_key;
    INSERT INTO scoped_grant_fact_state
    SELECT k.coordinate_key,k.caller_plugin_id,k.capability_name,k.risk_class,k.authority_scope_schema_id,k.authority_scope_digest,1 FROM @keys k
    WHERE NOT EXISTS (SELECT 1 FROM scoped_grant_fact_state h WITH (UPDLOCK,HOLDLOCK) WHERE h.coordinate_key=k.coordinate_key);
END
/
CREATE TRIGGER core_changed_6457d0b54747261a ON local_identity_fact_state AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE TRIGGER core_changed_334594c250fde332 ON scoped_grant_fact_state AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE TRIGGER core_changed_f7403075456369a2 ON scoped_grant_invalid_state AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
