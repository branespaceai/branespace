"""Native PostgreSQL Memory corpus statements, never exposed as a plugin SQL facet."""

from contextlib import contextmanager

from branespace.data_layer.memory_corpus.store import SelectedMemoryCorpusStore


class PostgreSQLMemoryCorpusStore(SelectedMemoryCorpusStore):
    _encode = staticmethod(bytes)
    _decode = staticmethod(bytes)

    def _scope(self, key):
        return self._row(
            "SELECT plugin_id,memory_scope_id FROM memory_corpus_scopes WHERE scope_key=%s", (key,)
        )

    def _insert_scope(self, key, owner):
        self._execute(
            (
                "INSERT INTO memory_corpus_scopes(scope_key, plugin_id, memory_scope_id, write_revision) VALUES "
                "(%s, %s, %s, 0)"
            ),
            (key, owner.plugin_id, owner.memory_scope_id),
        )

    def _lock_scope(self, key):
        self._execute(
            "UPDATE memory_corpus_scopes SET write_revision=write_revision+1 WHERE scope_key=%s",
            (key,),
        )

    def _active_generation(self, key):
        return self._row(
            (
                "SELECT g.generation_pin, g.desired_settings_revision, s.* FROM memory_corpus_active a JOIN "
                "memory_corpus_generations g ON g.scope_key=a.scope_key AND g.generation_pin=a.generation_pin "
                "JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE a.scope_key=%s"
            ),
            (key,),
        )

    def _high_water(self, key):
        return self._row(
            (
                "SELECT COALESCE(MAX(mutation_sequence), 0) AS high_water FROM memory_corpus_retentions WHERE "
                "scope_key=%s"
            ),
            (key,),
        )["high_water"]

    def _observation(self, key, observation_id):
        return self._row(
            (
                "SELECT o.operation_binding_digest, o.causal_exclusion_id, o.disposition, r.generation_pin, "
                "r.proposition_count FROM memory_corpus_observations o LEFT JOIN memory_corpus_retentions r ON "
                "r.scope_key=o.scope_key AND r.observation_id=o.observation_id WHERE o.scope_key=%s AND "
                "o.observation_id=%s"
            ),
            (key, observation_id),
        )

    def _insert_observation(self, key, observation):
        self._execute(
            (
                "INSERT INTO memory_corpus_observations(scope_key, observation_id, operation_binding_digest, "
                "causal_exclusion_id, disposition) VALUES (%s, %s, %s, %s, 'reserved')"
            ),
            (
                key,
                observation.observation_id,
                observation.operation_binding_digest,
                observation.causal_exclusion_id,
            ),
        )

    def _finish_observation(self, key, observation_id, disposition):
        self._execute(
            (
                "UPDATE memory_corpus_observations SET disposition=%s WHERE scope_key=%s AND observation_id=%s "
                "AND disposition='reserved'"
            ),
            (disposition, key, observation_id),
        )

    def _retained_rows(self, key, observation_id):
        return self._rows(
            (
                "SELECT r.memory_id, r.revision, r.proposition_text, r.proposition_ordinal, v.vector_data FROM "
                "memory_corpus_revisions r JOIN memory_corpus_retentions t ON t.scope_key=r.scope_key AND "
                "t.observation_id=r.observation_id JOIN memory_corpus_vectors v ON v.scope_key=r.scope_key AND "
                "v.memory_id=r.memory_id AND v.revision=r.revision AND v.generation_pin=t.generation_pin WHERE "
                "r.scope_key=%s AND r.observation_id=%s ORDER BY r.proposition_ordinal"
            ),
            (key, observation_id),
        )

    def _space(self, digest):
        return self._row("SELECT * FROM relevance_vector_spaces WHERE space_digest=%s", (digest,))

    def _insert_space(self, values):
        self._execute(
            (
                "INSERT INTO relevance_vector_spaces(space_digest, provider_id, provider_plugin_id, "
                "provider_artifact_digest, model_id, revision_kind, revision_id, dimensions, "
                "query_preprocessing_id, document_preprocessing_id, normalization) VALUES (%s, %s, %s, %s, %s, "
                "%s, %s, %s, %s, %s, %s)"
            ),
            values,
        )

    def _insert_generation(self, key, generation, observation_id):
        self._execute(
            (
                "INSERT INTO memory_corpus_generations(scope_key, generation_pin, space_digest, "
                "desired_settings_revision, origin_observation_id) VALUES (%s, %s, %s, %s, %s)"
            ),
            (
                key,
                generation.generation_pin,
                generation.vector_space.digest,
                generation.desired_settings_revision,
                observation_id,
            ),
        )

    def _activate_generation(self, key, pin):
        self._execute(
            "INSERT INTO memory_corpus_active(scope_key,generation_pin) VALUES (%s,%s)", (key, pin)
        )

    def _insert_retention(self, key, observation_id, pin, count):
        self._execute(
            (
                "INSERT INTO memory_corpus_retentions(scope_key, observation_id, generation_pin, "
                "proposition_count) VALUES (%s, %s, %s, %s)"
            ),
            (key, observation_id, pin, count),
        )

    def _insert_items(self, key, observation_id, pin, items):
        self._many(
            (
                "INSERT INTO memory_corpus_revisions(scope_key, memory_id, revision, observation_id, "
                "proposition_ordinal, proposition_text) VALUES (%s, %s, %s, %s, %s, %s)"
            ),
            tuple(
                (key, item.memory_id, item.revision, observation_id, ordinal, item.proposition)
                for ordinal, item in enumerate(items)
            ),
        )
        self._many(
            "INSERT INTO memory_corpus_items(scope_key,memory_id,current_revision) VALUES (%s,%s,%s)",
            tuple((key, item.memory_id, item.revision) for item in items),
        )
        self._many(
            (
                "INSERT INTO memory_corpus_vectors(scope_key, generation_pin, memory_id, revision, vector_data) "
                "VALUES (%s, %s, %s, %s, %s)"
            ),
            tuple(
                (key, pin, item.memory_id, item.revision, self._encode(item.vector_f32le))
                for item in items
            ),
        )

    def _page(self, key, pin, high_water, exclusion, after, limit):
        return self._rows(
            (
                "SELECT t.mutation_sequence, o.causal_exclusion_id, r.memory_id, r.revision, r.proposition_text, "
                "v.vector_data FROM memory_corpus_revisions r JOIN memory_corpus_items i ON "
                "i.scope_key=r.scope_key AND i.memory_id=r.memory_id AND i.current_revision=r.revision JOIN "
                "memory_corpus_retentions t ON t.scope_key=r.scope_key AND t.observation_id=r.observation_id "
                "JOIN memory_corpus_observations o ON o.scope_key=r.scope_key AND "
                "o.observation_id=r.observation_id JOIN memory_corpus_vectors v ON v.scope_key=r.scope_key AND "
                "v.memory_id=r.memory_id AND v.revision=r.revision WHERE r.scope_key=%s AND v.generation_pin=%s "
                "AND t.mutation_sequence<=%s AND o.causal_exclusion_id<>%s AND (t.mutation_sequence>%s OR "
                "(t.mutation_sequence=%s AND r.memory_id>%s)) ORDER BY t.mutation_sequence, r.memory_id LIMIT %s"
            ),
            (key, pin, high_water, exclusion, after[0], after[0], after[1], limit),
        )

    def _row(self, statement, values):
        rows = self._rows(statement, values)
        return rows[0] if rows else None

    def _rows(self, statement, values):
        cursor = self._connection.execute(statement, values)
        return tuple(cursor.fetchall())

    def _execute(self, statement, values=()):
        self._connection.execute(statement, values)

    def _many(self, statement, values):
        with self._connection.cursor() as cursor:
            cursor.executemany(statement, values)

    @contextmanager
    def _atomic(self):
        self._execute("SAVEPOINT memory_corpus_batch")
        try:
            yield
        except BaseException:
            self._execute("ROLLBACK TO memory_corpus_batch")
            self._execute("RELEASE memory_corpus_batch")
            raise
        else:
            self._execute("RELEASE memory_corpus_batch")
