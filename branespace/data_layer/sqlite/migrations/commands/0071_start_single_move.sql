-- Both operations run inside the caller's transaction, including installed row triggers.
CREATE TRIGGER single_move_initialize INSTEAD OF INSERT ON single_move_commands
WHEN NEW.action='initialize' BEGIN
    INSERT INTO single_move_commands(action,command) VALUES ('allocate',NEW.command);
    INSERT INTO single_move_commands(action,command) VALUES ('start',NEW.command);
END;
