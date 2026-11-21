CREATE PROCEDURE core_start_single_move(IN command_doc JSON)
SQL SECURITY INVOKER MODIFIES SQL DATA
BEGIN
    CALL core_single_move('allocate',command_doc);
    CALL core_single_move('start',command_doc);
END
