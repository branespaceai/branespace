CREATE TRIGGER direct_challenge_admission_insert BEFORE INSERT ON computer_supervised_challenges FOR EACH ROW
BEGIN
    DECLARE active_count BIGINT;
    DECLARE tuple_count BIGINT;
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Challenge writer gate is unavailable'; END IF;
    IF NEW.state IN ('prepared','approved') THEN
        SELECT (SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved'))
             +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved')) INTO active_count;
        IF active_count>=256 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Shared challenge active limit reached'; END IF;
        SELECT (SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=NEW.authority_scope AND physical_resource_lock_id=NEW.physical_resource_lock_id)
             +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=NEW.authority_scope AND physical_resource_lock_id=NEW.physical_resource_lock_id) INTO tuple_count;
        IF tuple_count<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Shared challenge tuple is already active'; END IF;
    END IF;
END
/
CREATE TRIGGER direct_challenge_admission_update BEFORE UPDATE ON computer_supervised_challenges FOR EACH ROW
BEGIN
    DECLARE active_count BIGINT;
    DECLARE tuple_count BIGINT;
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Challenge writer gate is unavailable'; END IF;
    IF NEW.state IN ('prepared','approved') THEN
        SELECT (SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved') AND challenge_id<>OLD.challenge_id)
             +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved')) INTO active_count;
        IF active_count>=256 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Shared challenge active limit reached'; END IF;
        SELECT (SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved') AND challenge_id<>OLD.challenge_id
                    AND authority_scope=NEW.authority_scope AND physical_resource_lock_id=NEW.physical_resource_lock_id)
             +(SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=NEW.authority_scope AND physical_resource_lock_id=NEW.physical_resource_lock_id) INTO tuple_count;
        IF tuple_count<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Shared challenge tuple is already active'; END IF;
    END IF;
END
/
CREATE TRIGGER sequential_challenge_admission_insert BEFORE INSERT ON agent_run_sequential_supervised_challenges FOR EACH ROW
BEGIN
    DECLARE active_count BIGINT;
    DECLARE tuple_count BIGINT;
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Challenge writer gate is unavailable'; END IF;
    IF NEW.state IN ('prepared','approved') THEN
        SELECT (SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved'))
             +(SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved')) INTO active_count;
        IF active_count>=256 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Shared challenge active limit reached'; END IF;
        SELECT (SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=NEW.authority_scope AND physical_resource_lock_id=NEW.physical_resource_lock_id)
             +(SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=NEW.authority_scope AND physical_resource_lock_id=NEW.physical_resource_lock_id) INTO tuple_count;
        IF tuple_count<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Shared challenge tuple is already active'; END IF;
    END IF;
END
/
CREATE TRIGGER sequential_challenge_admission_update BEFORE UPDATE ON agent_run_sequential_supervised_challenges FOR EACH ROW
BEGIN
    DECLARE active_count BIGINT;
    DECLARE tuple_count BIGINT;
    UPDATE core_write_serialization SET event_head=event_head WHERE singleton=1;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Challenge writer gate is unavailable'; END IF;
    IF NEW.state IN ('prepared','approved') THEN
        SELECT (SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved') AND challenge_id<>OLD.challenge_id)
             +(SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved')) INTO active_count;
        IF active_count>=256 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Shared challenge active limit reached'; END IF;
        SELECT (SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN ('prepared','approved') AND challenge_id<>OLD.challenge_id
                    AND authority_scope=NEW.authority_scope AND physical_resource_lock_id=NEW.physical_resource_lock_id)
             +(SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared','approved')
                    AND authority_scope=NEW.authority_scope AND physical_resource_lock_id=NEW.physical_resource_lock_id) INTO tuple_count;
        IF tuple_count<>0 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20021,MESSAGE_TEXT='Shared challenge tuple is already active'; END IF;
    END IF;
END
/
