"""Fixed dispatch into the existing five native checkpoint reducers."""


def settle_checkpoint(session, command, facts, *, dialect):
    if dialect == "sqlite":
        from branespace.data_layer.sqlite.relevance.projections import _operations as operations
    elif dialect == "postgresql":
        from branespace.data_layer.postgresql.relevance import projection_operations as operations
    elif dialect == "mysql":
        from branespace.data_layer.mysql.relevance import projection_operations as operations
    elif dialect == "oracle":
        from branespace.data_layer.oracle.relevance import projection_operations as operations
    elif dialect == "sqlserver":
        from branespace.data_layer.sqlserver.relevance import projection_operations as operations
    else:
        raise ValueError("Projection command adapter is unavailable.")
    record, operation = command.record, command.operation
    extra = {} if dialect in ("sqlite", "postgresql") else {"transactions": session.transactions}
    return operations.advance_checkpoint(
        session._connection,
        current=facts.durable,
        _observed_job=facts.job,
        expected_acquisition_generation=record.acquisition_generation,
        expected_checkpoint_revision=record.checkpoint.revision,
        expected_target_revision=record.checkpoint.target_revision,
        operation_id=operation.operation_id,
        operation_kind=operation.operation_kind,
        batch_digest=operation.batch_digest,
        indexed_through_revision=command.indexed_through_revision,
        coverage=command.coverage,
        ranking_descriptor=record.ranking_descriptor,
        provider_receipt_digest=command.provider_receipt_digest,
        now=command.now,
        **extra,
    )
