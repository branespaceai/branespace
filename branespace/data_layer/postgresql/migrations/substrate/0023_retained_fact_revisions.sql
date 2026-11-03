-- Protected derived revisions for validated facts; canonical events remain authoritative.
CREATE TABLE local_identity_fact_state (
    singleton SMALLINT PRIMARY KEY CHECK(singleton=1),
    revision BIGINT NOT NULL CHECK(revision>=0)
);
INSERT INTO local_identity_fact_state VALUES(1,0);
CREATE TABLE scoped_grant_invalid_state (
    singleton SMALLINT PRIMARY KEY CHECK(singleton=1),
    revision BIGINT NOT NULL CHECK(revision>=0)
);
INSERT INTO scoped_grant_invalid_state VALUES(1,0);
CREATE TABLE scoped_grant_fact_state (
    coordinate_key BYTEA PRIMARY KEY CHECK(octet_length(coordinate_key)=32),
    caller_plugin_id TEXT COLLATE "C" NOT NULL,
    capability_name TEXT COLLATE "C" NOT NULL,
    risk_class TEXT COLLATE "C" NOT NULL,
    authority_scope_schema_id TEXT COLLATE "C" NOT NULL,
    authority_scope_digest TEXT COLLATE "C" NOT NULL,
    revision BIGINT NOT NULL CHECK(revision>=0)
);
-- The hash indexes unbounded event strings. Exact full coordinates remain mandatory.
WITH represented AS (
    SELECT caller_plugin_id,capability_name,risk_class,authority_scope_schema_id,authority_scope_digest FROM scoped_permission_grants
    UNION
    SELECT (payload_json::jsonb->>'caller_plugin_id') COLLATE "C" AS caller_plugin_id,(payload_json::jsonb->>'capability_name') COLLATE "C" AS capability_name,(payload_json::jsonb->>'risk_class') COLLATE "C" AS risk_class,(payload_json::jsonb->>'authority_scope_schema_id') COLLATE "C" AS authority_scope_schema_id,(payload_json::jsonb->>'authority_scope_digest') COLLATE "C" AS authority_scope_digest FROM events
    WHERE event_type IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked')
      AND pg_catalog.jsonb_typeof(payload_json::jsonb->'caller_plugin_id')='string' AND pg_catalog.jsonb_typeof(payload_json::jsonb->'capability_name')='string' AND pg_catalog.jsonb_typeof(payload_json::jsonb->'risk_class')='string' AND pg_catalog.jsonb_typeof(payload_json::jsonb->'authority_scope_schema_id')='string' AND pg_catalog.jsonb_typeof(payload_json::jsonb->'authority_scope_digest')='string'
)
INSERT INTO scoped_grant_fact_state
SELECT pg_catalog.sha256(pg_catalog.int8send(pg_catalog.octet_length(pg_catalog.convert_to(caller_plugin_id,'UTF8'))::bigint)||pg_catalog.convert_to(caller_plugin_id,'UTF8')||pg_catalog.int8send(pg_catalog.octet_length(pg_catalog.convert_to(capability_name,'UTF8'))::bigint)||pg_catalog.convert_to(capability_name,'UTF8')||pg_catalog.int8send(pg_catalog.octet_length(pg_catalog.convert_to(risk_class,'UTF8'))::bigint)||pg_catalog.convert_to(risk_class,'UTF8')||pg_catalog.int8send(pg_catalog.octet_length(pg_catalog.convert_to(authority_scope_schema_id,'UTF8'))::bigint)||pg_catalog.convert_to(authority_scope_schema_id,'UTF8')||pg_catalog.int8send(pg_catalog.octet_length(pg_catalog.convert_to(authority_scope_digest,'UTF8'))::bigint)||pg_catalog.convert_to(authority_scope_digest,'UTF8')),caller_plugin_id,capability_name,risk_class,authority_scope_schema_id,authority_scope_digest,0 FROM represented;

CREATE FUNCTION maintain_identity_fact_revision() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE relevant boolean := false; affected bigint;
    old_id text; new_id text; old_kind text; new_kind text;
    old_position integer; new_position integer; old_role text; new_role text;
    old_target_type text; new_target_type text; old_target text; new_target text;
