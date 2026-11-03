-- Rebuildable dependency heads. Canonical identity and grant events remain truth.
CREATE TABLE local_identity_fact_state (
    singleton INTEGER PRIMARY KEY CHECK (typeof(singleton)='integer' AND singleton=1),
    revision INTEGER NOT NULL CHECK (typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775807)
);
INSERT INTO local_identity_fact_state VALUES (1,0);
CREATE TABLE scoped_grant_invalid_state (
    singleton INTEGER PRIMARY KEY CHECK (typeof(singleton)='integer' AND singleton=1),
    revision INTEGER NOT NULL CHECK (typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775807)
);
INSERT INTO scoped_grant_invalid_state VALUES (1,0);
CREATE TABLE scoped_grant_fact_state (
    caller_plugin_id TEXT COLLATE BINARY NOT NULL CHECK (typeof(caller_plugin_id)='text'),
    capability_name TEXT COLLATE BINARY NOT NULL CHECK (typeof(capability_name)='text'),
    risk_class TEXT COLLATE BINARY NOT NULL CHECK (typeof(risk_class)='text'),
    authority_scope_schema_id TEXT COLLATE BINARY NOT NULL CHECK (typeof(authority_scope_schema_id)='text'),
    authority_scope_digest TEXT COLLATE BINARY NOT NULL CHECK (typeof(authority_scope_digest)='text'),
    revision INTEGER NOT NULL CHECK (typeof(revision)='integer' AND revision BETWEEN 0 AND 9223372036854775807),
    PRIMARY KEY (caller_plugin_id, capability_name, risk_class, authority_scope_schema_id, authority_scope_digest)
);
INSERT INTO scoped_grant_fact_state
SELECT caller_plugin_id, capability_name, risk_class, authority_scope_schema_id, authority_scope_digest,0 FROM scoped_permission_grants
UNION
SELECT json_extract(e.payload_json, '$.caller_plugin_id'), json_extract(e.payload_json, '$.capability_name'), json_extract(e.payload_json, '$.risk_class'), json_extract(e.payload_json, '$.authority_scope_schema_id'), json_extract(e.payload_json, '$.authority_scope_digest'),0 FROM events e
WHERE e.event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') AND json_type(e.payload_json)='object' AND (SELECT COUNT(*)=5 AND COUNT(DISTINCT key)=5 AND MIN(type='text')=1 FROM json_each(e.payload_json) WHERE key IN ('caller_plugin_id','capability_name','risk_class','authority_scope_schema_id','authority_scope_digest'));

CREATE TRIGGER identity_fact_binding_insert BEFORE INSERT ON local_identity_bindings
BEGIN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT, 'fact revision state is unavailable') END;
END;

CREATE TRIGGER identity_fact_binding_update BEFORE UPDATE ON local_identity_bindings
BEGIN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT, 'fact revision state is unavailable') END;
END;

CREATE TRIGGER identity_fact_binding_delete BEFORE DELETE ON local_identity_bindings
BEGIN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT, 'fact revision state is unavailable') END;
END;

CREATE TRIGGER identity_fact_brane_insert BEFORE INSERT ON branes
WHEN EXISTS (SELECT 1 FROM local_identity_bindings b WHERE NEW.id IN (b.principal_id,b.private_space_id))
BEGIN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT, 'fact revision state is unavailable') END;
END;

CREATE TRIGGER identity_fact_brane_update BEFORE UPDATE ON branes
WHEN EXISTS (SELECT 1 FROM local_identity_bindings b WHERE OLD.id IN (b.principal_id,b.private_space_id)) OR EXISTS (SELECT 1 FROM local_identity_bindings b WHERE NEW.id IN (b.principal_id,b.private_space_id))
BEGIN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT, 'fact revision state is unavailable') END;
END;

