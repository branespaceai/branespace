# Skills as plugins

This guide describes the R&D implementation governed by Accepted [ADR-006](../adr/decisions/extensions/ADR-006-plugin-supply-chain-staging-and-activation.md).
It is not release qualification evidence. Use matching development Core and
Agentic Engine sources; an installed release does not gain these changes merely
because the source files changed.

## Use skills in the Web Shell

Open **System → Settings → Plugins Manager**, then the **Skills** section.
**New skill** opens a `SKILL.md` editor.
**Import folder** preserves a portable skill's instructions, scripts, references,
and assets; a folder containing several independent skill folders produces one
plugin containing those skills. **Import SKILL.md** imports instructions alone.
Files must belong to a skill folder; remove unrelated repository files first.

Installation wraps the files in an ordinary plugin, installs, enables, and
activates it. Enabled skills are automatically available across current Agent
Profiles. There is no extra Profile membership setting. The Agent sees names and
descriptions and can read a matching skill's instructions when needed.

Use `$review` anywhere in a message, or start a message with `/review`. Both
markers open the same keyboard-accessible picker. Arrow keys select a suggestion;
Enter or Tab inserts it without submitting the message. If multiple plugins
declare `review`, use `$plugin.id:review` or `/plugin.id:review`; the picker inserts
that qualified identity when necessary. Unknown or ambiguous explicit names
reject turn submission with an actionable error. Code examples, escaped `$`,
monetary values, and ordinary filesystem paths do not invoke skills.

**Open** edits a managed skill plugin; **Copy** creates an independent local
plugin. Supporting resources and other skills in the same package are preserved
when editing one `SKILL.md`. Saving creates a new plugin version and activation.
Disable the owning plugin in the ordinary Plugins inventory to remove its skills
from future Runs. Re-enable and activate it there to restore availability.
Managed instruction-only changes require no runtime restart.

An active Run retains its admitted catalog and exact resource revision through
edits and disablement. New Runs see the current enabled catalog. Skills work in
the current native and function-tool conversation Agent profiles. Legacy
single-move compatibility profiles and generic non-conversation Runs do not
receive ambient skills.

## Author a plugin containing skills

Portable files follow the [Agent Skills format](https://agentskills.io/specification):

```markdown
---
name: review
description: Review the current code change for correctness and regressions.
---

Read the current change and its relevant callers. Explain concrete defects
and run the smallest meaningful checks. Consult references/checklist.md
when it is relevant to the current task.
```

The existing plugin manifest gains one optional `skills` array. Declare all
resource files in `runtime_artifacts`; relative references inside the skill are
resolved from its own folder.

```json
{
  "id": "example.review",
  "name": "Review skills",
  "version": "0.1.0",
  "type": "skill",
  "entrypoints": {},
  "capabilities": {"provides": [], "requires": []},
  "brane_types": [],
  "relation_types": [],
  "event_types": [],
  "projections": [],
  "streams": [],
  "migrations": [],
  "settings_schema": {},
  "skills": [{
    "name": "review",
    "description": "Review the current code change for correctness and regressions.",
    "path": "skills/review/SKILL.md"
  }],
  "runtime_artifacts": [
    "skills/review/SKILL.md",
    "skills/review/references/checklist.md"
  ]
}
```

A skill-only plugin needs no executable entrypoint, capability or separate SDK.
Discovery reads declarations without running scripts. Staging rejects symlinks,
path traversal, missing declared files, and inconsistent frontmatter.
Activation checks the whole manifest. Adding `connection_types` to the example
above passes discovery but fails activation with `entrypoints must not be empty`.
Skill-only and connection-only packages are separate cases under ADR-006.

For authenticated work, have the skill describe a separately authorized tool.
An executable plugin can package both the tool and the instructions. Its
connection declaration alone grants neither the skill nor the tool access to a
key. Keep credentials out of skill files, examples, and command arguments.

**System → Modules** requires a loaded runtime for credential entry. It can
create a missing default when exactly one secret is required and the connection
accepts empty settings. Use **Connections** for initial setup with multiple
required secrets or required account settings.
See [connection custody](../adr/decisions/governance/ADR-005-settings-connections-secrets-and-oauth.md)
and [supported tool authentication](../adr/decisions/agents/ADR-014-agent-tool-broker-mcp-media-and-files.md).

Current limits: 64 skills per plugin, 128 enabled skills in a Run catalog,
16 explicit selections per turn, 256 resource files and 8 MiB per skill package,
1 MiB per resource file, and 64 KiB for `SKILL.md`. A Run can read up to 32
resources and 256 KiB of text, with at most 64 KiB per text read. Split long
instructions into relevant supporting resources. YAML aliases and anchors are
not accepted. Other portable metadata is retained in the original bytes;
host-specific fields do not imply corresponding Branespace behavior.

## Engine context and provenance

Current conversation workers can use the optional
`branespace.plugin_api.runtime.agent_skills_v1.AgentSkillsContextV1` protocol:
`skill_catalog()` returns descriptors and resolved explicit selections;
`read_skill_resource(skill_id=..., path="SKILL.md")` reads one admitted resource.
Both native and function-tool workers use the same bounded resource custody.
Existing model request packages and public conversation metadata remain unchanged.

The first-party engine loads explicit selections before its first model call.
For automatic selection and references, its private `skill.read` action requests
progressive disclosure. Skill guidance precedes the current user goal. It cannot
reactivate a previous task or replace the current request. Supporting files are
materialized under the Run's input workspace; importing or reading a script does
not execute it. Binary resources are available through those materialized files.

Core records `agent_run.skill_catalog.v1` and `agent_run.skill_read.v1` events,
with skill-context branes linked to the Run through `agent_run.skill_context`.
Receipts identify the skill, exact artifact revision, resource path and digest,
size, and explicit or Agent selection. They do not retain instruction text,
descriptions, model prompts, or private resource contents. A read receipt proves
admission of that resource read, not that a model followed every instruction or
that a later effect succeeded.

Installing or selecting a skill grants no MCP, OAuth, computer, network, or
credential authority. Imported `allowed-tools` is metadata. Existing model-egress
authorization and exact tool grants and approvals still apply. Enabled skill text
may be supplied to the selected model as needed for the Run.
