-- Retain exact raw JSON selector multiplicity before jsonb normalization.
-- Canonical permission decoding and canonical event bytes remain unchanged.
CREATE OR REPLACE FUNCTION maintain_scoped_grant_fact_revision() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE material jsonb; inputs jsonb; keys text[]; previous text[]; exact_selectors boolean;
    coordinate bytea; affected bigint; invalid_revision bigint; prior_required boolean := false; prior_exists boolean;
BEGIN
    IF TG_TABLE_NAME='events' THEN
        IF NEW.event_type NOT IN ('kernel.permission.scoped_granted','kernel.permission.scoped_revoked')
        THEN RETURN NEW; END IF;
        -- jsonb collapses duplicate object keys. Inspect the preserved event text
        -- first so ambiguous selectors advance the shared invalid-event marker.
        SELECT count(*)=5 AND count(DISTINCT key COLLATE "C")=5
            AND bool_and(pg_catalog.json_typeof(value)='string')
        INTO exact_selectors
        FROM pg_catalog.json_each(NEW.payload_json::json)
        WHERE key COLLATE "C" IN ('caller_plugin_id','capability_name','risk_class',
            'authority_scope_schema_id','authority_scope_digest');
        inputs := pg_catalog.jsonb_build_array(
            CASE WHEN exact_selectors THEN NEW.payload_json::jsonb ELSE '{}'::jsonb END);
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
