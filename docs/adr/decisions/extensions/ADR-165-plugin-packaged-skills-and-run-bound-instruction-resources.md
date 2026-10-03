# ADR-165: Plugin-Packaged Skills And Run-Bound Instruction Resources

Date: 2026-09-09

## Status

Accepted

Amended by ADR-159 on 2026-10-02 only for additive unified-callable v4 model
presentation and correlation. Existing role ownership, approvals, grants, limits,
byte custody and historical packages retain their meanings.

Accepted after the owner approved plugin-packaged portable skills, automatic
availability across Profiles, explicit `$` and `/` invocation, and implementation
in R&D mode. Acceptance does not claim implementation or release qualification.

Amends: ADR-004, ADR-007, ADR-012, ADR-118, ADR-123, ADR-147, ADR-159

## Context

The Web Shell and both current conversation Agent lanes need reusable procedures
without another package manager, SDK, permission system, or durable object model.
The existing plugin lifecycle already separates inert discovery, exact activation,
staged bytes, and execution. Skills require instruction content, not an executable
provider for each Markdown document.

The admission gate is met: actual Shell and Agent consumers require the feature;
resource identity, disclosure, and execution ownership are durable boundaries;
separate skill packages, executable wrappers, plugin contributions, and deferral
are materially different alternatives. This cross-boundary choice cannot be
reduced to a clarification of any one existing owner. It is independent of a UI
layout or endpoint. The affected plugin, worker, conversation, and authority
anchors are named above.

## Decision

A plugin may declare one or more skills with bounded names, descriptions, and
relative `SKILL.md` paths. Their instructions, references, scripts, and assets
belong to its declared artifact set and use existing exact artifact staging.
A skill-only plugin needs no Python entrypoint. Reading or installing a skill
never imports or executes its scripts. Portable skill files retain their original
bytes; import and authoring produce the surrounding ordinary plugin package.

Normal skill installation enables and activates that package through the existing
plugin commands. Enabled, currently activated skills are available to all current
conversation Profiles without per-Profile membership or enablement. Disabling the
owning plugin excludes its skills from subsequent Run snapshots. This is resource
availability, not a new capability grant or an instruction to run every skill.

The Shell offers `$name` references and leading `/name` commands, with one shared
catalog and autocomplete. Qualified `plugin.id:name` references disambiguate equal
names. Core resolves explicit references against the admitted catalog; quoted
code, escaped markers, monetary values, and ordinary paths are not invocations.
An unavailable or ambiguous explicit skill is an actionable error, not permission
to substitute another skill or silently ignore the request.

Each conversation Run receives one bounded catalog snapshot. Descriptors identify
the plugin, skill, and exact artifact revision. Full instructions are read only for
explicitly selected skills or when the Agent chooses a relevant skill. Supporting
resources are read on demand from that same revision and skill root. Updates do
not replace an active Run's snapshot. Reads cannot escape the declared resource
set, follow source symlinks, select another installed version, or discover private
files. Resource materialization for existing computer tools stays within the Run's
operation workspace and does not execute anything.

Core owns admission, immutable resource custody, bounded worker delivery, and
durable content-free selection/read provenance linked to the Run and skill branes.
The engine plugin owns matching, progressive disclosure, instruction framing, and
model context order. It accesses only narrow Run-bound catalog/read callbacks;
there is no generic invoker or cross-plugin runtime import. A versioned optional
SDK context extension admits those callbacks for current conversation workers.
Existing public request schemas, model contracts, tool bindings, and historical
execution packages retain their bytes. Generic non-conversation Runs receive no
ambient skill catalog.

The current submitted turn remains the sole operative goal. Skill text is workflow
guidance for that turn, cannot elevate itself above the user or host policy, and
cannot reactivate old work. Skill metadata, including imported `allowed-tools`,
is not effect authority. Model disclosure follows the selected model's existing
authorization; computer, MCP, OAuth, and other effects retain their exact grants,
approvals, and uncertain-outcome rules. Skill content is private local data until
the enabled skill is made available to the selected Agent/model for a Run.

Skill identity and usage use branes, typed relations, and durable events. Catalogs
and management UI are projections over existing plugin lifecycle and artifact
identity, not a competing skills database. Editing creates a new plugin revision;
editing an imported skill may produce an independent local copy.

## Consequences

The existing plugin SDK and management lifecycle remain the distribution path.
Users can create or import Markdown skills without writing a runtime provider.
Model context stays bounded and relevant, and Run inspection can identify the
instruction revision selected or read without retaining private prompt payloads.

Import compatibility does not guarantee every third-party script or host-specific
instruction can run. Missing tools or runtimes remain explicit compatibility
limitations. No installation grants arbitrary execution, and no successful skill
read proves a subsequent action succeeded.
