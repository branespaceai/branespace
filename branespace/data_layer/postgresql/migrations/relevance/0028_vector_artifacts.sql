-- Unreleased v1 representation: require a fresh vector projection, not a legacy importer.
CREATE TABLE vector_contract_cutover_guard (empty BIGINT NOT NULL CHECK(empty=0));
INSERT INTO vector_contract_cutover_guard SELECT COUNT(*) FROM relevance_message_vectors;
INSERT INTO vector_contract_cutover_guard SELECT COUNT(*) FROM relevance_record_vectors;
INSERT INTO vector_contract_cutover_guard SELECT COUNT(*) FROM relevance_projection_generations;
INSERT INTO vector_contract_cutover_guard SELECT COUNT(*) FROM relevance_native_vector_layouts;
DROP TABLE vector_contract_cutover_guard;
DROP TABLE relevance_message_lexical_terms;
DROP TABLE relevance_record_lexical_terms;
DROP TABLE relevance_message_vectors;
DROP TABLE relevance_record_vectors;

CREATE TABLE relevance_artifact_scopes (
    scope_digest TEXT COLLATE "C" PRIMARY KEY,
    maintenance_route_digest TEXT COLLATE "C" NOT NULL,
    projection_space_digest TEXT COLLATE "C" NOT NULL,
    UNIQUE(maintenance_route_digest,projection_space_digest)
);
CREATE TABLE relevance_artifact_generations (
    job_id TEXT COLLATE "C" PRIMARY KEY REFERENCES relevance_host_projection_coordination(job_id),
    scope_digest TEXT COLLATE "C" NOT NULL REFERENCES relevance_artifact_scopes(scope_digest),
    lineage_id TEXT COLLATE "C" NOT NULL REFERENCES relevance_host_projection_coordination(job_id),
    epoch BIGINT NOT NULL CHECK(epoch>0),
    base_job_id TEXT COLLATE "C" REFERENCES relevance_artifact_generations(job_id),
    base_epoch BIGINT,
    published_epoch BIGINT,
    member_count BIGINT NOT NULL CHECK(member_count>=0),
    retired BIGINT NOT NULL DEFAULT 0 CHECK(retired IN(0,1)),
    UNIQUE(lineage_id,epoch),
    CHECK(base_epoch IS NULL OR base_job_id IS NOT NULL),
    CHECK(published_epoch IS NULL OR published_epoch=epoch)
);
CREATE TABLE relevance_base_inheritances (
    job_id TEXT COLLATE "C" PRIMARY KEY REFERENCES relevance_artifact_generations(job_id),
    operation_id TEXT COLLATE "C" NOT NULL,
    operation_digest TEXT COLLATE "C" NOT NULL,
    base_generation_digest TEXT COLLATE "C" NOT NULL,
    inherited_count BIGINT NOT NULL CHECK(inherited_count>=0),
    FOREIGN KEY(job_id,operation_id) REFERENCES relevance_projection_operation_journal(job_id,operation_id)
);
-- These rows are immutable, content-free lineage; source deletion still erases payloads below.
CREATE TABLE relevance_vector_artifacts (
    artifact_digest TEXT COLLATE "C" PRIMARY KEY,
    scope_digest TEXT COLLATE "C" NOT NULL REFERENCES relevance_artifact_scopes(scope_digest),
    source_kind TEXT COLLATE "C" NOT NULL CHECK(source_kind IN('message','record')),
    source_id TEXT COLLATE "C" NOT NULL,
    version_id TEXT COLLATE "C" NOT NULL,
    facet_digest TEXT COLLATE "C" NOT NULL REFERENCES relevance_vector_facets(facet_digest),
    content_object_id TEXT COLLATE "C" NOT NULL,
    space_digest TEXT COLLATE "C" NOT NULL REFERENCES relevance_vector_spaces(space_digest),
    UNIQUE(artifact_digest,version_id,content_object_id),
    UNIQUE(artifact_digest,scope_digest),
    UNIQUE(artifact_digest,source_id,facet_digest)
);
CREATE INDEX relevance_artifact_source ON relevance_vector_artifacts(scope_digest,source_id,facet_digest);
CREATE TABLE relevance_vector_payloads (
    artifact_digest TEXT COLLATE "C" PRIMARY KEY,
    version_id TEXT COLLATE "C" NOT NULL,
    content_object_id TEXT COLLATE "C" NOT NULL,
    vector_data BYTEA NOT NULL,
    UNIQUE(artifact_digest,version_id),
    FOREIGN KEY(artifact_digest,version_id,content_object_id)
        REFERENCES relevance_vector_artifacts(artifact_digest,version_id,content_object_id),
    FOREIGN KEY(version_id,content_object_id)
        REFERENCES structured_content_references(brane_id,object_id) ON DELETE CASCADE
);
CREATE TABLE relevance_artifact_terms (
    artifact_digest TEXT COLLATE "C" NOT NULL REFERENCES relevance_vector_payloads(artifact_digest) ON DELETE CASCADE,
    token TEXT COLLATE "C" NOT NULL,
    term_count BIGINT NOT NULL CHECK(term_count BETWEEN 1 AND 32768),
    PRIMARY KEY(artifact_digest,token),
    CHECK(length(token)=26 AND token ~ '^[ub]:[0-9a-f]{24}$')
);
CREATE TABLE relevance_vector_memberships (
    lineage_id TEXT COLLATE "C" NOT NULL REFERENCES relevance_host_projection_coordination(job_id),
    source_id TEXT COLLATE "C" NOT NULL,
    facet_digest TEXT COLLATE "C" NOT NULL REFERENCES relevance_vector_facets(facet_digest),
    start_epoch BIGINT NOT NULL CHECK(start_epoch>0),
    finish_epoch BIGINT CHECK(finish_epoch>start_epoch),
    artifact_digest TEXT COLLATE "C" NOT NULL REFERENCES relevance_vector_artifacts(artifact_digest),
    PRIMARY KEY(lineage_id,source_id,facet_digest,start_epoch),
    FOREIGN KEY(artifact_digest,source_id,facet_digest)
        REFERENCES relevance_vector_artifacts(artifact_digest,source_id,facet_digest)
);
CREATE UNIQUE INDEX relevance_membership_open
ON relevance_vector_memberships(lineage_id,source_id,facet_digest) WHERE finish_epoch IS NULL;
CREATE INDEX relevance_membership_artifact ON relevance_vector_memberships(artifact_digest);
CREATE TABLE relevance_vector_changes (
    job_id TEXT COLLATE "C" NOT NULL REFERENCES relevance_artifact_generations(job_id),
    source_id TEXT COLLATE "C" NOT NULL,
    facet_digest TEXT COLLATE "C" NOT NULL REFERENCES relevance_vector_facets(facet_digest),
    artifact_digest TEXT COLLATE "C" REFERENCES relevance_vector_artifacts(artifact_digest),
    operation_id TEXT COLLATE "C" NOT NULL,
    PRIMARY KEY(job_id,source_id,facet_digest),
    FOREIGN KEY(artifact_digest,source_id,facet_digest)
        REFERENCES relevance_vector_artifacts(artifact_digest,source_id,facet_digest)
);
CREATE INDEX relevance_changes_artifact ON relevance_vector_changes(artifact_digest,job_id);
CREATE TABLE relevance_vector_batch_completions (
    job_id TEXT COLLATE "C" NOT NULL,
    operation_id TEXT COLLATE "C" NOT NULL,
    input_digest TEXT COLLATE "C" NOT NULL,
    PRIMARY KEY(job_id,operation_id),
    FOREIGN KEY(job_id,operation_id) REFERENCES relevance_projection_operation_journal(job_id,operation_id)
);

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
FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();
CREATE TRIGGER relevance_payload_immutable BEFORE UPDATE ON relevance_vector_payloads
FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();
CREATE TRIGGER relevance_artifact_term_immutable BEFORE UPDATE ON relevance_artifact_terms
FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();
CREATE TRIGGER relevance_inheritance_immutable BEFORE UPDATE OR DELETE ON relevance_base_inheritances
FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();
CREATE TRIGGER relevance_batch_completion_immutable BEFORE UPDATE OR DELETE ON relevance_vector_batch_completions
FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();
CREATE FUNCTION relevance_artifact_dimensions() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM relevance_vector_artifacts a
        JOIN relevance_vector_spaces s ON s.space_digest=a.space_digest
        WHERE a.artifact_digest=NEW.artifact_digest AND octet_length(NEW.vector_data)=s.dimensions*4
    ) THEN RAISE EXCEPTION 'Vector dimensions differ'; END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER relevance_payload_dimensions BEFORE INSERT ON relevance_vector_payloads
