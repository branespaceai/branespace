-- The actual physical setting coordinate owns invalidation, including malformed rows.
CREATE TABLE settings_fact_state (
    coordinate_key binary(32) NOT NULL PRIMARY KEY NONCLUSTERED,
    revision bigint NOT NULL CHECK (revision>=0)
)
/
INSERT INTO settings_fact_state SELECT coordinate_key,0 FROM settings
/
CREATE TRIGGER settings_fact_change ON settings AFTER INSERT,UPDATE,DELETE AS
BEGIN
    SET XACT_ABORT OFF; SET NOCOUNT ON;
    IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN;
    DECLARE @keys TABLE(coordinate_key binary(32) NOT NULL PRIMARY KEY,was_old bit NOT NULL);
    INSERT INTO @keys
    SELECT coordinate_key,CONVERT(bit,MAX(was_old)) FROM (
        SELECT coordinate_key,0 AS was_old FROM inserted
        UNION ALL SELECT coordinate_key,1 FROM deleted
    ) changed GROUP BY coordinate_key;
    IF EXISTS (SELECT 1 FROM @keys k WHERE k.was_old=1 AND NOT EXISTS (
        SELECT 1 FROM settings_fact_state h WITH (UPDLOCK,HOLDLOCK)
        WHERE h.coordinate_key=k.coordinate_key))
        THROW 50026,'settings fact revision state is unavailable',1;
    UPDATE h SET revision=h.revision+1
    FROM settings_fact_state h JOIN @keys k ON k.coordinate_key=h.coordinate_key;
    INSERT INTO settings_fact_state
    SELECT k.coordinate_key,1 FROM @keys k WHERE NOT EXISTS (
        SELECT 1 FROM settings_fact_state h WITH (UPDLOCK,HOLDLOCK)
        WHERE h.coordinate_key=k.coordinate_key);
END
/
CREATE TRIGGER core_changed_6d315a6e561c8314 ON settings_fact_state AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