CREATE TRIGGER identity_fact_brane_delete BEFORE DELETE ON branes
WHEN EXISTS (SELECT 1 FROM local_identity_bindings b WHERE OLD.id IN (b.principal_id,b.private_space_id))
BEGIN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT, 'fact revision state is unavailable') END;
END;

CREATE TRIGGER identity_fact_relation_insert BEFORE INSERT ON relations
WHEN EXISTS (SELECT 1 FROM local_identity_bindings b WHERE
        NEW.id=b.ownership_relation_id OR (NEW.relation_type='kernel.identity.owns_private_space.v1' AND EXISTS (
            SELECT 1 FROM relation_participants p WHERE p.relation_id=NEW.id
            AND p.position=2 AND p.role='space' AND p.target_type='brane'
            AND p.target_id=b.private_space_id)))
BEGIN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT, 'fact revision state is unavailable') END;
END;

CREATE TRIGGER identity_fact_relation_update BEFORE UPDATE ON relations
WHEN EXISTS (SELECT 1 FROM local_identity_bindings b WHERE
        OLD.id=b.ownership_relation_id OR (OLD.relation_type='kernel.identity.owns_private_space.v1' AND EXISTS (
            SELECT 1 FROM relation_participants p WHERE p.relation_id=OLD.id
            AND p.position=2 AND p.role='space' AND p.target_type='brane'
            AND p.target_id=b.private_space_id))) OR EXISTS (SELECT 1 FROM local_identity_bindings b WHERE
        NEW.id=b.ownership_relation_id OR (NEW.relation_type='kernel.identity.owns_private_space.v1' AND EXISTS (
            SELECT 1 FROM relation_participants p WHERE p.relation_id=NEW.id
            AND p.position=2 AND p.role='space' AND p.target_type='brane'
            AND p.target_id=b.private_space_id)))
BEGIN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT, 'fact revision state is unavailable') END;
END;

CREATE TRIGGER identity_fact_relation_delete BEFORE DELETE ON relations
WHEN EXISTS (SELECT 1 FROM local_identity_bindings b WHERE
        OLD.id=b.ownership_relation_id OR (OLD.relation_type='kernel.identity.owns_private_space.v1' AND EXISTS (
            SELECT 1 FROM relation_participants p WHERE p.relation_id=OLD.id
            AND p.position=2 AND p.role='space' AND p.target_type='brane'
            AND p.target_id=b.private_space_id)))
BEGIN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT, 'fact revision state is unavailable') END;
END;

CREATE TRIGGER identity_fact_participant_insert BEFORE INSERT ON relation_participants
WHEN EXISTS (SELECT 1 FROM local_identity_bindings b WHERE
        NEW.relation_id=b.ownership_relation_id OR EXISTS (
            SELECT 1 FROM relations r WHERE r.id=NEW.relation_id
            AND r.relation_type='kernel.identity.owns_private_space.v1' AND (
                (NEW.position=2 AND NEW.role='space' AND NEW.target_type='brane'
                    AND NEW.target_id=b.private_space_id)
                OR EXISTS (SELECT 1 FROM relation_participants p WHERE p.relation_id=r.id
                    AND p.position=2 AND p.role='space' AND p.target_type='brane'
                    AND p.target_id=b.private_space_id))))
BEGIN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT, 'fact revision state is unavailable') END;
END;

