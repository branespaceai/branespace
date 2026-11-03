-- Private transactional heads; canonical identity and permission facts remain authoritative.
CREATE TABLE local_identity_fact_state (
    singleton BIGINT NOT NULL PRIMARY KEY CHECK (singleton=1),
    revision BIGINT NOT NULL CHECK (revision>=0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO local_identity_fact_state VALUES (1,0)
/
CREATE TABLE scoped_grant_invalid_state (
    singleton BIGINT NOT NULL PRIMARY KEY CHECK (singleton=1),
    revision BIGINT NOT NULL CHECK (revision>=0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO scoped_grant_invalid_state VALUES (1,0)
/
CREATE TABLE scoped_grant_fact_state (
    coordinate_key BINARY(32) NOT NULL PRIMARY KEY,
    caller_plugin_id LONGTEXT NOT NULL,
    capability_name LONGTEXT NOT NULL,
    risk_class LONGTEXT NOT NULL,
    authority_scope_schema_id LONGTEXT NOT NULL,
    authority_scope_digest LONGTEXT NOT NULL,
    revision BIGINT NOT NULL CHECK (revision>=0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
-- JSON functions use utf8mb4_bin; explicit binary 0900 collation joins source columns exactly.
-- Full five-string coordinates use an unambiguous private length-prefixed UTF-8 key.
-- The existing grant projection's unrelated JSON hash is not reused.
INSERT INTO scoped_grant_fact_state
SELECT UNHEX(SHA2(CONCAT(OCTET_LENGTH(c.caller_plugin_id),':',c.caller_plugin_id,OCTET_LENGTH(c.capability_name),':',c.capability_name,OCTET_LENGTH(c.risk_class),':',c.risk_class,OCTET_LENGTH(c.authority_scope_schema_id),':',c.authority_scope_schema_id,OCTET_LENGTH(c.authority_scope_digest),':',c.authority_scope_digest),256)), c.caller_plugin_id, c.capability_name, c.risk_class, c.authority_scope_schema_id, c.authority_scope_digest, 0 FROM (
    SELECT caller_plugin_id, capability_name, risk_class, authority_scope_schema_id, authority_scope_digest FROM scoped_permission_grants
    UNION
    SELECT (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.caller_plugin_id')) COLLATE utf8mb4_0900_bin), (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.capability_name')) COLLATE utf8mb4_0900_bin), (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.risk_class')) COLLATE utf8mb4_0900_bin), (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin), (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.authority_scope_digest')) COLLATE utf8mb4_0900_bin) FROM events e
    WHERE e.event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.caller_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.capability_name')) COLLATE utf8mb4_0900_bin)='STRING' AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.risk_class')) COLLATE utf8mb4_0900_bin)='STRING' AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin)='STRING' AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.authority_scope_digest')) COLLATE utf8mb4_0900_bin)='STRING'
) c
/
CREATE TRIGGER identity_fact_binding_insert BEFORE INSERT ON local_identity_bindings FOR EACH ROW
BEGIN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025, MESSAGE_TEXT='Fact revision is unavailable'; END IF;
END
/
CREATE TRIGGER identity_fact_brane_insert BEFORE INSERT ON branes FOR EACH ROW
BEGIN
    IF EXISTS (SELECT 1 FROM local_identity_bindings b WHERE b.principal_id=NEW.id OR b.private_space_id=NEW.id) THEN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025, MESSAGE_TEXT='Fact revision is unavailable'; END IF;
    END IF;
END
/
CREATE TRIGGER identity_fact_relation_insert BEFORE INSERT ON relations FOR EACH ROW
BEGIN
    IF (EXISTS (SELECT 1 FROM local_identity_bindings b WHERE b.ownership_relation_id=NEW.id) OR (NEW.relation_type='kernel.identity.owns_private_space.v1' AND EXISTS (SELECT 1 FROM relation_participants p JOIN local_identity_bindings b ON b.private_space_id=p.target_id WHERE p.relation_id=NEW.id AND p.position=2 AND p.role='space' AND p.target_type='brane'))) THEN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025, MESSAGE_TEXT='Fact revision is unavailable'; END IF;
    END IF;
