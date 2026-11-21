CREATE PROCEDURE core_complete_model_move(IN facts JSON, IN nodes JSON, IN links JSON, IN owners JSON,
                                         IN transition_doc JSON)
SQL SECURITY INVOKER MODIFIES SQL DATA
BEGIN
    CALL core_write_ordered_graph(facts,nodes,links,owners);
    CALL core_sequential_move(transition_doc);
END
/
