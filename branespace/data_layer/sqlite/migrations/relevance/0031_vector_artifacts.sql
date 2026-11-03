-- Unreleased v1 representation: require a fresh vector projection, not a legacy importer.
CREATE TABLE vector_contract_cutover_guard (empty INTEGER NOT NULL CHECK(empty=0));
INSERT INTO vector_contract_cutover_guard SELECT COUNT(*) FROM relevance_message_vectors;
INSERT INTO vector_contract_cutover_guard SELECT COUNT(*) FROM relevance_record_vectors;
INSERT INTO vector_contract_cutover_guard SELECT COUNT(*) FROM relevance_projection_generations;
DROP TABLE vector_contract_cutover_guard;
DROP TABLE relevance_message_lexical_terms;
DROP TABLE relevance_record_lexical_terms;
DROP TABLE relevance_message_vectors;
DROP TABLE relevance_record_vectors;

CREATE TABLE relevance_artifact_scopes (
    scope_digest TEXT PRIMARY KEY,
    maintenance_route_digest TEXT NOT NULL,
    projection_space_digest TEXT NOT NULL,
    UNIQUE(maintenance_route_digest,projection_space_digest)
);
CREATE TABLE relevance_artifact_generations (
    job_id TEXT PRIMARY KEY REFERENCES relevance_host_projection_coordination(job_id),
    scope_digest TEXT NOT NULL REFERENCES relevance_artifact_scopes(scope_digest),
    lineage_id TEXT NOT NULL REFERENCES relevance_host_projection_coordination(job_id),
    epoch INTEGER NOT NULL CHECK(typeof(epoch)='integer' AND epoch>0),
    base_job_id TEXT REFERENCES relevance_artifact_generations(job_id),
    base_epoch INTEGER,
    published_epoch INTEGER,
    member_count INTEGER NOT NULL CHECK(typeof(member_count)='integer' AND member_count>=0),
    retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN(0,1)),
    UNIQUE(lineage_id,epoch),
    CHECK(base_epoch IS NULL OR base_job_id IS NOT NULL),
    CHECK(published_epoch IS NULL OR published_epoch=epoch)
);
CREATE TABLE relevance_base_inheritances (
    job_id TEXT PRIMARY KEY REFERENCES relevance_artifact_generations(job_id),
    operation_id TEXT NOT NULL,
    operation_digest TEXT NOT NULL,
    base_generation_digest TEXT NOT NULL,
    inherited_count INTEGER NOT NULL CHECK(typeof(inherited_count)='integer' AND inherited_count>=0),
    FOREIGN KEY(job_id,operation_id) REFERENCES relevance_projection_operation_journal(job_id,operation_id)
);
-- These rows are immutable, content-free lineage; source deletion still erases payloads below.
CREATE TABLE relevance_vector_artifacts (
    artifact_digest TEXT PRIMARY KEY,
    scope_digest TEXT NOT NULL REFERENCES relevance_artifact_scopes(scope_digest),
    source_kind TEXT NOT NULL CHECK(source_kind IN('message','record')),
    source_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    facet_digest TEXT NOT NULL REFERENCES relevance_vector_facets(facet_digest),
    content_object_id TEXT NOT NULL,
    space_digest TEXT NOT NULL REFERENCES relevance_vector_spaces(space_digest),
    UNIQUE(artifact_digest,version_id,content_object_id),
    UNIQUE(artifact_digest,source_id,facet_digest)
);
CREATE INDEX relevance_artifact_source ON relevance_vector_artifacts(scope_digest,source_id,facet_digest);
CREATE TABLE relevance_vector_payloads (
    artifact_digest TEXT PRIMARY KEY,
    version_id TEXT NOT NULL,
    content_object_id TEXT NOT NULL,
    vector_data BLOB NOT NULL,
    FOREIGN KEY(artifact_digest,version_id,content_object_id)
        REFERENCES relevance_vector_artifacts(artifact_digest,version_id,content_object_id),
    FOREIGN KEY(version_id,content_object_id)
        REFERENCES structured_content_references(brane_id,object_id) ON DELETE CASCADE
);
CREATE TABLE relevance_artifact_terms (
    artifact_digest TEXT NOT NULL REFERENCES relevance_vector_payloads(artifact_digest) ON DELETE CASCADE,
    token TEXT NOT NULL,
    term_count INTEGER NOT NULL CHECK(typeof(term_count)='integer' AND term_count BETWEEN 1 AND 32768),
    PRIMARY KEY(artifact_digest,token),
    CHECK(typeof(token)='text' AND length(token)=26 AND substr(token,1,2) IN('u:','b:')
        AND substr(token,3) NOT GLOB '*[^0-9a-f]*')
);
CREATE TABLE relevance_vector_memberships (
    lineage_id TEXT NOT NULL REFERENCES relevance_host_projection_coordination(job_id),
    source_id TEXT NOT NULL,
    facet_digest TEXT NOT NULL REFERENCES relevance_vector_facets(facet_digest),
    start_epoch INTEGER NOT NULL CHECK(typeof(start_epoch)='integer' AND start_epoch>0),
    finish_epoch INTEGER CHECK(finish_epoch IS NULL OR (typeof(finish_epoch)='integer' AND finish_epoch>start_epoch)),
    artifact_digest TEXT NOT NULL,
    PRIMARY KEY(lineage_id,source_id,facet_digest,start_epoch),
    FOREIGN KEY(artifact_digest,source_id,facet_digest)
        REFERENCES relevance_vector_artifacts(artifact_digest,source_id,facet_digest)
);
CREATE UNIQUE INDEX relevance_membership_open
ON relevance_vector_memberships(lineage_id,source_id,facet_digest) WHERE finish_epoch IS NULL;
CREATE INDEX relevance_membership_artifact ON relevance_vector_memberships(artifact_digest);
CREATE TABLE relevance_vector_changes (
    job_id TEXT NOT NULL REFERENCES relevance_artifact_generations(job_id),
    source_id TEXT NOT NULL,
    facet_digest TEXT NOT NULL REFERENCES relevance_vector_facets(facet_digest),
    artifact_digest TEXT,
    operation_id TEXT NOT NULL,
    PRIMARY KEY(job_id,source_id,facet_digest),
    FOREIGN KEY(artifact_digest,source_id,facet_digest)
        REFERENCES relevance_vector_artifacts(artifact_digest,source_id,facet_digest)
);
CREATE TABLE relevance_vector_batch_completions (
    job_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    input_digest TEXT NOT NULL,
    PRIMARY KEY(job_id,operation_id),
    FOREIGN KEY(job_id,operation_id) REFERENCES relevance_projection_operation_journal(job_id,operation_id)
);
CREATE INDEX relevance_change_artifact ON relevance_vector_changes(artifact_digest,job_id);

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
WHERE g.retired=0 AND g.published_epoch IS NULL AND d.artifact_digest IS NOT NULL;
CREATE VIEW relevance_message_vectors AS
SELECT m.job_id,a.source_id AS message_id,p.vector_data
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
LEFT JOIN relevance_vector_payloads p ON p.artifact_digest=a.artifact_digest
WHERE a.source_kind='message';
CREATE VIEW relevance_record_vectors AS
SELECT m.job_id,a.version_id,a.facet_digest,p.vector_data
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
LEFT JOIN relevance_vector_payloads p ON p.artifact_digest=a.artifact_digest
WHERE a.source_kind='record';
CREATE VIEW relevance_message_lexical_terms AS
SELECT m.job_id,a.source_id AS message_id,t.token,t.term_count
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
JOIN relevance_artifact_terms t ON t.artifact_digest=a.artifact_digest WHERE a.source_kind='message';
CREATE VIEW relevance_record_lexical_terms AS
SELECT m.job_id,a.version_id,a.facet_digest,t.token,t.term_count
FROM relevance_vector_members m JOIN relevance_vector_artifacts a ON a.artifact_digest=m.artifact_digest
JOIN relevance_artifact_terms t ON t.artifact_digest=a.artifact_digest WHERE a.source_kind='record';

