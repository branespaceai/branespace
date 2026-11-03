-- Unreleased v1 cutover requires fresh vector state; no legacy importer.
IF EXISTS (SELECT 1 FROM relevance_message_vectors) OR EXISTS (SELECT 1 FROM relevance_record_vectors) OR EXISTS (SELECT 1 FROM relevance_projection_generations) THROW 50024,'Fresh vector projection state is required',1;
/
DROP TABLE relevance_message_lexical_terms
/
DROP TABLE relevance_record_lexical_terms
/
DROP TABLE relevance_message_vectors
/
DROP TABLE relevance_record_vectors
/
CREATE TABLE relevance_artifact_scopes (
    scope_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED NOT NULL,
    maintenance_route_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    projection_space_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    UNIQUE NONCLUSTERED(maintenance_route_digest,projection_space_digest)
)
/
CREATE TABLE relevance_artifact_generations (
    job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED NOT NULL,
    scope_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    lineage_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    epoch BIGINT NOT NULL CHECK(epoch>0),
    base_job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8,
    base_epoch BIGINT,
    published_epoch BIGINT,
    member_count BIGINT NOT NULL CHECK(member_count>=0),
    retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN(0,1)),
    UNIQUE NONCLUSTERED(lineage_id,epoch),
    FOREIGN KEY(job_id) REFERENCES relevance_host_projection_coordination(job_id),
    FOREIGN KEY(scope_digest) REFERENCES relevance_artifact_scopes(scope_digest),
    FOREIGN KEY(lineage_id) REFERENCES relevance_host_projection_coordination(job_id),
    FOREIGN KEY(base_job_id) REFERENCES relevance_artifact_generations(job_id),
    CHECK(base_epoch IS NULL OR base_job_id IS NOT NULL),
    CHECK(published_epoch IS NULL OR published_epoch=epoch)
)
/
CREATE TABLE relevance_base_inheritances (
    job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED NOT NULL,
    operation_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    operation_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    base_generation_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    inherited_count BIGINT NOT NULL CHECK(inherited_count>=0),
    FOREIGN KEY(job_id) REFERENCES relevance_artifact_generations(job_id),
    FOREIGN KEY(job_id,operation_id) REFERENCES relevance_projection_operation_journal(job_id,operation_id)
)
/
CREATE TABLE relevance_vector_artifacts (
    artifact_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED NOT NULL,
    scope_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_kind NVARCHAR(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK(source_kind IN('message','record')),
    source_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK(DATALENGTH(source_id)<=72),
    version_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK(DATALENGTH(version_id)<=72),
    facet_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    content_object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    space_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    UNIQUE NONCLUSTERED(artifact_digest,version_id,content_object_id),
    UNIQUE NONCLUSTERED(artifact_digest,source_id,facet_digest),
    FOREIGN KEY(scope_digest) REFERENCES relevance_artifact_scopes(scope_digest),
    FOREIGN KEY(facet_digest) REFERENCES relevance_vector_facets(facet_digest),
    FOREIGN KEY(space_digest) REFERENCES relevance_vector_spaces(space_digest)
)
/
CREATE INDEX relevance_artifact_source ON relevance_vector_artifacts(scope_digest,source_id,facet_digest)
/
CREATE TABLE relevance_vector_payloads (
    artifact_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED NOT NULL,
    version_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK(DATALENGTH(version_id)<=72),
    content_object_id NVARCHAR(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    vector_data VARBINARY(MAX) NOT NULL,
    FOREIGN KEY(artifact_digest,version_id,content_object_id) REFERENCES relevance_vector_artifacts(artifact_digest,version_id,content_object_id),
    FOREIGN KEY(version_id,content_object_id) REFERENCES structured_content_references(brane_id,object_id) ON DELETE CASCADE
)
/
CREATE TABLE relevance_artifact_terms (
    artifact_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    token NVARCHAR(26) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    term_count INTEGER NOT NULL CHECK(term_count BETWEEN 1 AND 32768),
    PRIMARY KEY NONCLUSTERED(artifact_digest,token),
    FOREIGN KEY(artifact_digest) REFERENCES relevance_vector_payloads(artifact_digest) ON DELETE CASCADE,
    CHECK(DATALENGTH(token)=52 AND LEFT(token,2) IN('u:','b:') AND RIGHT(token,24) NOT LIKE '%[^0-9a-f]%')
)
/
CREATE TABLE relevance_vector_memberships (
    lineage_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK(DATALENGTH(source_id)<=72),
    facet_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    start_epoch BIGINT NOT NULL CHECK(start_epoch>0),
    finish_epoch BIGINT,
    artifact_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY NONCLUSTERED(lineage_id,source_id,facet_digest,start_epoch),
    FOREIGN KEY(lineage_id) REFERENCES relevance_host_projection_coordination(job_id),
    FOREIGN KEY(facet_digest) REFERENCES relevance_vector_facets(facet_digest),
    FOREIGN KEY(artifact_digest,source_id,facet_digest) REFERENCES relevance_vector_artifacts(artifact_digest,source_id,facet_digest),
    CHECK(finish_epoch IS NULL OR finish_epoch>start_epoch)
)
/
CREATE UNIQUE INDEX relevance_membership_open ON relevance_vector_memberships(lineage_id,source_id,facet_digest) WHERE finish_epoch IS NULL
/
CREATE INDEX relevance_membership_artifact ON relevance_vector_memberships(artifact_digest)
/
CREATE TABLE relevance_vector_changes (
    job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_id NVARCHAR(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK(DATALENGTH(source_id)<=72),
    facet_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    artifact_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8,
    operation_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY NONCLUSTERED(job_id,source_id,facet_digest),
    FOREIGN KEY(job_id) REFERENCES relevance_artifact_generations(job_id),
    FOREIGN KEY(facet_digest) REFERENCES relevance_vector_facets(facet_digest),
    FOREIGN KEY(artifact_digest,source_id,facet_digest) REFERENCES relevance_vector_artifacts(artifact_digest,source_id,facet_digest)
)
/
CREATE TABLE relevance_vector_batch_completions (
    job_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    operation_id NVARCHAR(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    input_digest NVARCHAR(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY NONCLUSTERED(job_id,operation_id),
    FOREIGN KEY(job_id,operation_id) REFERENCES relevance_projection_operation_journal(job_id,operation_id)
)
/
CREATE INDEX relevance_change_artifact ON relevance_vector_changes(artifact_digest,job_id)
/
CREATE VIEW relevance_vector_members AS
SELECT g.job_id,m.source_id,m.facet_digest,m.artifact_digest
FROM relevance_artifact_generations g JOIN relevance_vector_memberships m
    ON m.lineage_id=g.lineage_id AND m.start_epoch<=COALESCE(g.published_epoch,g.base_epoch)
    AND (m.finish_epoch IS NULL OR m.finish_epoch>COALESCE(g.published_epoch,g.base_epoch))
WHERE g.retired=0 AND (g.published_epoch IS NOT NULL OR NOT EXISTS (
    SELECT 1 FROM relevance_vector_changes d
    WHERE d.job_id=g.job_id AND d.source_id=m.source_id AND d.facet_digest=m.facet_digest))
UNION ALL
SELECT g.job_id,d.source_id,d.facet_digest,d.artifact_digest
FROM relevance_artifact_generations g JOIN relevance_vector_changes d ON d.job_id=g.job_id
WHERE g.retired=0 AND g.published_epoch IS NULL AND d.artifact_digest IS NOT NULL
/
CREATE VIEW relevance_message_vectors AS
SELECT m.job_id,a.source_id AS message_id,p.vector_data
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
LEFT JOIN relevance_vector_payloads p ON p.artifact_digest=a.artifact_digest
WHERE a.source_kind='message'
/
CREATE VIEW relevance_record_vectors AS
SELECT m.job_id,a.version_id,a.facet_digest,p.vector_data
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
LEFT JOIN relevance_vector_payloads p ON p.artifact_digest=a.artifact_digest
WHERE a.source_kind='record'
/
CREATE VIEW relevance_message_lexical_terms AS
SELECT m.job_id,a.source_id AS message_id,t.token,t.term_count
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
JOIN relevance_artifact_terms t ON t.artifact_digest=a.artifact_digest WHERE a.source_kind='message'
/
CREATE VIEW relevance_record_lexical_terms AS
SELECT m.job_id,a.version_id,a.facet_digest,t.token,t.term_count
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
JOIN relevance_artifact_terms t ON t.artifact_digest=a.artifact_digest WHERE a.source_kind='record'
/
CREATE TRIGGER relevance_artifact_immutable ON relevance_vector_artifacts AFTER UPDATE
AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM inserted) THROW 50024,'Vector artifact facts are immutable',1;
END
/
CREATE TRIGGER relevance_payload_immutable ON relevance_vector_payloads AFTER UPDATE
AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM inserted) THROW 50024,'Vector artifact facts are immutable',1;
END
/
CREATE TRIGGER relevance_artifact_term_immutable ON relevance_artifact_terms AFTER UPDATE
AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM inserted) THROW 50024,'Vector artifact facts are immutable',1;
END
/
CREATE TRIGGER relevance_inheritance_immutable ON relevance_base_inheritances AFTER UPDATE
AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM inserted) THROW 50024,'Vector artifact facts are immutable',1;
END
/
CREATE TRIGGER relevance_batch_completion_immutable ON relevance_vector_batch_completions AFTER UPDATE
AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM inserted) THROW 50024,'Vector artifact facts are immutable',1;
END
/
CREATE TRIGGER relevance_inheritance_retained ON relevance_base_inheritances AFTER DELETE
AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM deleted) THROW 50024,'Vector artifact receipt is retained',1;
END
/
CREATE TRIGGER relevance_batch_completion_retained ON relevance_vector_batch_completions AFTER DELETE
AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM deleted) THROW 50024,'Vector artifact receipt is retained',1;
END
/
CREATE TRIGGER relevance_payload_dimensions ON relevance_vector_payloads AFTER INSERT
AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM inserted n WHERE NOT EXISTS (SELECT 1 FROM relevance_vector_artifacts a JOIN relevance_vector_spaces s ON s.space_digest=a.space_digest WHERE a.artifact_digest=n.artifact_digest AND DATALENGTH(n.vector_data)=s.dimensions*4)) THROW 50024,'Vector dimensions differ',1;
END
/
CREATE TRIGGER relevance_artifact_source_guard ON relevance_vector_artifacts AFTER INSERT
AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM inserted n WHERE NOT ((n.source_kind='message' AND n.source_id=n.version_id AND EXISTS (SELECT 1 FROM relevance_vector_message_versions v WHERE v.message_id=n.version_id AND v.content_object_id=n.content_object_id)) OR (n.source_kind='record' AND EXISTS (SELECT 1 FROM relevance_vector_record_versions v WHERE v.version_id=n.version_id AND v.record_id=n.source_id AND v.content_object_id=n.content_object_id)))) THROW 50024,'Vector artifact source binding differs',1;
END
/
CREATE TRIGGER relevance_change_scope ON relevance_vector_changes AFTER INSERT,UPDATE
AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM inserted n WHERE n.artifact_digest IS NOT NULL AND NOT EXISTS (SELECT 1 FROM relevance_artifact_generations g JOIN relevance_vector_artifacts a ON a.scope_digest=g.scope_digest WHERE g.job_id=n.job_id AND a.artifact_digest=n.artifact_digest)) THROW 50024,'Vector change scope differs',1;
END
/
CREATE TRIGGER relevance_membership_scope ON relevance_vector_memberships AFTER INSERT
AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON;
    IF EXISTS (SELECT 1 FROM inserted n WHERE NOT EXISTS (SELECT 1 FROM relevance_artifact_generations g JOIN relevance_vector_artifacts a ON a.scope_digest=g.scope_digest WHERE g.job_id=n.lineage_id AND a.artifact_digest=n.artifact_digest)) THROW 50024,'Vector membership scope differs',1;
END
/
CREATE OR ALTER TRIGGER core_changed_ddd16b5c27f59473 ON relevance_artifact_scopes AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE OR ALTER TRIGGER core_changed_326d8bd311117515 ON relevance_artifact_generations AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE OR ALTER TRIGGER core_changed_91bdf552b935946d ON relevance_base_inheritances AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE OR ALTER TRIGGER core_changed_83398a9fe27ce783 ON relevance_vector_artifacts AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE OR ALTER TRIGGER core_changed_46047681929cea5a ON relevance_vector_payloads AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE OR ALTER TRIGGER core_changed_01edcfc80468390d ON relevance_artifact_terms AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE OR ALTER TRIGGER core_changed_444c8dbdbf597e74 ON relevance_vector_memberships AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE OR ALTER TRIGGER core_changed_f882b2bad8ec2ef4 ON relevance_vector_changes AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE OR ALTER TRIGGER core_changed_76553c458cb4031c ON relevance_vector_batch_completions AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
