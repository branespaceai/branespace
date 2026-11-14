-- Coalesced wake hints only. Every claim and effect reads fresh facts.
CREATE TABLE worker_wake_state (singleton INT PRIMARY KEY CHECK(singleton=1),pending_revision BIGINT NOT NULL CHECK(pending_revision>=0),configuration_revision BIGINT NOT NULL CHECK(configuration_revision>=0))
/
INSERT INTO worker_wake_state VALUES(1,0,0)
/
CREATE TRIGGER worker_wake_event_insert ON events AFTER INSERT AS
BEGIN
    SET XACT_ABORT ON;
    SET NOCOUNT ON;
    DECLARE @pending bigint,@configuration bigint;
    SELECT @pending=MAX(i.sequence),@configuration=MAX(CASE WHEN i.event_type IN ('kernel.agent_run.sequential_composition_preset.created','kernel.agent_run.sequential_composition_preset.default_cleared','kernel.agent_run.sequential_composition_preset.default_set','kernel.agent_run.sequential_composition_preset.deleted','kernel.agent_run.sequential_composition_preset.replaced','kernel.connection.created','kernel.connection.default_set','kernel.connection.deleted','kernel.connection.disabled','kernel.connection.updated','kernel.permission.granted','kernel.permission.revoked','kernel.plugin.activation.failed','kernel.plugin.activation.succeeded','kernel.plugin.disabled','kernel.plugin.enabled','kernel.plugin.installed','kernel.plugin.migration.failed','kernel.plugin.migration.succeeded','kernel.plugin.release.replaced','kernel.plugin_settings.replaced','kernel.setting.set') THEN i.sequence ELSE 0 END)
        FROM inserted i WHERE (i.event_type='kernel.conversation_inputs.updated' AND ((JSON_VALUE(i.payload_json,'$.state') COLLATE Latin1_General_100_BIN2_UTF8) IS NULL OR (JSON_VALUE(i.payload_json,'$.state') COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('dispatching','running','applied','completed'))) OR i.event_type IN ('kernel.agent_run.sequential_composition_preset.created','kernel.agent_run.sequential_composition_preset.default_cleared','kernel.agent_run.sequential_composition_preset.default_set','kernel.agent_run.sequential_composition_preset.deleted','kernel.agent_run.sequential_composition_preset.replaced','kernel.connection.created','kernel.connection.default_set','kernel.connection.deleted','kernel.connection.disabled','kernel.connection.updated','kernel.conversation.turn.cancelled','kernel.conversation.turn.completed','kernel.conversation.turn.failed','kernel.conversation.turn.outcome_unknown','kernel.conversation_inputs.control.updated','kernel.conversation_inputs.origin.captured','kernel.permission.granted','kernel.permission.revoked','kernel.plugin.activation.failed','kernel.plugin.activation.succeeded','kernel.plugin.disabled','kernel.plugin.enabled','kernel.plugin.installed','kernel.plugin.migration.failed','kernel.plugin.migration.succeeded','kernel.plugin.release.replaced','kernel.plugin_settings.replaced','kernel.setting.set') OR (i.event_type='kernel.profile_routing.attempt.updated' AND ((JSON_VALUE(i.payload_json,'$.state') COLLATE Latin1_General_100_BIN2_UTF8) IS NULL OR (JSON_VALUE(i.payload_json,'$.state') COLLATE Latin1_General_100_BIN2_UTF8) NOT IN ('classifying','dispatching','reserved','selected')));
    IF @pending IS NULL RETURN;
    UPDATE worker_wake_state SET
        pending_revision=CASE WHEN @pending>pending_revision THEN @pending ELSE pending_revision END,
        configuration_revision=CASE WHEN @configuration>configuration_revision THEN @configuration ELSE configuration_revision END
    WHERE singleton=1;
    IF @@ROWCOUNT<>1 THROW 50036,'Worker wake projection is unavailable',1;
END
/
CREATE OR ALTER TRIGGER core_changed_b6503564e8ec3b4e ON worker_wake_state AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
