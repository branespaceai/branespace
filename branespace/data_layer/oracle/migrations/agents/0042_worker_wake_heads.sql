-- Coalesced wake hints only. Claims and effect authority always read fresh facts.
CREATE TABLE worker_wake_state (
    singleton NUMBER(19) PRIMARY KEY CHECK(singleton=1),
    pending_revision NUMBER(19) NOT NULL CHECK(pending_revision>=0),
    configuration_revision NUMBER(19) NOT NULL CHECK(configuration_revision>=0)
)
/
INSERT INTO worker_wake_state VALUES (1,0,0)
/
CREATE TRIGGER worker_wake_event_insert AFTER INSERT ON events FOR EACH ROW
BEGIN
    IF :NEW.event_type IN ('kernel.agent_run.sequential_composition_preset.created','kernel.agent_run.sequential_composition_preset.default_cleared','kernel.agent_run.sequential_composition_preset.default_set','kernel.agent_run.sequential_composition_preset.deleted','kernel.agent_run.sequential_composition_preset.replaced','kernel.connection.created','kernel.connection.default_set','kernel.connection.deleted','kernel.connection.disabled','kernel.connection.updated','kernel.conversation.turn.cancelled','kernel.conversation.turn.completed','kernel.conversation.turn.failed','kernel.conversation.turn.outcome_unknown','kernel.conversation_inputs.control.updated','kernel.conversation_inputs.origin.captured','kernel.conversation_inputs.updated','kernel.permission.granted','kernel.permission.revoked','kernel.plugin.activation.failed','kernel.plugin.activation.succeeded','kernel.plugin.disabled','kernel.plugin.enabled','kernel.plugin.installed','kernel.plugin.migration.failed','kernel.plugin.migration.succeeded','kernel.plugin.release.replaced','kernel.plugin_settings.replaced','kernel.setting.set') OR (:NEW.event_type='kernel.profile_routing.attempt.updated' AND (JSON_VALUE(:NEW.payload_json,'$.state' RETURNING VARCHAR2(128) NULL ON ERROR) IS NULL OR JSON_VALUE(:NEW.payload_json,'$.state' RETURNING VARCHAR2(128) NULL ON ERROR) NOT IN ('classifying','dispatching','reserved','selected'))) THEN
        UPDATE worker_wake_state SET
        pending_revision=CASE WHEN (:NEW.event_type IN ('kernel.agent_run.sequential_composition_preset.created','kernel.agent_run.sequential_composition_preset.default_cleared','kernel.agent_run.sequential_composition_preset.default_set','kernel.agent_run.sequential_composition_preset.deleted','kernel.agent_run.sequential_composition_preset.replaced','kernel.connection.created','kernel.connection.default_set','kernel.connection.deleted','kernel.connection.disabled','kernel.connection.updated','kernel.conversation.turn.cancelled','kernel.conversation.turn.completed','kernel.conversation.turn.failed','kernel.conversation.turn.outcome_unknown','kernel.conversation_inputs.control.updated','kernel.conversation_inputs.origin.captured','kernel.conversation_inputs.updated','kernel.permission.granted','kernel.permission.revoked','kernel.plugin.activation.failed','kernel.plugin.activation.succeeded','kernel.plugin.disabled','kernel.plugin.enabled','kernel.plugin.installed','kernel.plugin.migration.failed','kernel.plugin.migration.succeeded','kernel.plugin.release.replaced','kernel.plugin_settings.replaced','kernel.setting.set') OR (:NEW.event_type='kernel.profile_routing.attempt.updated' AND (JSON_VALUE(:NEW.payload_json,'$.state' RETURNING VARCHAR2(128) NULL ON ERROR) IS NULL OR JSON_VALUE(:NEW.payload_json,'$.state' RETURNING VARCHAR2(128) NULL ON ERROR) NOT IN ('classifying','dispatching','reserved','selected')))) AND pending_revision<:NEW.sequence
            THEN :NEW.sequence ELSE pending_revision END,
        configuration_revision=CASE WHEN (:NEW.event_type IN ('kernel.agent_run.sequential_composition_preset.created','kernel.agent_run.sequential_composition_preset.default_cleared','kernel.agent_run.sequential_composition_preset.default_set','kernel.agent_run.sequential_composition_preset.deleted','kernel.agent_run.sequential_composition_preset.replaced','kernel.connection.created','kernel.connection.default_set','kernel.connection.deleted','kernel.connection.disabled','kernel.connection.updated','kernel.permission.granted','kernel.permission.revoked','kernel.plugin.activation.failed','kernel.plugin.activation.succeeded','kernel.plugin.disabled','kernel.plugin.enabled','kernel.plugin.installed','kernel.plugin.migration.failed','kernel.plugin.migration.succeeded','kernel.plugin.release.replaced','kernel.plugin_settings.replaced','kernel.setting.set')) AND configuration_revision<:NEW.sequence
            THEN :NEW.sequence ELSE configuration_revision END
    WHERE singleton=1;
        IF SQL%ROWCOUNT<>1 THEN
            RAISE_APPLICATION_ERROR(-20023, 'Worker wake projection is unavailable');
        END IF;
    END IF;
END;
/
CREATE TRIGGER ORACLE_CHANGED_00B88E5309E6 BEFORE INSERT OR UPDATE OR DELETE ON worker_wake_state
BEGIN
    UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1;
    IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF;
END;
/