CREATE TRIGGER identity_fact_participant_update BEFORE UPDATE ON relation_participants
WHEN EXISTS (SELECT 1 FROM local_identity_bindings b WHERE
        OLD.relation_id=b.ownership_relation_id OR EXISTS (
            SELECT 1 FROM relations r WHERE r.id=OLD.relation_id
            AND r.relation_type='kernel.identity.owns_private_space.v1' AND (
                (OLD.position=2 AND OLD.role='space' AND OLD.target_type='brane'
                    AND OLD.target_id=b.private_space_id)
                OR EXISTS (SELECT 1 FROM relation_participants p WHERE p.relation_id=r.id
                    AND p.position=2 AND p.role='space' AND p.target_type='brane'
                    AND p.target_id=b.private_space_id)))) OR EXISTS (SELECT 1 FROM local_identity_bindings b WHERE
        NEW.relation_id=b.ownership_relation_id OR EXISTS (
            SELECT 1 FROM relations r WHERE r.id=NEW.relation_id
            AND r.relation_type='kernel.identity.owns_private_space.v1' AND (
                (NEW.position=2 AND NEW.role='space' AND NEW.target_type='brane'
                    AND NEW.target_id=b.private_space_id)
                OR EXISTS (SELECT 1 FROM relation_participants p WHERE p.relation_id=r.id
                    AND p.position=2 AND p.role='space' AND p.target_type='brane'
                    AND p.target_id=b.private_space_id))))
BEGIN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT, 'fact revision state is unavailable') END;
END;

CREATE TRIGGER identity_fact_participant_delete BEFORE DELETE ON relation_participants
WHEN EXISTS (SELECT 1 FROM local_identity_bindings b WHERE
        OLD.relation_id=b.ownership_relation_id OR EXISTS (
            SELECT 1 FROM relations r WHERE r.id=OLD.relation_id
            AND r.relation_type='kernel.identity.owns_private_space.v1' AND (
                (OLD.position=2 AND OLD.role='space' AND OLD.target_type='brane'
                    AND OLD.target_id=b.private_space_id)
                OR EXISTS (SELECT 1 FROM relation_participants p WHERE p.relation_id=r.id
                    AND p.position=2 AND p.role='space' AND p.target_type='brane'
                    AND p.target_id=b.private_space_id))))
BEGIN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT, 'fact revision state is unavailable') END;
END;

CREATE TRIGGER identity_fact_event_insert BEFORE INSERT ON events
WHEN NEW.event_type='kernel.identity.local_initialized.v1'
BEGIN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT, 'fact revision state is unavailable') END;
END;