BEGIN
    IF TG_TABLE_NAME='local_identity_bindings' THEN relevant := true;
    ELSIF TG_TABLE_NAME='events' THEN
        relevant := NEW.event_type='kernel.identity.local_initialized.v1';
    ELSIF TG_TABLE_NAME='branes' THEN
        IF TG_OP<>'INSERT' THEN old_id := OLD.id; END IF;
        IF TG_OP<>'DELETE' THEN new_id := NEW.id; END IF;
        EXECUTE pg_catalog.format(
            'SELECT EXISTS(SELECT 1 FROM %I.local_identity_bindings b WHERE '
            'b.principal_id COLLATE "default" IN ($1,$2) OR '
            'b.private_space_id COLLATE "default" IN ($1,$2))',TG_TABLE_SCHEMA)
        INTO relevant USING old_id,new_id;
    ELSIF TG_TABLE_NAME='relations' THEN
        IF TG_OP<>'INSERT' THEN old_id := OLD.id; old_kind := OLD.relation_type; END IF;
        IF TG_OP<>'DELETE' THEN new_id := NEW.id; new_kind := NEW.relation_type; END IF;
        EXECUTE pg_catalog.format(
            'SELECT EXISTS(SELECT 1 FROM %1$I.local_identity_bindings b WHERE '
            'b.ownership_relation_id COLLATE "default" IN ($1,$2)) OR '
            'EXISTS(SELECT 1 FROM %1$I.relation_participants p '
            'JOIN %1$I.local_identity_bindings b ON '
            'p.target_id=b.private_space_id COLLATE "default" '
            'WHERE p.position=2 AND p.role=''space'' AND p.target_type=''brane'' AND '
            '((p.relation_id=$1 AND $3=''kernel.identity.owns_private_space.v1'') OR '
            '(p.relation_id=$2 AND $4=''kernel.identity.owns_private_space.v1'')))',TG_TABLE_SCHEMA)
        INTO relevant USING old_id,new_id,old_kind,new_kind;
    ELSIF TG_TABLE_NAME='relation_participants' THEN
        IF TG_OP<>'INSERT' THEN
            old_id := OLD.relation_id; old_position := OLD.position; old_role := OLD.role;
            old_target_type := OLD.target_type; old_target := OLD.target_id;
        END IF;
        IF TG_OP<>'DELETE' THEN
            new_id := NEW.relation_id; new_position := NEW.position; new_role := NEW.role;
            new_target_type := NEW.target_type; new_target := NEW.target_id;
        END IF;
        EXECUTE pg_catalog.format(
            'SELECT EXISTS(SELECT 1 FROM %1$I.local_identity_bindings b WHERE '
            'b.ownership_relation_id COLLATE "default" IN ($1,$2)) OR '
            'EXISTS(SELECT 1 FROM %1$I.relations r WHERE r.id IN ($1,$2) '
            'AND r.relation_type=''kernel.identity.owns_private_space.v1'' AND ('
            'EXISTS(SELECT 1 FROM %1$I.relation_participants p '
            'JOIN %1$I.local_identity_bindings b ON '
            'p.target_id=b.private_space_id COLLATE "default" '
            'WHERE p.relation_id=r.id AND p.position=2 AND p.role=''space'' AND p.target_type=''brane'') OR '
            'EXISTS(SELECT 1 FROM %1$I.local_identity_bindings b WHERE '
            '(r.id=$1 AND $3=2 AND $4=''space'' AND $5=''brane'' AND $6=b.private_space_id COLLATE "default") OR '
            '(r.id=$2 AND $7=2 AND $8=''space'' AND $9=''brane'' AND $10=b.private_space_id COLLATE "default"))))',TG_TABLE_SCHEMA)
        INTO relevant USING old_id,new_id,old_position,old_role,old_target_type,old_target,
            new_position,new_role,new_target_type,new_target;
    ELSE RAISE EXCEPTION 'identity fact trigger source is unavailable';
    END IF;
    IF relevant THEN
        EXECUTE pg_catalog.format(
            'UPDATE %I.local_identity_fact_state SET revision=revision+1 WHERE singleton=1',TG_TABLE_SCHEMA);
        GET DIAGNOSTICS affected = ROW_COUNT;
        IF affected<>1 THEN RAISE EXCEPTION 'identity fact state is unavailable'; END IF;
    END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION maintain_identity_fact_revision() FROM PUBLIC;
