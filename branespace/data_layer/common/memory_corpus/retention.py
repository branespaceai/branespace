"""Match plugin-proposed equivalent spellings under the retention writer's scope lock."""

from branespace.kernel.ports.memory.corpus import MemoryCorpusStorageError


def validate_wordings(items, groups):
    if type(groups) is not tuple or len(groups) != len(items):
        raise MemoryCorpusStorageError("Memory wording batch is invalid.")
    for item, group in zip(items, groups, strict=True):
        if (
            type(group) is not tuple
            or not 1 <= len(group) <= 8
            or any(type(text) is not str or not 1 <= len(text) <= 8192 for text in group)
            or item.proposition not in group
        ):
            raise MemoryCorpusStorageError("Memory equivalent wordings are invalid.")


def new_items(store, key, generation, items, groups):
    matches = {}
    if generation is not None:
        parameters = []

        def bind(value):
            parameters.append(value)
            return store._wording_bind.format(len(parameters))

        columns = []
        for index, group in enumerate(groups):
            predicate = " OR ".join(store._wording_equals.format(bind(text)) for text in group)
            columns.append(f"MAX(CASE WHEN {predicate} THEN 1 ELSE 0 END) AS matched_{index}")
        statement = (
            f"SELECT {', '.join(columns)} FROM memory_corpus_items i "
            "JOIN memory_corpus_revisions r ON r.scope_key=i.scope_key AND r.memory_id=i.memory_id "
            "AND r.revision=i.current_revision JOIN memory_corpus_vectors v ON v.scope_key=i.scope_key "
            "AND v.memory_id=i.memory_id AND v.revision=i.current_revision "
            f"WHERE i.scope_key={bind(key)} AND v.generation_pin={bind(generation.generation_pin)} "
            "AND NOT EXISTS (SELECT 1 "
            "FROM memory_corpus_tombstones d WHERE d.scope_key=i.scope_key AND d.memory_id=i.memory_id)"
        )
        matches = store._wording_matches(statement, tuple(parameters))
    retained = []
    represented = set()
    for index, (item, group) in enumerate(zip(items, groups, strict=True)):
        if not matches.get(f"matched_{index}") and represented.isdisjoint(group):
            retained.append(item)
        represented.update(group)
    return tuple(retained)
