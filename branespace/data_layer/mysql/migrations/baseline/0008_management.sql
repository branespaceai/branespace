-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE managed_namespace_history (
    revision BIGINT AUTO_INCREMENT PRIMARY KEY,
    store_id VARCHAR(36) NOT NULL,
    history_id VARCHAR(36) NOT NULL,
    generation BIGINT NOT NULL CHECK (generation>=0),
    phase VARCHAR(9) NOT NULL CHECK (phase IN ('ready','draining','migrating','recovery')),
    schema_checksum VARCHAR(64) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TABLE managed_migration_steps (
    revision BIGINT AUTO_INCREMENT PRIMARY KEY,
    step_id LONGTEXT NOT NULL,
    checksum VARCHAR(64) NOT NULL,
    outcome VARCHAR(7) NOT NULL CHECK (outcome IN ('started','applied'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
CREATE TRIGGER managed_history_immutable_upd BEFORE UPDATE ON managed_namespace_history FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20033,MESSAGE_TEXT='Managed namespace history is append only';
END
/
CREATE TRIGGER managed_history_immutable_del BEFORE DELETE ON managed_namespace_history FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20033,MESSAGE_TEXT='Managed namespace history is append only';
END
/
CREATE TRIGGER managed_steps_immutable_upd BEFORE UPDATE ON managed_migration_steps FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20033,MESSAGE_TEXT='Managed migration history is append only';
END
/
CREATE TRIGGER managed_steps_immutable_del BEFORE DELETE ON managed_migration_steps FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20033,MESSAGE_TEXT='Managed migration history is append only';
END
/
