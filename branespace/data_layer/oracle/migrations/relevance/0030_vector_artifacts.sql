-- Unreleased v1 representation: require a fresh vector projection, not a legacy importer.
CREATE TABLE vector_contract_cutover_guard (empty NUMBER(19) NOT NULL CHECK(empty=0))
/
INSERT INTO vector_contract_cutover_guard SELECT COUNT(*) FROM relevance_message_vectors
/
INSERT INTO vector_contract_cutover_guard SELECT COUNT(*) FROM relevance_record_vectors
/
INSERT INTO vector_contract_cutover_guard SELECT COUNT(*) FROM relevance_projection_generations
/
INSERT INTO vector_contract_cutover_guard SELECT COUNT(*) FROM relevance_native_vector_layouts
/
DROP TABLE vector_contract_cutover_guard PURGE
/
DROP TABLE relevance_message_lexical_terms PURGE
/
DROP TABLE relevance_record_lexical_terms PURGE
/
DROP TABLE relevance_message_vectors PURGE
/
DROP TABLE relevance_record_vectors PURGE
/
CREATE TABLE relevance_artifact_scopes (
    scope_digest VARCHAR2(71 CHAR) PRIMARY KEY,
    maintenance_route_digest VARCHAR2(71 CHAR) NOT NULL,
    projection_space_digest VARCHAR2(71 CHAR) NOT NULL,
    UNIQUE(maintenance_route_digest,projection_space_digest)
)
/
CREATE TABLE relevance_artifact_generations (
    job_id VARCHAR2(36 CHAR) PRIMARY KEY REFERENCES relevance_host_projection_coordination(job_id),
    scope_digest VARCHAR2(71 CHAR) NOT NULL REFERENCES relevance_artifact_scopes(scope_digest),
    lineage_id VARCHAR2(36 CHAR) NOT NULL REFERENCES relevance_host_projection_coordination(job_id),
    epoch NUMBER(19) NOT NULL CHECK(epoch>0),
    base_job_id VARCHAR2(36 CHAR) REFERENCES relevance_artifact_generations(job_id),
    base_epoch NUMBER(19),
    published_epoch NUMBER(19),
    member_count NUMBER(19) NOT NULL CHECK(member_count>=0),
    retired NUMBER(1) DEFAULT 0 NOT NULL CHECK(retired IN(0,1)),
    UNIQUE(lineage_id,epoch),
    CHECK(base_epoch IS NULL OR base_job_id IS NOT NULL),
    CHECK(published_epoch IS NULL OR published_epoch=epoch)
)
/
CREATE TABLE relevance_base_inheritances (
    job_id VARCHAR2(36 CHAR) PRIMARY KEY REFERENCES relevance_artifact_generations(job_id),
    operation_id VARCHAR2(36 CHAR) NOT NULL,
    operation_digest VARCHAR2(71 CHAR) NOT NULL,
    base_generation_digest VARCHAR2(71 CHAR) NOT NULL,
    inherited_count NUMBER(19) NOT NULL CHECK(inherited_count>=0),
    FOREIGN KEY(job_id,operation_id) REFERENCES relevance_projection_operation_journal(job_id,operation_id)
)
/
-- Immutable content-free lineage; source deletion still erases payloads below.
CREATE TABLE relevance_vector_artifacts (
    artifact_digest VARCHAR2(71 CHAR) PRIMARY KEY,
    scope_digest VARCHAR2(71 CHAR) NOT NULL REFERENCES relevance_artifact_scopes(scope_digest),
    source_kind VARCHAR2(7 CHAR) NOT NULL CHECK(source_kind IN('message','record')),
    source_id VARCHAR2(36 CHAR) NOT NULL,
    version_id VARCHAR2(36 CHAR) NOT NULL,
    facet_digest VARCHAR2(71 CHAR) NOT NULL REFERENCES relevance_vector_facets(facet_digest),
    content_object_id VARCHAR2(64 CHAR) NOT NULL,
    space_digest VARCHAR2(71 CHAR) NOT NULL REFERENCES relevance_vector_spaces(space_digest),
    UNIQUE(artifact_digest,scope_digest),
    UNIQUE(artifact_digest,version_id,content_object_id),
    UNIQUE(artifact_digest,source_id,facet_digest)
)
/
CREATE INDEX relevance_artifact_source ON relevance_vector_artifacts(scope_digest,source_id,facet_digest)
/
CREATE TABLE relevance_vector_payloads (
    artifact_digest VARCHAR2(71 CHAR) PRIMARY KEY,
    version_id VARCHAR2(36 CHAR) NOT NULL,
    content_object_id VARCHAR2(64 CHAR) NOT NULL,
    vector_data BLOB NOT NULL,
    UNIQUE(artifact_digest,version_id),
    FOREIGN KEY(artifact_digest,version_id,content_object_id)
        REFERENCES relevance_vector_artifacts(artifact_digest,version_id,content_object_id),
    FOREIGN KEY(version_id,content_object_id)
        REFERENCES structured_content_references(brane_id,object_id) ON DELETE CASCADE
)
/
CREATE TABLE relevance_artifact_terms (
    artifact_digest VARCHAR2(71 CHAR) NOT NULL REFERENCES relevance_vector_payloads(artifact_digest) ON DELETE CASCADE,
    token VARCHAR2(26 CHAR) NOT NULL,
    term_count NUMBER(19) NOT NULL CHECK(term_count BETWEEN 1 AND 32768),
    PRIMARY KEY(artifact_digest,token),
    CHECK(LENGTH(token)=26 AND REGEXP_LIKE(token,'^[ub]:[0-9a-f]{24}$','c'))
)
/
CREATE TABLE relevance_vector_memberships (
    lineage_id VARCHAR2(36 CHAR) NOT NULL REFERENCES relevance_host_projection_coordination(job_id),
    source_id VARCHAR2(36 CHAR) NOT NULL,
    facet_digest VARCHAR2(71 CHAR) NOT NULL REFERENCES relevance_vector_facets(facet_digest),
    start_epoch NUMBER(19) NOT NULL CHECK(start_epoch>0),
    finish_epoch NUMBER(19),
    artifact_digest VARCHAR2(71 CHAR) NOT NULL,
    PRIMARY KEY(lineage_id,source_id,facet_digest,start_epoch),
    CHECK(finish_epoch IS NULL OR finish_epoch>start_epoch),
    FOREIGN KEY(artifact_digest,source_id,facet_digest)
        REFERENCES relevance_vector_artifacts(artifact_digest,source_id,facet_digest)
)
/
CREATE UNIQUE INDEX relevance_membership_open
ON relevance_vector_memberships(
    CASE WHEN finish_epoch IS NULL THEN lineage_id END,
    CASE WHEN finish_epoch IS NULL THEN source_id END,
    CASE WHEN finish_epoch IS NULL THEN facet_digest END)