FOR EACH ROW EXECUTE FUNCTION relevance_artifact_dimensions();

-- Physical origins retain operator-only DDL authority; logical binding is ordinary DML.
CREATE TABLE relevance_native_vector_slots (
    scope_digest TEXT COLLATE "C" NOT NULL REFERENCES relevance_artifact_scopes(scope_digest),
    slot SMALLINT NOT NULL CHECK(slot IN(0,1)),
    origin_job_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES relevance_native_vector_layouts(job_id),
    PRIMARY KEY(scope_digest,slot)
);
CREATE TABLE relevance_native_vector_slot_state (
    scope_digest TEXT COLLATE "C" NOT NULL,
    slot SMALLINT NOT NULL,
    current_job_id TEXT COLLATE "C" NOT NULL REFERENCES relevance_host_projection_coordination(job_id),
    serving_revision BIGINT NOT NULL CHECK(serving_revision>0),
    lineage_id TEXT COLLATE "C" NOT NULL REFERENCES relevance_host_projection_coordination(job_id),
    applied_epoch BIGINT NOT NULL CHECK(applied_epoch>=0),
    ready BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY(scope_digest,slot),
    UNIQUE(scope_digest,slot,serving_revision,current_job_id),
    FOREIGN KEY(scope_digest,slot) REFERENCES relevance_native_vector_slots(scope_digest,slot)
);
CREATE TABLE relevance_native_vector_bindings (
    job_id TEXT COLLATE "C" PRIMARY KEY REFERENCES relevance_host_projection_coordination(job_id),
    scope_digest TEXT COLLATE "C" NOT NULL,
    slot SMALLINT NOT NULL,
    serving_revision BIGINT NOT NULL CHECK(serving_revision>0),
    FOREIGN KEY(scope_digest,slot) REFERENCES relevance_native_vector_slots(scope_digest,slot)
);
CREATE TRIGGER relevance_slot_origin_immutable BEFORE UPDATE OR DELETE ON relevance_native_vector_slots
FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();
CREATE TRIGGER relevance_slot_binding_immutable BEFORE UPDATE OR DELETE ON relevance_native_vector_bindings
FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();

