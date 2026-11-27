"""Fixed native query owners for projection-operation current facts."""

from branespace.data_layer.common.transactions.fact_readers import MAX_FACT_ROWS, FactComponents

MAX_CURRENT_ROWS = MAX_FACT_ROWS


class CurrentComponents(FactComponents):
    def __init__(self, dialect, *, facts=None):
        if facts is None:
            super().__init__(dialect)
        else:
            if type(facts) is not FactComponents or facts.dialect != dialect:
                raise ValueError("Projection acquisition has another native adapter.")
            self.__dict__.update(facts.__dict__)
        if dialect == "sqlite":
            from branespace.data_layer.sqlite.relevance.projections import (
                operation_current as operation,
            )
        elif dialect == "postgresql":
            from branespace.data_layer.postgresql.relevance import projection_records as operation
        elif dialect == "mysql":
            from branespace.data_layer.mysql.relevance import projection_records as operation
        elif dialect == "oracle":
            from branespace.data_layer.oracle.relevance import projection_records as operation
        elif dialect == "sqlserver":
            from branespace.data_layer.sqlserver.relevance import projection_records as operation
        else:
            raise ValueError("Projection acquisition adapter is unavailable.")
        self.operation_parts = (
            operation.query_parts
            if dialect == "sqlite"
            else operation.current_operation_query_parts
        )
        self.operation_decode = (
            operation.decode_records
            if dialect == "sqlite"
            else operation.decode_current_operation_records
        )