/
CREATE INDEX relevance_membership_artifact ON relevance_vector_memberships(artifact_digest)
/
CREATE TABLE relevance_vector_changes (
    job_id VARCHAR2(36 CHAR) NOT NULL REFERENCES relevance_artifact_generations(job_id),
    source_id VARCHAR2(36 CHAR) NOT NULL,
    facet_digest VARCHAR2(71 CHAR) NOT NULL REFERENCES relevance_vector_facets(facet_digest),
    artifact_digest VARCHAR2(71 CHAR),
    operation_id VARCHAR2(36 CHAR) NOT NULL,
    PRIMARY KEY(job_id,source_id,facet_digest),
    FOREIGN KEY(artifact_digest,source_id,facet_digest)
        REFERENCES relevance_vector_artifacts(artifact_digest,source_id,facet_digest)
)
/
CREATE INDEX relevance_change_artifact ON relevance_vector_changes(artifact_digest,job_id)
/
CREATE TABLE relevance_vector_batch_completions (
    job_id VARCHAR2(36 CHAR) NOT NULL,
    operation_id VARCHAR2(36 CHAR) NOT NULL,
    input_digest VARCHAR2(71 CHAR) NOT NULL,
    PRIMARY KEY(job_id,operation_id),
    FOREIGN KEY(job_id,operation_id) REFERENCES relevance_projection_operation_journal(job_id,operation_id)
)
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
WITH READ ONLY
/
CREATE VIEW relevance_message_vectors AS
SELECT m.job_id,a.source_id AS message_id,p.vector_data
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
LEFT JOIN relevance_vector_payloads p ON p.artifact_digest=a.artifact_digest
WHERE a.source_kind='message'
WITH READ ONLY
/
CREATE VIEW relevance_record_vectors AS
SELECT m.job_id,a.version_id,a.facet_digest,p.vector_data
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
LEFT JOIN relevance_vector_payloads p ON p.artifact_digest=a.artifact_digest
WHERE a.source_kind='record'
WITH READ ONLY
/
CREATE VIEW relevance_message_lexical_terms AS
SELECT m.job_id,a.source_id AS message_id,t.token,t.term_count
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
JOIN relevance_artifact_terms t ON t.artifact_digest=a.artifact_digest WHERE a.source_kind='message'
WITH READ ONLY
/
CREATE VIEW relevance_record_lexical_terms AS
SELECT m.job_id,a.version_id,a.facet_digest,t.token,t.term_count
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
JOIN relevance_artifact_terms t ON t.artifact_digest=a.artifact_digest WHERE a.source_kind='record'
WITH READ ONLY
/
CREATE TABLE relevance_native_vector_slots (
    scope_digest VARCHAR2(71 CHAR) NOT NULL REFERENCES relevance_artifact_scopes(scope_digest),
    slot NUMBER(1) NOT NULL CHECK(slot IN(0,1)),
    origin_job_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES relevance_native_vector_layouts(job_id),
    PRIMARY KEY(scope_digest,slot)
)
/
CREATE TABLE relevance_native_vector_slot_state (
    scope_digest VARCHAR2(71 CHAR) NOT NULL,
    slot NUMBER(1) NOT NULL,
    current_job_id VARCHAR2(36 CHAR) NOT NULL REFERENCES relevance_host_projection_coordination(job_id),
    serving_revision NUMBER(19) NOT NULL CHECK(serving_revision>0),
    lineage_id VARCHAR2(36 CHAR) NOT NULL REFERENCES relevance_host_projection_coordination(job_id),
    applied_epoch NUMBER(19) NOT NULL CHECK(applied_epoch>=0),
    ready NUMBER(1) DEFAULT 0 NOT NULL CHECK(ready IN(0,1)),
    PRIMARY KEY(scope_digest,slot),
    UNIQUE(scope_digest,slot,serving_revision,current_job_id),
    FOREIGN KEY(scope_digest,slot) REFERENCES relevance_native_vector_slots(scope_digest,slot)
)
/
CREATE TABLE relevance_native_vector_bindings (
    job_id VARCHAR2(36 CHAR) PRIMARY KEY REFERENCES relevance_host_projection_coordination(job_id),
    scope_digest VARCHAR2(71 CHAR) NOT NULL,
    slot NUMBER(1) NOT NULL,
    serving_revision NUMBER(19) NOT NULL CHECK(serving_revision>0),
    UNIQUE(scope_digest,slot,serving_revision),
    FOREIGN KEY(scope_digest,slot) REFERENCES relevance_native_vector_slots(scope_digest,slot)
)
/
CREATE TABLE relevance_native_binding_retirements (
    job_id VARCHAR2(36 CHAR) PRIMARY KEY REFERENCES relevance_host_projection_coordination(job_id),
    request_digest VARCHAR2(71 CHAR) NOT NULL,
    completion_event_id VARCHAR2(36 CHAR) NOT NULL UNIQUE REFERENCES events(id)
)
/
CREATE TRIGGER relevance_binding_retirement_immutable BEFORE UPDATE OR DELETE ON relevance_native_binding_retirements
BEGIN RAISE_APPLICATION_ERROR(-20024,'Native binding retirement is immutable'); END;
/
CREATE TRIGGER relevance_artifact_immutable BEFORE UPDATE ON relevance_vector_artifacts
BEGIN RAISE_APPLICATION_ERROR(-20024,'Vector artifact facts are immutable'); END;
/
CREATE TRIGGER relevance_payload_immutable BEFORE UPDATE ON relevance_vector_payloads
BEGIN RAISE_APPLICATION_ERROR(-20024,'Vector artifact facts are immutable'); END;
/
CREATE TRIGGER relevance_artifact_term_immutable BEFORE UPDATE ON relevance_artifact_terms
BEGIN RAISE_APPLICATION_ERROR(-20024,'Vector artifact facts are immutable'); END;
/
CREATE TRIGGER relevance_inheritance_immutable BEFORE UPDATE OR DELETE ON relevance_base_inheritances
BEGIN RAISE_APPLICATION_ERROR(-20024,'Vector artifact facts are immutable'); END;
/
CREATE TRIGGER relevance_batch_completion_immutable BEFORE UPDATE OR DELETE ON relevance_vector_batch_completions
BEGIN RAISE_APPLICATION_ERROR(-20024,'Vector artifact facts are immutable'); END;
/
CREATE TRIGGER relevance_slot_origin_immutable BEFORE UPDATE OR DELETE ON relevance_native_vector_slots
BEGIN RAISE_APPLICATION_ERROR(-20024,'Vector artifact facts are immutable'); END;
/
CREATE TRIGGER relevance_slot_binding_identity BEFORE UPDATE OR DELETE ON relevance_native_vector_bindings
BEGIN RAISE_APPLICATION_ERROR(-20024,'Vector serving binding identity is immutable'); END;
/
CREATE TRIGGER relevance_payload_dimensions BEFORE INSERT ON relevance_vector_payloads FOR EACH ROW
DECLARE matched NUMBER; BEGIN
    SELECT COUNT(*) INTO matched FROM relevance_vector_artifacts a JOIN relevance_vector_spaces s ON s.space_digest=a.space_digest
    WHERE a.artifact_digest=:NEW.artifact_digest AND DBMS_LOB.GETLENGTH(:NEW.vector_data)=s.dimensions*4;
    IF matched<>1 THEN RAISE_APPLICATION_ERROR(-20024,'Vector dimensions differ'); END IF;
