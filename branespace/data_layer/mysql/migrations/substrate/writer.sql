-- Runtime may acquire this exact row lock without editing protected Core facts.
CREATE PROCEDURE core_acquire_writer(IN fail_if_busy BOOLEAN)
SQL SECURITY DEFINER
BEGIN
    IF fail_if_busy IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Writer admission mode is required';
    END IF;
    IF fail_if_busy THEN
        SELECT singleton FROM core_write_serialization WHERE singleton=1 FOR UPDATE NOWAIT;
    ELSE
        SELECT singleton FROM core_write_serialization WHERE singleton=1 FOR UPDATE;
    END IF;
END
/
