"""One connection's explicit transaction scope for OAuth commands."""

from contextlib import contextmanager

from branespace.kernel.ports.external_authorizations.ceremonies import AuthorizationCeremonyConflict


class SQLiteAuthorizationWriter:
    """Keep command scope explicit; current facts belong to the projection owner."""

    def __init__(self, connection):
        self._db = connection

    @contextmanager
    def transaction(self, journal):
        if journal._db is not self._db:
            raise AuthorizationCeremonyConflict
        # The owning unit of work preserves rollback and uncertain-commit
        # semantics. No history or authority survives this transaction here.
        with journal._transactions.transaction() as scope, journal.coherent_reads(scope):
            yield scope
