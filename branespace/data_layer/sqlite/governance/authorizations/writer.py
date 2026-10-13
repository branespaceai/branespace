"""One connection's reusable canonical replay between confirmed OAuth writes."""

from contextlib import contextmanager

from branespace.kernel.ports.external_authorizations.ceremonies import AuthorizationCeremonyConflict


class SQLiteAuthorizationWriter:
    """Cache one replay, never authority, while this connection's database is unchanged."""

    def __init__(self, connection):
        self._db = connection
        self._version = self._replay = None

    def _database_version(self):
        return (
            self._db.total_changes,
            self._db.execute("PRAGMA main.data_version").fetchone()[0],
            self._db.execute("PRAGMA main.schema_version").fetchone()[0],
        )

    @contextmanager
    def transaction(self, journal):
        if journal._db is not self._db:
            raise AuthorizationCeremonyConflict
        try:
            # BEGIN IMMEDIATE fixes the snapshot before comparing versions.
            # data_version is meaningful only on this same open connection.
            with journal._transactions.transaction() as scope, journal.coherent_reads(scope):
                if self._version == self._database_version():
                    journal._read_cache = self._replay
                yield scope
                replay, version = journal._read_cache, self._database_version()
            # Retain only after COMMIT is confirmed. Rollback (including a
            # failed COMMIT) must never publish an uncommitted cached snapshot.
            self._replay, self._version = replay, version
        except BaseException:
            self._replay = self._version = None
            raise
