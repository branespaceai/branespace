"""Memory's normalized native preparation journal in the selected PostgreSQL DB."""

from branespace.data_layer.postgresql.models.native_vector_journal import LayoutJournal


class MemoryLayoutJournal(LayoutJournal):
    layouts_table = "memory_native_vector_layouts"
    steps_table = "memory_native_vector_steps"
