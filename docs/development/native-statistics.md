# Native statistics

The Settings Overview shows **recorded input and output tokens per UTC day**.
The default period is 30 days; its chart options also offer 7 and 90 days.
Counts include inference and embeddings reported by providers in this workspace.
They are not account billing totals. No provider request is made to load this chart.

Reporting is optional. Older providers and calls without usable counts remain
unreported; partial reports are marked incomplete. A recorded zero is distinct
from no report. Historical counts cannot be recovered from prompts or outputs.
The chart offers retry when Core is unavailable instead of displaying fabricated
zero usage. Refresh reloads the selected period.

## Provider integration

During an admitted `model.infer` or `model.embed` invocation, providers can use
the optional invocation-context method:

```python
report = getattr(context, "record_native_stats", None)
if callable(report):
    report({"ai.tokens.input": input_count, "ai.tokens.output": output_count})
```

Use final per-invocation counts from the provider's response. Do not report
streaming deltas, account totals, estimates, request ids, content or credentials.
Counts must be nonnegative integers, excluding booleans; their sum must fit
JavaScript's exact integer range (`2**53 - 1`). Unknown metric identities and
invalid reports are ignored. A metric's first valid observation wins, so a
repeated report cannot double the count. Missing metrics may be supplied in a
later report during the same invocation. Omitted metrics remain unknown.

For embeddings, report input counts when available and output zero because the
result contains vectors, not generated text. Do not add cached or reasoning
subsets to input/output counts that already include them. Report available
counts before response translation so a subsequent translation failure does
not lose known consumption. Treat this optional callback as best effort: its
absence or failure must not fail or retry generation. The callback is revoked
when the host closes the invocation.

OpenAI adapters map Responses `usage.input_tokens` / `usage.output_tokens` and
embeddings `usage.prompt_tokens`; Ollama adapters map `prompt_eval_count` /
`eval_count`. Protocol parsing stays in each provider repository. The existing
model response contracts and invocation summary fields are unchanged.

## Ownership and persistence

[ADR-168](../adr/decisions/substrate/ADR-168-kernel-owned-native-statistics-and-optional-provider-reporting.md)
governs this boundary. Core owns metric meanings and validation. The host fixes
invocation, caller and provider attribution; providers cannot choose it. One
content-free `kernel.native_stats.recorded` event contains the admitted values.
Events remain canonical; the metric catalog and event observations rebuild the
disposable read projection.

The SQLite projection has three relations in third normal form:

| Relation | Key | Other attributes |
| --- | --- | --- |
| `native_stat_metrics` | Metric identity | Label, unit, numeric kind |
| `native_stat_observations` | Source event; unique invocation identity | No copied provider metadata |
| `native_stat_values` | Source event + metric identity | Numeric value |

Provider attribution and UTC recording time live in the canonical source event.
Daily totals are queries, not stored duplicate facts. A new native metric needs
an explicit Core definition and validation policy, not a provider-specific table
or a new value column. This is not an arbitrary JSON telemetry store.

Business rules and the token summary consume `NativeStatsRepository`, a Core
port. `SQLiteNativeStatsRepository` owns SQL, transactions and projection rows;
the application injects it. A future database adapter can implement the port
without changing the provider callback or chart. No remote database support or
offloading is introduced here. A focused test exercises the summary against a
non-SQLite repository double.

The authenticated, read-only endpoint is
`GET /api/v1/model-token-usage?days=30`, with `Cache-Control: no-store`.
Responses contain recorded totals, daily values and incomplete-call counts.
No raw events, credentials, prompts or outputs are exposed.

## Updating a development workspace

Migration `0063_native_statistics` adds the projection and indexes. Stop Core
and other processes using the home, run `branespace init --home <home>`, then
restart Core. The forward-only upgrade preserves earlier events without
inventing usage. Do not run initialization against a home in active use.

Update the OpenAI/Ollama provider source repositories as well. An installed
provider runs its captured release, so editing source files or restarting Core
alone does not replace it. Follow the exact state-aware replacement commands
printed by Core's source-drift warning, preserving the plugin's prior lifecycle
state. Existing profiles may require the normal provider-update workflow.
See [local development](plugin-workspace-and-local-registry.md) for the stack
and plugin lifecycle commands. New reports begin with the updated runtime.
