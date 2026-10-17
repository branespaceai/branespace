"""Memory-specific protected projections of the shared canonical DDL protocol."""

from branespace.data_layer.oracle.models.native_vector_journal import LayoutJournal


class MemoryLayoutJournal(LayoutJournal):
    layouts_table = "memory_native_vector_layouts"
    steps_table = "memory_native_vector_steps"
