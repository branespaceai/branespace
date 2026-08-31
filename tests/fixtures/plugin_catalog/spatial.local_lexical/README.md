# Local lexical spatial semantics conformance fixture

This directory is a test-only mirror of the externally owned
`ai.branespace.spatial.local_lexical` plugin. It exists only so a clean Core
checkout can exercise the frozen ADR-140/ADR-151 v1 contracts and the additive
ADR-155 whole-conversation v2 snapshot boundary. The v2 fixture keeps only
bounded, process-local lexical evidence and exposes no durable state or I/O. It
is not a product plugin source root and must not be shipped or discovered by
normal Branespace startup.
