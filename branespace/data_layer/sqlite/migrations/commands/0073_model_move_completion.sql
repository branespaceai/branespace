CREATE VIEW model_move_completions(facts,nodes,links,owners,transition_doc)
AS SELECT NULL,NULL,NULL,NULL,NULL WHERE 0;

CREATE TRIGGER complete_model_move INSTEAD OF INSERT ON model_move_completions
BEGIN
    INSERT INTO ordered_graph_commands(facts,nodes,links,owners) VALUES (NEW.facts,NEW.nodes,NEW.links,NEW.owners);
    INSERT INTO sequential_move_commands(command) VALUES (NEW.transition_doc);
END;