CREATE TRIGGER scoped_grant_fact_insert BEFORE INSERT ON scoped_permission_grants
BEGIN
    SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM scoped_grant_invalid_state WHERE singleton=1) THEN RAISE(ABORT, 'grant invalid-selector state is unavailable') END;
    SELECT CASE WHEN (1) AND NOT EXISTS (
        SELECT 1 FROM scoped_grant_fact_state h WHERE h.caller_plugin_id = NEW.caller_plugin_id AND h.capability_name = NEW.capability_name AND h.risk_class = NEW.risk_class AND h.authority_scope_schema_id = NEW.authority_scope_schema_id AND h.authority_scope_digest = NEW.authority_scope_digest)
        AND EXISTS (SELECT 1 FROM events e WHERE e.event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') AND json_extract(e.payload_json, '$.caller_plugin_id')=NEW.caller_plugin_id AND json_extract(e.payload_json, '$.capability_name')=NEW.capability_name AND json_extract(e.payload_json, '$.risk_class')=NEW.risk_class AND json_extract(e.payload_json, '$.authority_scope_schema_id')=NEW.authority_scope_schema_id AND json_extract(e.payload_json, '$.authority_scope_digest')=NEW.authority_scope_digest) THEN RAISE(ABORT, 'grant fact revision state is unavailable') END;
    INSERT INTO scoped_grant_fact_state (caller_plugin_id, capability_name, risk_class, authority_scope_schema_id, authority_scope_digest,revision)
    SELECT NEW.caller_plugin_id, NEW.capability_name, NEW.risk_class, NEW.authority_scope_schema_id, NEW.authority_scope_digest,1 WHERE 1
    ON CONFLICT (caller_plugin_id, capability_name, risk_class, authority_scope_schema_id, authority_scope_digest) DO UPDATE SET revision=revision+1;
END;

CREATE TRIGGER scoped_grant_fact_update BEFORE UPDATE ON scoped_permission_grants
BEGIN
    SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM scoped_grant_invalid_state WHERE singleton=1) THEN RAISE(ABORT, 'grant invalid-selector state is unavailable') END;
    UPDATE scoped_grant_fact_state SET revision=revision+1
    WHERE scoped_grant_fact_state.caller_plugin_id = OLD.caller_plugin_id AND scoped_grant_fact_state.capability_name = OLD.capability_name AND scoped_grant_fact_state.risk_class = OLD.risk_class AND scoped_grant_fact_state.authority_scope_schema_id = OLD.authority_scope_schema_id AND scoped_grant_fact_state.authority_scope_digest = OLD.authority_scope_digest;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT, 'grant fact revision state is unavailable') END;
    SELECT CASE WHEN (OLD.caller_plugin_id IS NOT NEW.caller_plugin_id OR OLD.capability_name IS NOT NEW.capability_name OR OLD.risk_class IS NOT NEW.risk_class OR OLD.authority_scope_schema_id IS NOT NEW.authority_scope_schema_id OR OLD.authority_scope_digest IS NOT NEW.authority_scope_digest) AND NOT EXISTS (
        SELECT 1 FROM scoped_grant_fact_state h WHERE h.caller_plugin_id = NEW.caller_plugin_id AND h.capability_name = NEW.capability_name AND h.risk_class = NEW.risk_class AND h.authority_scope_schema_id = NEW.authority_scope_schema_id AND h.authority_scope_digest = NEW.authority_scope_digest)
        AND EXISTS (SELECT 1 FROM events e WHERE e.event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') AND json_extract(e.payload_json, '$.caller_plugin_id')=NEW.caller_plugin_id AND json_extract(e.payload_json, '$.capability_name')=NEW.capability_name AND json_extract(e.payload_json, '$.risk_class')=NEW.risk_class AND json_extract(e.payload_json, '$.authority_scope_schema_id')=NEW.authority_scope_schema_id AND json_extract(e.payload_json, '$.authority_scope_digest')=NEW.authority_scope_digest) THEN RAISE(ABORT, 'grant fact revision state is unavailable') END;
    INSERT INTO scoped_grant_fact_state (caller_plugin_id, capability_name, risk_class, authority_scope_schema_id, authority_scope_digest,revision)
    SELECT NEW.caller_plugin_id, NEW.capability_name, NEW.risk_class, NEW.authority_scope_schema_id, NEW.authority_scope_digest,1 WHERE OLD.caller_plugin_id IS NOT NEW.caller_plugin_id OR OLD.capability_name IS NOT NEW.capability_name OR OLD.risk_class IS NOT NEW.risk_class OR OLD.authority_scope_schema_id IS NOT NEW.authority_scope_schema_id OR OLD.authority_scope_digest IS NOT NEW.authority_scope_digest
    ON CONFLICT (caller_plugin_id, capability_name, risk_class, authority_scope_schema_id, authority_scope_digest) DO UPDATE SET revision=revision+1;
END;

CREATE TRIGGER scoped_grant_fact_delete BEFORE DELETE ON scoped_permission_grants
BEGIN
    SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM scoped_grant_invalid_state WHERE singleton=1) THEN RAISE(ABORT, 'grant invalid-selector state is unavailable') END;
    UPDATE scoped_grant_fact_state SET revision=revision+1
    WHERE scoped_grant_fact_state.caller_plugin_id = OLD.caller_plugin_id AND scoped_grant_fact_state.capability_name = OLD.capability_name AND scoped_grant_fact_state.risk_class = OLD.risk_class AND scoped_grant_fact_state.authority_scope_schema_id = OLD.authority_scope_schema_id AND scoped_grant_fact_state.authority_scope_digest = OLD.authority_scope_digest;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT, 'grant fact revision state is unavailable') END;
END;

