# ADR-168: Kernel-Owned Native Statistics And Optional Provider Reporting

Date: 2026-09-21

## Status

Accepted

Clarified 2026-10-04 on the owner's instruction: durable conversation turns may
project the sum of their Agent Run's host-correlated model-inference observations.
This adds a read projection, not a second reporting or billing contract.

Amends: ADR-004, ADR-074, ADR-079, ADR-081

The optional context below extends ADR-004/074's membrane without adding an
import facade or authority. It changes ADR-079's exclusion of normalized usage
only through separate observations, and ADR-081's provider-local normalization
rule only through the same numeric reporting boundary. Existing model packages,
empty response `usage` and terminal `usage_summary` fields remain immutable.

## Context

The local Overview needs daily token counts across interchangeable providers.
Tokens are a native unit of AI work, but recording them is not a condition of
being an inference or embedding provider. A provider-specific database would
fragment history and require the Shell to understand each adapter. A table with
one column per statistic would couple persistence to today's token chart.

This is a Core primitive: the host must validate shared metric meanings, fix
attribution to admitted operations, retain local durable facts and project them
consistently across independent providers. OpenAI and Ollama are current
consumers; the boundary does not depend on either protocol or vendor. The
Kernel retains only generic numeric definitions and observations. Protocol
parsing and wire names remain plugin-local.

## Decision

Core owns an immutable, versioned catalog of native metric definitions, a
closed observation contract, and local read projections. Each definition has
an identity, display label, unit and numeric kind. An identity's meaning cannot
be reinterpreted. Further metrics require explicit Core admission; providers
cannot invent native definitions or smuggle arbitrary JSON into statistics.
No remote telemetry, accounting, quotas or model-run authorization is added.

The first native metrics are `ai.tokens.input` and `ai.tokens.output`, both
nonnegative integer token counts for an individual `model.infer` or
`model.embed` invocation. Counts and their displayed sums are bounded by
2**53 - 1 for exact transport to the Shell. Cached/reasoning tokens already
included in provider totals are not added again. Embeddings may report output
zero because they generate vectors rather than text tokens. Unavailable
counts remain absent; Core never estimates usage from content or treats a
missing metric as an observed zero.

An admitted invocation context may expose
`record_native_stats({metric_id: value, ...})`. Reporting is optional and cannot
affect provider eligibility or require changes to old implementations. Core
accepts only catalog metrics valid for the selected capability. Definitions
are generic; every provider uses the same method. The host, not the provider,
supplies invocation, caller, capability and provider attribution. The context
is operation-scoped and revoked after execution. It grants no ledger writer,
registry writer, SQL, provider selection or effect authority.

Each metric is a final per-invocation observation, not a running counter or
delta. Repeating an already reported metric cannot increase consumption. A
provider may supply the other metrics in a later call during the same
operation. Values are validated before retention; unknown or invalid values
are not recorded. A missing metric remains unknown even if another is present.

The host appends at most one `kernel.native_stats.recorded` event from
`kernel.native_stats` for an invocation. Its closed version-1 payload is
`schema_version`, `invocation_id`, `caller_plugin_id`, `capability_name`,
`provider_id`, `provider_plugin_id`, and `metrics` (a bounded mapping of known
metric identities to validated numeric values). No prompt, output, credential,
native response, provider request id or price is retained. Attribution follows
the admitted host invocation, and consumption time is the host's recording
time, in UTC.

Observation is independent of success: valid provider counts can precede a
later response-translation failure. Missing responses, process termination,
unsupported reporting or recording failure can leave usage unknown. Metrics
must not fail or retry the model operation. An uncertain local append is not
retried. Existing started/terminal events and worker protocols are unchanged.

## Persistence And Projection

Core metric rules and aggregation policy consume a repository port, without
database, SQL or filesystem dependencies. The application composes the current
SQLite adapter. SQL, migrations, transactions and row projections belong only
to the data layer; a different backend can implement the same port without
changing provider reporting or the Shell. This decision adds no remote database
implementation or network authority.

Events remain canonical under ADR-002. A Core-owned SQLite projection uses:

- metric definitions, keyed by immutable metric identity;
- observations, keyed by source event with an alternate unique invocation key;
- observation values, keyed by observation event and metric identity.

These relations are in third normal form. Values depend on the whole
observation/metric key; units, labels and numeric kinds belong only to metric
definitions. Provider attribution and timestamp remain in the source event,
rather than being copied into each value. Derived totals and daily buckets are
queries, not extra authoritative columns. A new numeric statistic does not
need a new value column, provider-specific table or independent durable object.

Foreign keys and source-event guards constrain projection rows. Event append
and projection updates share a transaction. The projection can be rebuilt
from accepted events plus the immutable Core definition catalog; rebuilding
neither executes providers nor rewrites history. Existing homes receive an
ordinary forward-only migration under ADR-001.

Read projections distinguish recorded counts, missing metrics and unavailable
storage. Token views compare observations with model-started facts to disclose
incomplete coverage. Historical calls cannot be backfilled from content. The
authenticated local Overview reports daily inference/embedding tokens, not
provider-account bills, image/search costs or a completeness guarantee.

For a conversation turn, Core joins its exact Agent invocation, Job and Run to
canonical model-inference intent and started facts. Every distinct child model
invocation contributes at most once, including unsuccessful calls with reported
usage. Single-call inference and multi-round Agent engines use the same optional
provider reporting boundary; an engine need not repeat its children's totals.
The turn projection exposes reported input/output totals and call coverage.
Partial reports remain explicitly partial, genuine reported zero stays zero,
and absent counts or unavailable storage never become zero. These are observed
model-inference tokens, not a measure of intelligence or monetary cost. Separate
routing classification, embedding, and other Jobs are outside this exact Run.
Existing normalized relations and identity indexes supply the projection;
neither persisted turn totals nor a schema migration is required.

## Alternatives

Provider-local statistics preserve adapter independence but fragment a native
cross-provider concept and cannot safely own invocation attribution. Widening
model response packages would break immutable contracts and make optional
observability a new model compatibility requirement. A token-specific table
is simpler initially but requires schema changes for each new metric. Keeping
only unindexed events avoids projection tables but makes repeated daily
aggregation scale with the complete event history. Deferral leaves the
requested Overview unable to show real consumption.

The chosen small catalog and normalized projection keep one Core-owned
meaning while preserving optional, protocol-local reporting.

## Consequences

Usage persists locally across process and browser restarts and can aggregate
any conforming provider. Providers without reporting continue working. Totals
are observations rather than billing evidence, and genuine gaps remain visible.
Metric meaning must be admitted deliberately; this is not an arbitrary telemetry
payload channel or a promise to support every future aggregation type.
