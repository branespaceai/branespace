-- Keep maintenance admission ahead of resolving or locking replaceable tables.
-- This routine uses the caller's privileges and never commits its transaction.
CREATE FUNCTION core_admit_refresh_writer(namespace_name TEXT)
RETURNS TABLE(admitted BOOLEAN, singleton INTEGER, transaction_id TEXT)
LANGUAGE plpgsql SECURITY INVOKER
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF namespace_name IS NULL OR namespace_name = '' THEN
        RAISE EXCEPTION 'Core writer namespace is unavailable';
    END IF;
    IF NOT pg_catalog.pg_try_advisory_xact_lock_shared(
        pg_catalog.hashtextextended('branespace.core-initialization:' || namespace_name, 0)
    ) THEN
        RETURN QUERY SELECT FALSE, NULL::INTEGER, NULL::TEXT;
        RETURN;
    END IF;
    -- EXECUTE deliberately defers table resolution until maintenance admits us.
    -- A CTE in one static SELECT would acquire relation locks during planning.
    RETURN QUERY EXECUTE pg_catalog.format(
        'SELECT TRUE,s.singleton,pg_catalog.pg_current_xact_id()::text '
        'FROM %I.core_write_serialization s WHERE s.singleton=1 FOR UPDATE',
        namespace_name
    );
END;
$$;