CREATE FUNCTION relevance_artifact_source_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT ((NEW.source_kind='message' AND NEW.source_id=NEW.version_id AND EXISTS (
        SELECT 1 FROM relevance_vector_message_versions v WHERE v.message_id=NEW.version_id
        AND v.content_object_id=NEW.content_object_id)) OR (NEW.source_kind='record' AND EXISTS (
        SELECT 1 FROM relevance_vector_record_versions v WHERE v.version_id=NEW.version_id
        AND v.record_id=NEW.source_id AND v.content_object_id=NEW.content_object_id))) THEN
        RAISE EXCEPTION 'Vector artifact source binding differs';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER relevance_artifact_source_guard BEFORE INSERT ON relevance_vector_artifacts
FOR EACH ROW EXECUTE FUNCTION relevance_artifact_source_guard();
CREATE FUNCTION relevance_change_scope_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.artifact_digest IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM relevance_artifact_generations g JOIN relevance_vector_artifacts a
        ON a.scope_digest=g.scope_digest WHERE g.job_id=NEW.job_id
        AND a.artifact_digest=NEW.artifact_digest
    ) THEN RAISE EXCEPTION 'Vector change scope differs'; END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER relevance_change_scope_guard BEFORE INSERT OR UPDATE ON relevance_vector_changes
FOR EACH ROW EXECUTE FUNCTION relevance_change_scope_guard();
CREATE FUNCTION relevance_membership_scope_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM relevance_artifact_generations g JOIN relevance_vector_artifacts a
        ON a.scope_digest=g.scope_digest WHERE g.job_id=NEW.lineage_id
        AND a.artifact_digest=NEW.artifact_digest
    ) THEN RAISE EXCEPTION 'Vector membership scope differs'; END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER relevance_membership_scope_guard BEFORE INSERT ON relevance_vector_memberships
FOR EACH ROW EXECUTE FUNCTION relevance_membership_scope_guard();

CREATE TABLE relevance_native_binding_retirements (
    job_id TEXT COLLATE "C" PRIMARY KEY REFERENCES relevance_native_vector_bindings(job_id),
    request_digest TEXT COLLATE "C" NOT NULL,
    completion_event_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES events(id)
);
CREATE TRIGGER relevance_native_binding_retirement_immutable BEFORE UPDATE OR DELETE
ON relevance_native_binding_retirements FOR EACH ROW EXECUTE FUNCTION relevance_vector_no_update();
