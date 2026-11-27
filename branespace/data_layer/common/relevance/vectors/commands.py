"""Vector and journal operations use the shared fixed-repository boundary."""

from contextlib import contextmanager

from branespace.data_layer.common.transactions.phase import repository_write as projection_write
from branespace.kernel.ports.relevance.message_vectors import MessageVectorStorageError
from branespace.kernel.ports.relevance.projection_generations import ProjectionGenerationError

__all__ = ("projection_write", "vector_publication")


@contextmanager
def vector_publication(store, scope):
    """Expose artifact failures through the message/record publication contract."""
    with projection_write(store, scope):
        try:
            yield
        except ProjectionGenerationError as exc:
            raise MessageVectorStorageError(str(exc)) from exc