END;
/
CREATE TRIGGER relevance_artifact_source_guard BEFORE INSERT ON relevance_vector_artifacts FOR EACH ROW
DECLARE matched NUMBER; BEGIN
    IF :NEW.source_kind='message' AND :NEW.source_id=:NEW.version_id THEN
        SELECT COUNT(*) INTO matched FROM relevance_vector_message_versions WHERE message_id=:NEW.version_id AND content_object_id=:NEW.content_object_id;
    ELSIF :NEW.source_kind='record' THEN
        SELECT COUNT(*) INTO matched FROM relevance_vector_record_versions WHERE version_id=:NEW.version_id AND record_id=:NEW.source_id AND content_object_id=:NEW.content_object_id;
    ELSE matched:=0; END IF;
    IF matched<>1 THEN RAISE_APPLICATION_ERROR(-20024,'Vector artifact source binding differs'); END IF;
END;
/
CREATE TRIGGER relevance_change_scope BEFORE INSERT OR UPDATE ON relevance_vector_changes FOR EACH ROW
DECLARE matched NUMBER; BEGIN
    IF :NEW.artifact_digest IS NOT NULL THEN
        SELECT COUNT(*) INTO matched FROM relevance_artifact_generations g JOIN relevance_vector_artifacts a ON a.scope_digest=g.scope_digest
        WHERE g.job_id=:NEW.job_id AND a.artifact_digest=:NEW.artifact_digest;
        IF matched<>1 THEN RAISE_APPLICATION_ERROR(-20024,'Vector change scope differs'); END IF;
    END IF;