CREATE TRIGGER relevance_artifact_immutable BEFORE UPDATE ON relevance_vector_artifacts
BEGIN SELECT RAISE(ABORT,'Vector artifact identity is immutable'); END;
CREATE TRIGGER relevance_payload_immutable BEFORE UPDATE ON relevance_vector_payloads
BEGIN SELECT RAISE(ABORT,'Vector artifact payload is immutable'); END;
CREATE TRIGGER relevance_artifact_term_immutable BEFORE UPDATE ON relevance_artifact_terms
BEGIN SELECT RAISE(ABORT,'Vector artifact lexical terms are immutable'); END;
CREATE TRIGGER relevance_payload_dimensions BEFORE INSERT ON relevance_vector_payloads
WHEN typeof(NEW.vector_data)<>'blob' OR NOT EXISTS (
    SELECT 1 FROM relevance_vector_artifacts a JOIN relevance_vector_spaces s ON s.space_digest=a.space_digest
    WHERE a.artifact_digest=NEW.artifact_digest AND length(NEW.vector_data)=s.dimensions*4)
BEGIN SELECT RAISE(ABORT,'Vector dimensions differ'); END;
CREATE TRIGGER relevance_inheritance_immutable BEFORE UPDATE ON relevance_base_inheritances
BEGIN SELECT RAISE(ABORT,'Vector base inheritance is immutable'); END;
CREATE TRIGGER relevance_inheritance_retained BEFORE DELETE ON relevance_base_inheritances
BEGIN SELECT RAISE(ABORT,'Vector base inheritance is retained'); END;
CREATE TRIGGER relevance_batch_completion_immutable BEFORE UPDATE ON relevance_vector_batch_completions
BEGIN SELECT RAISE(ABORT,'Vector batch completion is immutable'); END;
CREATE TRIGGER relevance_batch_completion_retained BEFORE DELETE ON relevance_vector_batch_completions
BEGIN SELECT RAISE(ABORT,'Vector batch completion is retained'); END;

