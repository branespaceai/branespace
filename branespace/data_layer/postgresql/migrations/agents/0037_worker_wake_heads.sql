-- Coalesced wake hints only. Every claim and effect reads fresh facts.
CREATE TABLE worker_wake_state (singleton INT PRIMARY KEY CHECK(singleton=1),pending_revision BIGINT NOT NULL CHECK(pending_revision>=0),configuration_revision BIGINT NOT NULL CHECK(configuration_revision>=0));
INSERT INTO worker_wake_state VALUES(1,0,0);
CREATE FUNCTION maintain_worker_wake_head() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE affected bigint;
BEGIN
    IF (NEW.event_type='kernel.conversation_inputs.updated' AND ((NEW.payload_json::json->>'state') IS NULL OR (NEW.payload_json::json->>'state') NOT IN ('dispatching','running','applied','completed'))) OR NEW.event_type IN ('kernel.agent_run.sequential_composition_preset.created','kernel.agent_run.sequential_composition_preset.default_cleared','kernel.agent_run.sequential_composition_preset.default_set','kernel.agent_run.sequential_composition_preset.deleted','kernel.agent_run.sequential_composition_preset.replaced','kernel.connection.created','kernel.connection.default_set','kernel.connection.deleted','kernel.connection.disabled','kernel.connection.updated','kernel.conversation.turn.cancelled','kernel.conversation.turn.completed','kernel.conversation.turn.failed','kernel.conversation.turn.outcome_unknown','kernel.conversation_inputs.control.updated','kernel.conversation_inputs.origin.captured','kernel.permission.granted','kernel.permission.revoked','kernel.plugin.activation.failed','kernel.plugin.activation.succeeded','kernel.plugin.disabled','kernel.plugin.enabled','kernel.plugin.installed','kernel.plugin.migration.failed','kernel.plugin.migration.succeeded','kernel.plugin.release.replaced','kernel.plugin_settings.replaced','kernel.setting.set') OR (NEW.event_type='kernel.profile_routing.attempt.updated' AND ((NEW.payload_json::json->>'state') IS NULL OR (NEW.payload_json::json->>'state') NOT IN ('classifying','dispatching','reserved','selected'))) THEN
        EXECUTE format('UPDATE %I.worker_wake_state SET pending_revision=GREATEST(pending_revision,$1),configuration_revision=GREATEST(configuration_revision,$2) WHERE singleton=1',TG_TABLE_SCHEMA)
            USING NEW.sequence,CASE WHEN NEW.event_type IN ('kernel.agent_run.sequential_composition_preset.created','kernel.agent_run.sequential_composition_preset.default_cleared','kernel.agent_run.sequential_composition_preset.default_set','kernel.agent_run.sequential_composition_preset.deleted','kernel.agent_run.sequential_composition_preset.replaced','kernel.connection.created','kernel.connection.default_set','kernel.connection.deleted','kernel.connection.disabled','kernel.connection.updated','kernel.permission.granted','kernel.permission.revoked','kernel.plugin.activation.failed','kernel.plugin.activation.succeeded','kernel.plugin.disabled','kernel.plugin.enabled','kernel.plugin.installed','kernel.plugin.migration.failed','kernel.plugin.migration.succeeded','kernel.plugin.release.replaced','kernel.plugin_settings.replaced','kernel.setting.set') THEN NEW.sequence ELSE 0 END;
        GET DIAGNOSTICS affected=ROW_COUNT;
        IF affected<>1 THEN RAISE EXCEPTION 'Worker wake projection is unavailable'; END IF;
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION maintain_worker_wake_head() FROM PUBLIC;
CREATE TRIGGER worker_wake_event_insert AFTER INSERT ON events
FOR EACH ROW EXECUTE FUNCTION maintain_worker_wake_head();
CREATE TRIGGER core_storage_changed BEFORE INSERT OR UPDATE OR DELETE ON worker_wake_state FOR EACH STATEMENT EXECUTE FUNCTION maintain_storage_change_revision();