END;
/
CREATE TRIGGER relevance_membership_scope BEFORE INSERT ON relevance_vector_memberships FOR EACH ROW
DECLARE matched NUMBER; BEGIN
    SELECT COUNT(*) INTO matched FROM relevance_artifact_generations g JOIN relevance_vector_artifacts a ON a.scope_digest=g.scope_digest
    WHERE g.job_id=:NEW.lineage_id AND a.artifact_digest=:NEW.artifact_digest;
    IF matched<>1 THEN RAISE_APPLICATION_ERROR(-20024,'Vector membership scope differs'); END IF;
END;
/
CREATE TRIGGER ORACLE_CHANGED_B1936878175E BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_ARTIFACT_SCOPES BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_78966B99279F BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_ARTIFACT_GENERATIONS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_00583E048D0A BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_BASE_INHERITANCES BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_72DDFF5BEB95 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_VECTOR_ARTIFACTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_DE79D1CA2BE5 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_VECTOR_PAYLOADS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_4DF6291F2108 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_ARTIFACT_TERMS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_627E3118BE1A BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_VECTOR_MEMBERSHIPS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_3F1C4259A0D0 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_VECTOR_CHANGES BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_277F659E1BBA BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_VECTOR_BATCH_COMPLETIONS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_3AAEC7DB5116 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_NATIVE_VECTOR_SLOTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_6D75C80112A4 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_NATIVE_VECTOR_SLOT_STATE BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_A9544D3EB1E2 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_NATIVE_VECTOR_BINDINGS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Core mutation clock is unavailable'); END IF; END;
/
CREATE TRIGGER ORACLE_CHANGED_A8E40AF20465 BEFORE INSERT OR UPDATE OR DELETE ON RELEVANCE_NATIVE_BINDING_RETIREMENTS BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023,'Core mutation clock is unavailable'); END IF; END;
/