CREATE TRIGGER scoped_grant_fact_event_insert BEFORE INSERT ON events
WHEN NEW.event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') AND COALESCE(json_type(NEW.payload_json)='object' AND (SELECT COUNT(*)=5 AND COUNT(DISTINCT key)=5 AND MIN(type='text')=1 FROM json_each(NEW.payload_json) WHERE key IN ('caller_plugin_id','capability_name','risk_class','authority_scope_schema_id','authority_scope_digest')),0)
BEGIN
    SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM scoped_grant_invalid_state WHERE singleton=1) THEN RAISE(ABORT, 'grant invalid-selector state is unavailable') END;
    SELECT CASE WHEN (1) AND NOT EXISTS (
        SELECT 1 FROM scoped_grant_fact_state h WHERE h.caller_plugin_id = json_extract(NEW.payload_json, '$.caller_plugin_id') AND h.capability_name = json_extract(NEW.payload_json, '$.capability_name') AND h.risk_class = json_extract(NEW.payload_json, '$.risk_class') AND h.authority_scope_schema_id = json_extract(NEW.payload_json, '$.authority_scope_schema_id') AND h.authority_scope_digest = json_extract(NEW.payload_json, '$.authority_scope_digest'))
        AND (EXISTS (SELECT 1 FROM events e WHERE e.event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') AND json_extract(e.payload_json, '$.caller_plugin_id')=json_extract(NEW.payload_json, '$.caller_plugin_id') AND json_extract(e.payload_json, '$.capability_name')=json_extract(NEW.payload_json, '$.capability_name') AND json_extract(e.payload_json, '$.risk_class')=json_extract(NEW.payload_json, '$.risk_class') AND json_extract(e.payload_json, '$.authority_scope_schema_id')=json_extract(NEW.payload_json, '$.authority_scope_schema_id') AND json_extract(e.payload_json, '$.authority_scope_digest')=json_extract(NEW.payload_json, '$.authority_scope_digest')) OR EXISTS (SELECT 1 FROM scoped_permission_grants g WHERE g.caller_plugin_id = json_extract(NEW.payload_json, '$.caller_plugin_id') AND g.capability_name = json_extract(NEW.payload_json, '$.capability_name') AND g.risk_class = json_extract(NEW.payload_json, '$.risk_class') AND g.authority_scope_schema_id = json_extract(NEW.payload_json, '$.authority_scope_schema_id') AND g.authority_scope_digest = json_extract(NEW.payload_json, '$.authority_scope_digest'))) THEN RAISE(ABORT, 'grant fact revision state is unavailable') END;
    INSERT INTO scoped_grant_fact_state (caller_plugin_id, capability_name, risk_class, authority_scope_schema_id, authority_scope_digest,revision)
    SELECT json_extract(NEW.payload_json, '$.caller_plugin_id'), json_extract(NEW.payload_json, '$.capability_name'), json_extract(NEW.payload_json, '$.risk_class'), json_extract(NEW.payload_json, '$.authority_scope_schema_id'), json_extract(NEW.payload_json, '$.authority_scope_digest'),1 WHERE 1
    ON CONFLICT (caller_plugin_id, capability_name, risk_class, authority_scope_schema_id, authority_scope_digest) DO UPDATE SET revision=revision+1;
END;

CREATE TRIGGER scoped_grant_fact_invalid_insert BEFORE INSERT ON events
WHEN NEW.event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') AND NOT COALESCE(json_type(NEW.payload_json)='object' AND (SELECT COUNT(*)=5 AND COUNT(DISTINCT key)=5 AND MIN(type='text')=1 FROM json_each(NEW.payload_json) WHERE key IN ('caller_plugin_id','capability_name','risk_class','authority_scope_schema_id','authority_scope_digest')),0)
BEGIN
    UPDATE scoped_grant_invalid_state SET revision=revision+1 WHERE singleton=1;
    SELECT CASE WHEN changes()<>1 THEN RAISE(ABORT, 'fact revision state is unavailable') END;
END;