-- BEFORE preserves old candidate edges during native FK cascade and key changes.
CREATE TRIGGER identity_fact_binding BEFORE INSERT OR UPDATE OR DELETE ON local_identity_bindings
FOR EACH ROW EXECUTE FUNCTION maintain_identity_fact_revision();
CREATE TRIGGER identity_fact_event BEFORE INSERT ON events
FOR EACH ROW EXECUTE FUNCTION maintain_identity_fact_revision();
CREATE TRIGGER identity_fact_brane BEFORE INSERT OR UPDATE OR DELETE ON branes
FOR EACH ROW EXECUTE FUNCTION maintain_identity_fact_revision();
CREATE TRIGGER identity_fact_relation BEFORE INSERT OR UPDATE OR DELETE ON relations
FOR EACH ROW EXECUTE FUNCTION maintain_identity_fact_revision();
CREATE TRIGGER identity_fact_participant BEFORE INSERT OR UPDATE OR DELETE ON relation_participants
FOR EACH ROW EXECUTE FUNCTION maintain_identity_fact_revision();

CREATE FUNCTION maintain_scoped_grant_fact_revision() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE material jsonb; inputs jsonb; keys text[]; previous text[];
    coordinate bytea; affected bigint; invalid_revision bigint; prior_required boolean := false; prior_exists boolean;