CREATE TRIGGER relevance_artifact_source_guard BEFORE INSERT ON relevance_vector_artifacts
WHEN NOT ((NEW.source_kind='message' AND NEW.source_id=NEW.version_id AND EXISTS (
    SELECT 1 FROM relevance_vector_message_versions v WHERE v.message_id=NEW.version_id
    AND v.content_object_id=NEW.content_object_id)) OR (NEW.source_kind='record' AND EXISTS (
    SELECT 1 FROM relevance_vector_record_versions v WHERE v.version_id=NEW.version_id
    AND v.record_id=NEW.source_id AND v.content_object_id=NEW.content_object_id)))
BEGIN SELECT RAISE(ABORT,'Vector artifact source binding differs'); END;
CREATE TRIGGER relevance_change_scope_insert BEFORE INSERT ON relevance_vector_changes
WHEN NEW.artifact_digest IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM relevance_artifact_generations g JOIN relevance_vector_artifacts a
    ON a.scope_digest=g.scope_digest WHERE g.job_id=NEW.job_id AND a.artifact_digest=NEW.artifact_digest)
BEGIN SELECT RAISE(ABORT,'Vector change scope differs'); END;
CREATE TRIGGER relevance_change_scope_update BEFORE UPDATE ON relevance_vector_changes
WHEN NEW.artifact_digest IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM relevance_artifact_generations g JOIN relevance_vector_artifacts a
    ON a.scope_digest=g.scope_digest WHERE g.job_id=NEW.job_id AND a.artifact_digest=NEW.artifact_digest)
BEGIN SELECT RAISE(ABORT,'Vector change scope differs'); END;
CREATE TRIGGER relevance_membership_scope BEFORE INSERT ON relevance_vector_memberships
WHEN NOT EXISTS (SELECT 1 FROM relevance_artifact_generations g JOIN relevance_vector_artifacts a
    ON a.scope_digest=g.scope_digest WHERE g.job_id=NEW.lineage_id AND a.artifact_digest=NEW.artifact_digest)
BEGIN SELECT RAISE(ABORT,'Vector membership scope differs'); END;