END
/
CREATE TRIGGER identity_fact_participant_insert BEFORE INSERT ON relation_participants FOR EACH ROW
BEGIN
    IF (EXISTS (SELECT 1 FROM local_identity_bindings b WHERE b.ownership_relation_id=NEW.relation_id) OR EXISTS (SELECT 1 FROM relations r JOIN relation_participants p ON p.relation_id=r.id JOIN local_identity_bindings b ON b.private_space_id=p.target_id WHERE r.id=NEW.relation_id AND r.relation_type='kernel.identity.owns_private_space.v1' AND p.position=2 AND p.role='space' AND p.target_type='brane') OR (NEW.position=2 AND NEW.role='space' AND NEW.target_type='brane' AND EXISTS (SELECT 1 FROM relations r JOIN local_identity_bindings b ON b.private_space_id=NEW.target_id WHERE r.id=NEW.relation_id AND r.relation_type='kernel.identity.owns_private_space.v1'))) THEN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025, MESSAGE_TEXT='Fact revision is unavailable'; END IF;
    END IF;
END
/
CREATE TRIGGER scoped_grant_fact_insert BEFORE INSERT ON scoped_permission_grants FOR EACH ROW
BEGIN
    IF NOT EXISTS (SELECT 1 FROM scoped_grant_fact_state h WHERE h.coordinate_key=UNHEX(SHA2(CONCAT(OCTET_LENGTH(NEW.caller_plugin_id),':',NEW.caller_plugin_id,OCTET_LENGTH(NEW.capability_name),':',NEW.capability_name,OCTET_LENGTH(NEW.risk_class),':',NEW.risk_class,OCTET_LENGTH(NEW.authority_scope_schema_id),':',NEW.authority_scope_schema_id,OCTET_LENGTH(NEW.authority_scope_digest),':',NEW.authority_scope_digest),256)) AND CAST(h.caller_plugin_id AS BINARY)=CAST(NEW.caller_plugin_id AS BINARY) AND CAST(h.capability_name AS BINARY)=CAST(NEW.capability_name AS BINARY) AND CAST(h.risk_class AS BINARY)=CAST(NEW.risk_class AS BINARY) AND CAST(h.authority_scope_schema_id AS BINARY)=CAST(NEW.authority_scope_schema_id AS BINARY) AND CAST(h.authority_scope_digest AS BINARY)=CAST(NEW.authority_scope_digest AS BINARY)) THEN
    IF EXISTS (SELECT 1 FROM scoped_permission_grants g WHERE CAST(g.caller_plugin_id AS BINARY)=CAST(NEW.caller_plugin_id AS BINARY) AND CAST(g.capability_name AS BINARY)=CAST(NEW.capability_name AS BINARY) AND CAST(g.risk_class AS BINARY)=CAST(NEW.risk_class AS BINARY) AND CAST(g.authority_scope_schema_id AS BINARY)=CAST(NEW.authority_scope_schema_id AS BINARY) AND CAST(g.authority_scope_digest AS BINARY)=CAST(NEW.authority_scope_digest AS BINARY)) OR EXISTS (SELECT 1 FROM events e WHERE e.event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.caller_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CAST((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.caller_plugin_id')) COLLATE utf8mb4_0900_bin) AS BINARY)=CAST(NEW.caller_plugin_id AS BINARY) AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.capability_name')) COLLATE utf8mb4_0900_bin)='STRING' AND CAST((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.capability_name')) COLLATE utf8mb4_0900_bin) AS BINARY)=CAST(NEW.capability_name AS BINARY) AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.risk_class')) COLLATE utf8mb4_0900_bin)='STRING' AND CAST((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.risk_class')) COLLATE utf8mb4_0900_bin) AS BINARY)=CAST(NEW.risk_class AS BINARY) AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CAST((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin) AS BINARY)=CAST(NEW.authority_scope_schema_id AS BINARY) AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.authority_scope_digest')) COLLATE utf8mb4_0900_bin)='STRING' AND CAST((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.authority_scope_digest')) COLLATE utf8mb4_0900_bin) AS BINARY)=CAST(NEW.authority_scope_digest AS BINARY)) THEN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025, MESSAGE_TEXT='Grant fact revision is unavailable';
    END IF;
    END IF;
    INSERT INTO scoped_grant_fact_state (coordinate_key,caller_plugin_id,capability_name,risk_class,authority_scope_schema_id,authority_scope_digest,revision)
    VALUES (UNHEX(SHA2(CONCAT(OCTET_LENGTH(NEW.caller_plugin_id),':',NEW.caller_plugin_id,OCTET_LENGTH(NEW.capability_name),':',NEW.capability_name,OCTET_LENGTH(NEW.risk_class),':',NEW.risk_class,OCTET_LENGTH(NEW.authority_scope_schema_id),':',NEW.authority_scope_schema_id,OCTET_LENGTH(NEW.authority_scope_digest),':',NEW.authority_scope_digest),256)),NEW.caller_plugin_id,NEW.capability_name,NEW.risk_class,NEW.authority_scope_schema_id,NEW.authority_scope_digest,1)
    ON DUPLICATE KEY UPDATE revision=IF(CAST(caller_plugin_id AS BINARY)=CAST(NEW.caller_plugin_id AS BINARY) AND CAST(capability_name AS BINARY)=CAST(NEW.capability_name AS BINARY) AND CAST(risk_class AS BINARY)=CAST(NEW.risk_class AS BINARY) AND CAST(authority_scope_schema_id AS BINARY)=CAST(NEW.authority_scope_schema_id AS BINARY) AND CAST(authority_scope_digest AS BINARY)=CAST(NEW.authority_scope_digest AS BINARY),revision+1,NULL);
END
/
CREATE TRIGGER identity_fact_binding_update BEFORE UPDATE ON local_identity_bindings FOR EACH ROW
BEGIN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025, MESSAGE_TEXT='Fact revision is unavailable'; END IF;
END
/
CREATE TRIGGER identity_fact_brane_update BEFORE UPDATE ON branes FOR EACH ROW
BEGIN
    IF EXISTS (SELECT 1 FROM local_identity_bindings b WHERE b.principal_id=OLD.id OR b.private_space_id=OLD.id OR b.principal_id=NEW.id OR b.private_space_id=NEW.id) THEN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025, MESSAGE_TEXT='Fact revision is unavailable'; END IF;
    END IF;
END
/
CREATE TRIGGER identity_fact_relation_update BEFORE UPDATE ON relations FOR EACH ROW
BEGIN
    IF (EXISTS (SELECT 1 FROM local_identity_bindings b WHERE b.ownership_relation_id=OLD.id) OR (OLD.relation_type='kernel.identity.owns_private_space.v1' AND EXISTS (SELECT 1 FROM relation_participants p JOIN local_identity_bindings b ON b.private_space_id=p.target_id WHERE p.relation_id=OLD.id AND p.position=2 AND p.role='space' AND p.target_type='brane'))) OR (EXISTS (SELECT 1 FROM local_identity_bindings b WHERE b.ownership_relation_id=NEW.id) OR (NEW.relation_type='kernel.identity.owns_private_space.v1' AND EXISTS (SELECT 1 FROM relation_participants p JOIN local_identity_bindings b ON b.private_space_id=p.target_id WHERE p.relation_id=NEW.id AND p.position=2 AND p.role='space' AND p.target_type='brane'))) THEN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025, MESSAGE_TEXT='Fact revision is unavailable'; END IF;
    END IF;
END
/
CREATE TRIGGER identity_fact_participant_update BEFORE UPDATE ON relation_participants FOR EACH ROW
BEGIN
    IF (EXISTS (SELECT 1 FROM local_identity_bindings b WHERE b.ownership_relation_id=OLD.relation_id) OR EXISTS (SELECT 1 FROM relations r JOIN relation_participants p ON p.relation_id=r.id JOIN local_identity_bindings b ON b.private_space_id=p.target_id WHERE r.id=OLD.relation_id AND r.relation_type='kernel.identity.owns_private_space.v1' AND p.position=2 AND p.role='space' AND p.target_type='brane') OR (OLD.position=2 AND OLD.role='space' AND OLD.target_type='brane' AND EXISTS (SELECT 1 FROM relations r JOIN local_identity_bindings b ON b.private_space_id=OLD.target_id WHERE r.id=OLD.relation_id AND r.relation_type='kernel.identity.owns_private_space.v1'))) OR (EXISTS (SELECT 1 FROM local_identity_bindings b WHERE b.ownership_relation_id=NEW.relation_id) OR EXISTS (SELECT 1 FROM relations r JOIN relation_participants p ON p.relation_id=r.id JOIN local_identity_bindings b ON b.private_space_id=p.target_id WHERE r.id=NEW.relation_id AND r.relation_type='kernel.identity.owns_private_space.v1' AND p.position=2 AND p.role='space' AND p.target_type='brane') OR (NEW.position=2 AND NEW.role='space' AND NEW.target_type='brane' AND EXISTS (SELECT 1 FROM relations r JOIN local_identity_bindings b ON b.private_space_id=NEW.target_id WHERE r.id=NEW.relation_id AND r.relation_type='kernel.identity.owns_private_space.v1'))) THEN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025, MESSAGE_TEXT='Fact revision is unavailable'; END IF;
    END IF;
END
/
CREATE TRIGGER scoped_grant_fact_update BEFORE UPDATE ON scoped_permission_grants FOR EACH ROW
BEGIN
    UPDATE scoped_grant_fact_state SET revision=revision+1 WHERE coordinate_key=UNHEX(SHA2(CONCAT(OCTET_LENGTH(OLD.caller_plugin_id),':',OLD.caller_plugin_id,OCTET_LENGTH(OLD.capability_name),':',OLD.capability_name,OCTET_LENGTH(OLD.risk_class),':',OLD.risk_class,OCTET_LENGTH(OLD.authority_scope_schema_id),':',OLD.authority_scope_schema_id,OCTET_LENGTH(OLD.authority_scope_digest),':',OLD.authority_scope_digest),256)) AND CAST(caller_plugin_id AS BINARY)=CAST(OLD.caller_plugin_id AS BINARY) AND CAST(capability_name AS BINARY)=CAST(OLD.capability_name AS BINARY) AND CAST(risk_class AS BINARY)=CAST(OLD.risk_class AS BINARY) AND CAST(authority_scope_schema_id AS BINARY)=CAST(OLD.authority_scope_schema_id AS BINARY) AND CAST(authority_scope_digest AS BINARY)=CAST(OLD.authority_scope_digest AS BINARY);
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025, MESSAGE_TEXT='Grant fact revision is unavailable'; END IF;
    IF NOT (CAST(OLD.caller_plugin_id AS BINARY)=CAST(NEW.caller_plugin_id AS BINARY) AND CAST(OLD.capability_name AS BINARY)=CAST(NEW.capability_name AS BINARY) AND CAST(OLD.risk_class AS BINARY)=CAST(NEW.risk_class AS BINARY) AND CAST(OLD.authority_scope_schema_id AS BINARY)=CAST(NEW.authority_scope_schema_id AS BINARY) AND CAST(OLD.authority_scope_digest AS BINARY)=CAST(NEW.authority_scope_digest AS BINARY)) THEN
    IF NOT EXISTS (SELECT 1 FROM scoped_grant_fact_state h WHERE h.coordinate_key=UNHEX(SHA2(CONCAT(OCTET_LENGTH(NEW.caller_plugin_id),':',NEW.caller_plugin_id,OCTET_LENGTH(NEW.capability_name),':',NEW.capability_name,OCTET_LENGTH(NEW.risk_class),':',NEW.risk_class,OCTET_LENGTH(NEW.authority_scope_schema_id),':',NEW.authority_scope_schema_id,OCTET_LENGTH(NEW.authority_scope_digest),':',NEW.authority_scope_digest),256)) AND CAST(h.caller_plugin_id AS BINARY)=CAST(NEW.caller_plugin_id AS BINARY) AND CAST(h.capability_name AS BINARY)=CAST(NEW.capability_name AS BINARY) AND CAST(h.risk_class AS BINARY)=CAST(NEW.risk_class AS BINARY) AND CAST(h.authority_scope_schema_id AS BINARY)=CAST(NEW.authority_scope_schema_id AS BINARY) AND CAST(h.authority_scope_digest AS BINARY)=CAST(NEW.authority_scope_digest AS BINARY)) THEN
    IF EXISTS (SELECT 1 FROM scoped_permission_grants g WHERE CAST(g.caller_plugin_id AS BINARY)=CAST(NEW.caller_plugin_id AS BINARY) AND CAST(g.capability_name AS BINARY)=CAST(NEW.capability_name AS BINARY) AND CAST(g.risk_class AS BINARY)=CAST(NEW.risk_class AS BINARY) AND CAST(g.authority_scope_schema_id AS BINARY)=CAST(NEW.authority_scope_schema_id AS BINARY) AND CAST(g.authority_scope_digest AS BINARY)=CAST(NEW.authority_scope_digest AS BINARY)) OR EXISTS (SELECT 1 FROM events e WHERE e.event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.caller_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CAST((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.caller_plugin_id')) COLLATE utf8mb4_0900_bin) AS BINARY)=CAST(NEW.caller_plugin_id AS BINARY) AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.capability_name')) COLLATE utf8mb4_0900_bin)='STRING' AND CAST((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.capability_name')) COLLATE utf8mb4_0900_bin) AS BINARY)=CAST(NEW.capability_name AS BINARY) AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.risk_class')) COLLATE utf8mb4_0900_bin)='STRING' AND CAST((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.risk_class')) COLLATE utf8mb4_0900_bin) AS BINARY)=CAST(NEW.risk_class AS BINARY) AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CAST((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin) AS BINARY)=CAST(NEW.authority_scope_schema_id AS BINARY) AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.authority_scope_digest')) COLLATE utf8mb4_0900_bin)='STRING' AND CAST((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.authority_scope_digest')) COLLATE utf8mb4_0900_bin) AS BINARY)=CAST(NEW.authority_scope_digest AS BINARY)) THEN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025, MESSAGE_TEXT='Grant fact revision is unavailable';
    END IF;
    END IF;
    INSERT INTO scoped_grant_fact_state (coordinate_key,caller_plugin_id,capability_name,risk_class,authority_scope_schema_id,authority_scope_digest,revision)
    VALUES (UNHEX(SHA2(CONCAT(OCTET_LENGTH(NEW.caller_plugin_id),':',NEW.caller_plugin_id,OCTET_LENGTH(NEW.capability_name),':',NEW.capability_name,OCTET_LENGTH(NEW.risk_class),':',NEW.risk_class,OCTET_LENGTH(NEW.authority_scope_schema_id),':',NEW.authority_scope_schema_id,OCTET_LENGTH(NEW.authority_scope_digest),':',NEW.authority_scope_digest),256)),NEW.caller_plugin_id,NEW.capability_name,NEW.risk_class,NEW.authority_scope_schema_id,NEW.authority_scope_digest,1)
    ON DUPLICATE KEY UPDATE revision=IF(CAST(caller_plugin_id AS BINARY)=CAST(NEW.caller_plugin_id AS BINARY) AND CAST(capability_name AS BINARY)=CAST(NEW.capability_name AS BINARY) AND CAST(risk_class AS BINARY)=CAST(NEW.risk_class AS BINARY) AND CAST(authority_scope_schema_id AS BINARY)=CAST(NEW.authority_scope_schema_id AS BINARY) AND CAST(authority_scope_digest AS BINARY)=CAST(NEW.authority_scope_digest AS BINARY),revision+1,NULL);
    END IF;
END
/
CREATE TRIGGER identity_fact_binding_delete BEFORE DELETE ON local_identity_bindings FOR EACH ROW
BEGIN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025, MESSAGE_TEXT='Fact revision is unavailable'; END IF;
END
/
CREATE TRIGGER identity_fact_brane_delete BEFORE DELETE ON branes FOR EACH ROW
BEGIN
    IF EXISTS (SELECT 1 FROM local_identity_bindings b WHERE b.principal_id=OLD.id OR b.private_space_id=OLD.id) THEN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025, MESSAGE_TEXT='Fact revision is unavailable'; END IF;
    END IF;
END
/
CREATE TRIGGER identity_fact_relation_delete BEFORE DELETE ON relations FOR EACH ROW
BEGIN
    IF (EXISTS (SELECT 1 FROM local_identity_bindings b WHERE b.ownership_relation_id=OLD.id) OR (OLD.relation_type='kernel.identity.owns_private_space.v1' AND EXISTS (SELECT 1 FROM relation_participants p JOIN local_identity_bindings b ON b.private_space_id=p.target_id WHERE p.relation_id=OLD.id AND p.position=2 AND p.role='space' AND p.target_type='brane'))) THEN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025, MESSAGE_TEXT='Fact revision is unavailable'; END IF;
    END IF;
END
/
CREATE TRIGGER identity_fact_participant_delete BEFORE DELETE ON relation_participants FOR EACH ROW
BEGIN
    IF (EXISTS (SELECT 1 FROM local_identity_bindings b WHERE b.ownership_relation_id=OLD.relation_id) OR EXISTS (SELECT 1 FROM relations r JOIN relation_participants p ON p.relation_id=r.id JOIN local_identity_bindings b ON b.private_space_id=p.target_id WHERE r.id=OLD.relation_id AND r.relation_type='kernel.identity.owns_private_space.v1' AND p.position=2 AND p.role='space' AND p.target_type='brane') OR (OLD.position=2 AND OLD.role='space' AND OLD.target_type='brane' AND EXISTS (SELECT 1 FROM relations r JOIN local_identity_bindings b ON b.private_space_id=OLD.target_id WHERE r.id=OLD.relation_id AND r.relation_type='kernel.identity.owns_private_space.v1'))) THEN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025, MESSAGE_TEXT='Fact revision is unavailable'; END IF;
    END IF;
END
/
CREATE TRIGGER scoped_grant_fact_delete BEFORE DELETE ON scoped_permission_grants FOR EACH ROW
BEGIN
    UPDATE scoped_grant_fact_state SET revision=revision+1 WHERE coordinate_key=UNHEX(SHA2(CONCAT(OCTET_LENGTH(OLD.caller_plugin_id),':',OLD.caller_plugin_id,OCTET_LENGTH(OLD.capability_name),':',OLD.capability_name,OCTET_LENGTH(OLD.risk_class),':',OLD.risk_class,OCTET_LENGTH(OLD.authority_scope_schema_id),':',OLD.authority_scope_schema_id,OCTET_LENGTH(OLD.authority_scope_digest),':',OLD.authority_scope_digest),256)) AND CAST(caller_plugin_id AS BINARY)=CAST(OLD.caller_plugin_id AS BINARY) AND CAST(capability_name AS BINARY)=CAST(OLD.capability_name AS BINARY) AND CAST(risk_class AS BINARY)=CAST(OLD.risk_class AS BINARY) AND CAST(authority_scope_schema_id AS BINARY)=CAST(OLD.authority_scope_schema_id AS BINARY) AND CAST(authority_scope_digest AS BINARY)=CAST(OLD.authority_scope_digest AS BINARY);
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025, MESSAGE_TEXT='Grant fact revision is unavailable'; END IF;
END
/
CREATE TRIGGER identity_fact_event_insert AFTER INSERT ON events FOR EACH ROW
BEGIN
    IF NEW.event_type='kernel.identity.local_initialized.v1' THEN
    UPDATE local_identity_fact_state SET revision=revision+1 WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025, MESSAGE_TEXT='Fact revision is unavailable'; END IF;
    END IF;
END
/
CREATE TRIGGER scoped_grant_fact_event_insert AFTER INSERT ON events FOR EACH ROW
BEGIN
    IF NEW.event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') THEN
    IF (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.caller_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' AND (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.capability_name')) COLLATE utf8mb4_0900_bin)='STRING' AND (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.risk_class')) COLLATE utf8mb4_0900_bin)='STRING' AND (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin)='STRING' AND (JSON_TYPE(JSON_EXTRACT(NEW.payload_json,'$.authority_scope_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN
    IF NOT EXISTS (SELECT 1 FROM scoped_grant_fact_state h WHERE h.coordinate_key=UNHEX(SHA2(CONCAT(OCTET_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.caller_plugin_id')) COLLATE utf8mb4_0900_bin)),':',(JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.caller_plugin_id')) COLLATE utf8mb4_0900_bin),OCTET_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.capability_name')) COLLATE utf8mb4_0900_bin)),':',(JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.capability_name')) COLLATE utf8mb4_0900_bin),OCTET_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.risk_class')) COLLATE utf8mb4_0900_bin)),':',(JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.risk_class')) COLLATE utf8mb4_0900_bin),OCTET_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin)),':',(JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin),OCTET_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.authority_scope_digest')) COLLATE utf8mb4_0900_bin)),':',(JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.authority_scope_digest')) COLLATE utf8mb4_0900_bin)),256)) AND CAST(h.caller_plugin_id AS BINARY)=CAST((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.caller_plugin_id')) COLLATE utf8mb4_0900_bin) AS BINARY) AND CAST(h.capability_name AS BINARY)=CAST((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.capability_name')) COLLATE utf8mb4_0900_bin) AS BINARY) AND CAST(h.risk_class AS BINARY)=CAST((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.risk_class')) COLLATE utf8mb4_0900_bin) AS BINARY) AND CAST(h.authority_scope_schema_id AS BINARY)=CAST((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin) AS BINARY) AND CAST(h.authority_scope_digest AS BINARY)=CAST((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.authority_scope_digest')) COLLATE utf8mb4_0900_bin) AS BINARY)) THEN
    IF EXISTS (SELECT 1 FROM scoped_permission_grants g WHERE CAST(g.caller_plugin_id AS BINARY)=CAST((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.caller_plugin_id')) COLLATE utf8mb4_0900_bin) AS BINARY) AND CAST(g.capability_name AS BINARY)=CAST((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.capability_name')) COLLATE utf8mb4_0900_bin) AS BINARY) AND CAST(g.risk_class AS BINARY)=CAST((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.risk_class')) COLLATE utf8mb4_0900_bin) AS BINARY) AND CAST(g.authority_scope_schema_id AS BINARY)=CAST((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin) AS BINARY) AND CAST(g.authority_scope_digest AS BINARY)=CAST((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.authority_scope_digest')) COLLATE utf8mb4_0900_bin) AS BINARY)) OR EXISTS (SELECT 1 FROM events e WHERE e.event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked') AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.caller_plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CAST((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.caller_plugin_id')) COLLATE utf8mb4_0900_bin) AS BINARY)=CAST((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.caller_plugin_id')) COLLATE utf8mb4_0900_bin) AS BINARY) AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.capability_name')) COLLATE utf8mb4_0900_bin)='STRING' AND CAST((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.capability_name')) COLLATE utf8mb4_0900_bin) AS BINARY)=CAST((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.capability_name')) COLLATE utf8mb4_0900_bin) AS BINARY) AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.risk_class')) COLLATE utf8mb4_0900_bin)='STRING' AND CAST((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.risk_class')) COLLATE utf8mb4_0900_bin) AS BINARY)=CAST((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.risk_class')) COLLATE utf8mb4_0900_bin) AS BINARY) AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin)='STRING' AND CAST((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin) AS BINARY)=CAST((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin) AS BINARY) AND (JSON_TYPE(JSON_EXTRACT(e.payload_json,'$.authority_scope_digest')) COLLATE utf8mb4_0900_bin)='STRING' AND CAST((JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.authority_scope_digest')) COLLATE utf8mb4_0900_bin) AS BINARY)=CAST((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.authority_scope_digest')) COLLATE utf8mb4_0900_bin) AS BINARY) AND e.sequence<>NEW.sequence) THEN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025, MESSAGE_TEXT='Grant fact revision is unavailable';
    END IF;
    END IF;
    INSERT INTO scoped_grant_fact_state (coordinate_key,caller_plugin_id,capability_name,risk_class,authority_scope_schema_id,authority_scope_digest,revision)
    VALUES (UNHEX(SHA2(CONCAT(OCTET_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.caller_plugin_id')) COLLATE utf8mb4_0900_bin)),':',(JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.caller_plugin_id')) COLLATE utf8mb4_0900_bin),OCTET_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.capability_name')) COLLATE utf8mb4_0900_bin)),':',(JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.capability_name')) COLLATE utf8mb4_0900_bin),OCTET_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.risk_class')) COLLATE utf8mb4_0900_bin)),':',(JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.risk_class')) COLLATE utf8mb4_0900_bin),OCTET_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin)),':',(JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin),OCTET_LENGTH((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.authority_scope_digest')) COLLATE utf8mb4_0900_bin)),':',(JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.authority_scope_digest')) COLLATE utf8mb4_0900_bin)),256)),(JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.caller_plugin_id')) COLLATE utf8mb4_0900_bin),(JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.capability_name')) COLLATE utf8mb4_0900_bin),(JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.risk_class')) COLLATE utf8mb4_0900_bin),(JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin),(JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.authority_scope_digest')) COLLATE utf8mb4_0900_bin),1)
    ON DUPLICATE KEY UPDATE revision=IF(CAST(caller_plugin_id AS BINARY)=CAST((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.caller_plugin_id')) COLLATE utf8mb4_0900_bin) AS BINARY) AND CAST(capability_name AS BINARY)=CAST((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.capability_name')) COLLATE utf8mb4_0900_bin) AS BINARY) AND CAST(risk_class AS BINARY)=CAST((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.risk_class')) COLLATE utf8mb4_0900_bin) AS BINARY) AND CAST(authority_scope_schema_id AS BINARY)=CAST((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.authority_scope_schema_id')) COLLATE utf8mb4_0900_bin) AS BINARY) AND CAST(authority_scope_digest AS BINARY)=CAST((JSON_UNQUOTE(JSON_EXTRACT(NEW.payload_json,'$.authority_scope_digest')) COLLATE utf8mb4_0900_bin) AS BINARY),revision+1,NULL);
    ELSE
    UPDATE scoped_grant_invalid_state SET revision=revision+1 WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20025, MESSAGE_TEXT='Fact revision is unavailable'; END IF;
    END IF;
    END IF;
END
/
CREATE TRIGGER mysql_changed_ede7133208f06f62 BEFORE INSERT ON local_identity_fact_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_0ed8f67d5cb5964a BEFORE UPDATE ON local_identity_fact_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_a227d14ad04255d7 BEFORE DELETE ON local_identity_fact_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_a248d8b2a3aa54ae BEFORE INSERT ON scoped_grant_fact_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_c0e3ae48397db109 BEFORE UPDATE ON scoped_grant_fact_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_b6033f27692dbfae BEFORE DELETE ON scoped_grant_fact_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_3c3f97ef6bc12ada BEFORE INSERT ON scoped_grant_invalid_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_c7613467071c2604 BEFORE UPDATE ON scoped_grant_invalid_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_fea26e7f1772de0f BEFORE DELETE ON scoped_grant_invalid_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