BEGIN
    IF TG_TABLE_NAME='events' THEN
        IF NEW.event_type NOT IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked')
        THEN RETURN NEW; END IF;
        inputs := pg_catalog.jsonb_build_array(NEW.payload_json::jsonb);
    ELSIF TG_TABLE_NAME='scoped_permission_grants' THEN
        IF TG_OP='INSERT' THEN inputs := pg_catalog.jsonb_build_array(pg_catalog.to_jsonb(NEW));
        ELSIF TG_OP='DELETE' THEN inputs := pg_catalog.jsonb_build_array(pg_catalog.to_jsonb(OLD));
        ELSE inputs := pg_catalog.jsonb_build_array(pg_catalog.to_jsonb(OLD),pg_catalog.to_jsonb(NEW));
        END IF;
        prior_required := TG_OP<>'INSERT';
    ELSE RAISE EXCEPTION 'scoped grant fact trigger source is unavailable';
    END IF;
    EXECUTE pg_catalog.format('SELECT revision FROM %I.scoped_grant_invalid_state WHERE singleton=1',TG_TABLE_SCHEMA) INTO invalid_revision;
    GET DIAGNOSTICS affected = ROW_COUNT;
    IF affected<>1 THEN RAISE EXCEPTION 'scoped grant invalid state is unavailable'; END IF;
    FOR material IN SELECT value FROM pg_catalog.jsonb_array_elements(inputs) LOOP
        IF NOT COALESCE(pg_catalog.jsonb_typeof(material->'caller_plugin_id')='string' AND pg_catalog.jsonb_typeof(material->'capability_name')='string' AND pg_catalog.jsonb_typeof(material->'risk_class')='string' AND pg_catalog.jsonb_typeof(material->'authority_scope_schema_id')='string' AND pg_catalog.jsonb_typeof(material->'authority_scope_digest')='string',false) THEN
            EXECUTE pg_catalog.format(
                'UPDATE %I.scoped_grant_invalid_state SET revision=revision+1 WHERE singleton=1',TG_TABLE_SCHEMA);
            GET DIAGNOSTICS affected = ROW_COUNT;
            IF affected<>1 THEN RAISE EXCEPTION 'scoped grant invalid state is unavailable'; END IF;
            CONTINUE;
        END IF;
        keys := ARRAY[material->>'caller_plugin_id',material->>'capability_name',material->>'risk_class',material->>'authority_scope_schema_id',material->>'authority_scope_digest'];
        IF previous IS NOT NULL AND keys COLLATE "C" = previous COLLATE "C" THEN CONTINUE; END IF;
        previous := keys;
        coordinate := pg_catalog.sha256(pg_catalog.int8send(pg_catalog.octet_length(pg_catalog.convert_to(keys[1],'UTF8'))::bigint)||pg_catalog.convert_to(keys[1],'UTF8')||pg_catalog.int8send(pg_catalog.octet_length(pg_catalog.convert_to(keys[2],'UTF8'))::bigint)||pg_catalog.convert_to(keys[2],'UTF8')||pg_catalog.int8send(pg_catalog.octet_length(pg_catalog.convert_to(keys[3],'UTF8'))::bigint)||pg_catalog.convert_to(keys[3],'UTF8')||pg_catalog.int8send(pg_catalog.octet_length(pg_catalog.convert_to(keys[4],'UTF8'))::bigint)||pg_catalog.convert_to(keys[4],'UTF8')||pg_catalog.int8send(pg_catalog.octet_length(pg_catalog.convert_to(keys[5],'UTF8'))::bigint)||pg_catalog.convert_to(keys[5],'UTF8'));
        EXECUTE pg_catalog.format(
            'UPDATE %I.scoped_grant_fact_state AS retained SET revision=revision+1 '
            'WHERE coordinate_key=$1 AND retained.caller_plugin_id=$2 AND retained.capability_name=$3 AND retained.risk_class=$4 AND retained.authority_scope_schema_id=$5 AND retained.authority_scope_digest=$6',TG_TABLE_SCHEMA)
        USING coordinate,keys[1],keys[2],keys[3],keys[4],keys[5];
        GET DIAGNOSTICS affected = ROW_COUNT;
        IF affected=1 THEN prior_required := false; CONTINUE; END IF;
        IF prior_required THEN RAISE EXCEPTION 'prior scoped grant fact state is unavailable'; END IF;
        EXECUTE pg_catalog.format(
            'SELECT EXISTS(SELECT 1 FROM %1$I.scoped_grant_fact_state WHERE coordinate_key=$1) OR '
            'EXISTS(SELECT 1 FROM %1$I.scoped_permission_grants AS retained WHERE retained.caller_plugin_id=$2 AND retained.capability_name=$3 AND retained.risk_class=$4 AND retained.authority_scope_schema_id=$5 AND retained.authority_scope_digest=$6) OR '
            'EXISTS(SELECT 1 FROM %1$I.events WHERE '
            'event_type IN (''kernel.permission.scoped_granted'',''kernel.permission.scoped_revoked'') '
            'AND (payload_json::jsonb->>''caller_plugin_id'') COLLATE "C"=$2 AND (payload_json::jsonb->>''capability_name'') COLLATE "C"=$3 AND (payload_json::jsonb->>''risk_class'') COLLATE "C"=$4 AND (payload_json::jsonb->>''authority_scope_schema_id'') COLLATE "C"=$5 AND (payload_json::jsonb->>''authority_scope_digest'') COLLATE "C"=$6)',TG_TABLE_SCHEMA)
        INTO prior_exists USING coordinate,keys[1],keys[2],keys[3],keys[4],keys[5];
        IF prior_exists THEN RAISE EXCEPTION 'prior scoped grant fact state is unavailable'; END IF;
        EXECUTE pg_catalog.format(
            'INSERT INTO %1$I.scoped_grant_fact_state AS retained '
            '(coordinate_key,caller_plugin_id,capability_name,risk_class,authority_scope_schema_id,authority_scope_digest,revision) VALUES($1,$2,$3,$4,$5,$6,1) '
            'ON CONFLICT(coordinate_key) DO UPDATE SET revision=retained.revision+1 '
            'WHERE retained.caller_plugin_id=excluded.caller_plugin_id AND retained.capability_name=excluded.capability_name AND retained.risk_class=excluded.risk_class AND retained.authority_scope_schema_id=excluded.authority_scope_schema_id AND retained.authority_scope_digest=excluded.authority_scope_digest',TG_TABLE_SCHEMA)
        USING coordinate,keys[1],keys[2],keys[3],keys[4],keys[5];
        GET DIAGNOSTICS affected = ROW_COUNT;
        IF affected<>1 THEN RAISE EXCEPTION 'scoped grant fact coordinate collision'; END IF;
    END LOOP;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION maintain_scoped_grant_fact_revision() FROM PUBLIC;
CREATE TRIGGER scoped_grant_fact_projection BEFORE INSERT OR UPDATE OR DELETE ON scoped_permission_grants
FOR EACH ROW EXECUTE FUNCTION maintain_scoped_grant_fact_revision();
CREATE TRIGGER scoped_grant_fact_event BEFORE INSERT ON events
FOR EACH ROW EXECUTE FUNCTION maintain_scoped_grant_fact_revision();
