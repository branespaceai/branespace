# branespace.ai — Vision and Engineering Philosophy

> **Fully modular and personal AI operating space for agentic, multimodal human-machine collaboration.**

This document owns the enduring product vision and engineering philosophy of
branespace. It describes why the system exists and the principles that should
remain true as its implementation evolves. Accepted architecture decision
records govern concrete architectural choices.

## Why branespace exists

Computing is still organized around applications, files, feeds, and isolated
accounts. AI has the potential to change the paradigm of how the computers are
used, but traditional AI conversational interfaces largely inherited the
same fragmentation. Human intent lives in one place, conversations in another,
artifacts somewhere else, and the actions of agents behind provider-specific
interfaces. Context disappears between sessions. Memory is often invisible.
Long-running work is difficult to inspect. Tools, models, people, and devices
remain separate systems even when they are participating in the same human
purpose.

As AI becomes more agentic, multimodal, and embodied, this fragmentation becomes
more than an inconvenience. A chat transcript is not an adequate representation
of an ongoing collaboration, and an opaque automation is not an adequate basis
for trust. People need continuity across conversations, models, tools, and
devices without surrendering ownership or understanding of their own digital
environment.

branespace exists to provide that continuity. It is a local-first semantic
substrate in which human intent, conversations, memories, artifacts, agents,
software tools, and physical-world devices can become persistent, connected,
visible, and governable parts of one personal operating space.

“Operating space” is deliberate. branespace is not intended to replace a
conventional operating system, and it is not merely another application inside
one. It is the layer in which meaning, identity, relationships, provenance, and
authority can persist across applications and forms of intelligence. It gives
people a place in which AI work can accumulate coherently instead of dissolving
into disconnected sessions.

## The north star

Designed for the agentic, multimodal, and embodied AI era, branespace organizes
human intent, AI agents, software tools, and physical-world devices into a
connected semantic space of persistent objects called **branes**. A spatial GUI
is one important projection of that world, making conversations, memory,
artifacts, agents, and devices visible together without becoming the source of
their durable truth.

branespace is therefore not merely a chatbot, an agent framework, a workflow
builder, a note application, or a visual shell. Each of those may appear within
it, but none is the organizing abstraction. The organizing abstraction is a
persistent semantic world owned by the user.

The product promise has three parts: **modular intelligence, persistent
context, and a unified experience**. Models, agent engines, memory strategies,
compute resources, software, devices, and interfaces should remain replaceable
participants. Branes, relations, durable events, provenance, permissions, and
artifacts preserve continuity across those changes. “Unified” does not mean one
monolithic interface: specialized applications and views may project the same
semantic world without owning it. The intelligence or interface may change;
the user’s world should outlive any one of them.

In that world:

- conversations and artifacts remain connected to the intent and work that
  produced them;
- agents can work durably while their authority, progress, and outputs remain
  inspectable;
- memory can carry provenance, sensitivity, confidence, and contradiction
  instead of becoming an invisible profile;
- models, tools, channels, and devices can change without fragmenting the
  user’s space;
- people can navigate by meaning and relationship, not only by application,
  filename, or chronology; and
- software and physical-world actions remain subject to explicit policy and
  human control.

The product succeeds when this space feels radically simple to inhabit while
remaining deep enough to support serious collaboration. Complexity may exist
underneath, but it should become legible rather than ambient.

## Branes: a shared ontology

A **brane** is a persistent semantic object: something meaningful enough to
retain identity, provenance, relationships, lifecycle, and policy across time.
A brane may represent a conversation, message, memory, artifact, file, model,
tool, plugin, agent, job, run, device, robot, sensor stream, person, shared
space, generated application, or a kind of object not yet imagined.

A brane is the system’s representation of something, not a claim that the thing
itself can be reduced to data or owned by the system. This distinction matters
especially when a brane represents a person, relationship, living system, or
physical place. The representation remains subject to consent, privacy, and the
rights of the people it concerns.

The principle is not that every internal record must become a brane. It is that
everything meaningful to the user or to durable system behavior should be
representable as one. A brane gives continuity to meaning without requiring
every plugin or interface to share one concrete implementation.

A brane may have:

- a stable identity and semantic type;
- provenance describing where it came from and how it changed;
- typed relations to other branes and durable events;
- lifecycle and version history;
- sensitivity, ownership, and permission policy;
- derived representations for search, layout, summarization, or rendering; and
- capabilities through which authorized participants may operate on it.

Those qualities should not be collapsed into one mutable object. Durable events
record what happened. Branes preserve the identity of what matters. Relations
express context and structure. Projections produce useful views. Capabilities
govern effects. Keeping these roles distinct is what allows the system to be
both extensible and explainable.

Embeddings, summaries, indexes, rankings, and spatial layouts are therefore
interpretations of the space, not its truth. They may be regenerated, replaced,
or disputed without erasing the underlying history and identity from which they
were derived.

## A living semantic space

The spatial interface is a projection of a richer cognitive and computational
state. It is not decoration, and it is not a requirement that every interaction
be three-dimensional. Its purpose is to make relationships, neighborhoods,
branches, focus, movement, and persistence perceptible in ways that a linear
chat history cannot.

The same brane space may be expressed through a spatial scene, conversation,
list, command line, accessibility surface, voice interface, or a future form of
interaction. No single surface owns the underlying truth. Surfaces are views
and entry points into the same durable semantic world.

This also changes the meaning of navigation. A user should be able to move from
an intention to the conversation that refined it, the agent run that pursued
it, the sources and tools that informed it, the artifact that resulted, and the
later work that reused it. The system should preserve these connections without
forcing the user to reconstruct them from scattered application histories.

As an intention becomes active, a surface should be able to gather relevant
branes—prior work, memories, artifacts, software objects, people, devices,
evidence, and agent activity—into the current context. The user should be able
to inspect them and invoke available presentations or capabilities without
reconstructing the surrounding work from scattered application histories.
Contextual availability is not ambient authority: consequential effects still
pass through capability, policy, approval, and provenance boundaries.

## Human-machine collaboration

branespace treats people and AI systems as participants in a shared, legible
space—not as a prompt author on one side and an unknowable oracle on the other.
Human purpose and consent remain the source from which legitimate authority is
delegated. AI systems may interpret, propose, create, remember, coordinate, and
act, but they do so within explicit boundaries and leave durable evidence of
consequential work.

This implies several commitments:

**Continuity over sessions.** Work should survive windows, model changes, and
process restarts. A collaboration is more than the transcript of its latest
interaction.

**Provenance over plausible appearance.** Results should remain connected to
the observations, sources, models, tools, decisions, and actions that produced
them. Fluency is not a substitute for traceability.

**Negotiated authority over ambient agency.** The ability to reason about an
action does not confer permission to perform it. Authority must be explicit,
bounded, revocable, and proportionate to risk.

**Visible memory over hidden profiling.** Memory should be inspectable and
governable. Its origin, confidence, sensitivity, contradictions, use, and
forgetting behavior matter as much as retrieval quality.

**Plural intelligence over provider dependence.** Different models, agents,
tools, and memory strategies may contribute different strengths. The user’s
space should outlive any one provider or implementation.

**Greater capability requires greater governability.** As systems become more
autonomous or enter the physical world, provenance, containment, simulation,
approval, cancellation, and emergency control become more important—not less.

The goal is not to remove the human from the loop as quickly as possible. The
goal is to make the loop expressive: people should be able to choose when to
direct, delegate, observe, intervene, or let trusted work proceed.

## Engineering consequences

The vision is meaningful only if the architecture protects it. The following
consequences are therefore foundational rather than stylistic preferences.

### A small, stable microkernel

The kernel owns the smallest set of durable primitives and safety boundaries
needed for the space to remain coherent. It may define identities, events,
relations, capabilities, policy, lifecycle, durable execution, settings,
secret references, and content objects. It must not become a container for
product features merely because central implementation is convenient.

The kernel should be abstract, predictable, and comparatively slow to change.
Its value lies in mediation and invariants, not in knowing the details of chat,
memory, models, browsers, channels, generated applications, or robotics.

### Plugins before features

Concrete behavior belongs in plugins, projections, runtimes, providers,
storage backends, channels, devices, or interface surfaces. First-party
features must obey the same boundary as third-party ones.

A plugin does more than add an isolated feature. It introduces new ways for
branes to exist, relate, act, render, synchronize, or interact with the world.
That is why plugin architecture begins at the substrate rather than being added
later as an extension mechanism.

Software participation is deliberately open-ended. CRM and ERP are familiar
examples, not product boundaries. Subject to explicit contracts and authority,
a plugin may contribute a complete application, domain brane types and
capabilities, or a small contextual presentation. Conventional applications
need not disappear; their objects and capabilities need not remain confined to
one application surface. Producing software is becoming cheap; operating it
inside a team or an organization is not. A plugin therefore does not arrive as
an isolated program: once admitted, it participates in the same contracts,
permissions, provenance and intelligence as the rest of the space, whether
that space belongs to one person or to an organization.

Plugins should depend on named contracts rather than private knowledge of one
another. Their collaboration is mediated through events, branes, relations,
capabilities, projections, policies, and streams. This preserves replaceability
and prevents a growing plugin ecosystem from turning into a hidden monolith.
Contracts are versioned when their meaning changes and schema-described when
interoperability or risk requires precision.

### Durable events before mutable conclusions

Consequential facts enter an append-only event ledger. Current state, search
indexes, summaries, embeddings, layouts, and other convenient views are
projections over retained truth rather than competing sources of authority.

This does not require every transient token or sensor sample to live forever.
It requires the facts that define identity, authority, causality, and durable
state to have an inspectable history. When interpretations improve, projections
can change without silently rewriting what happened.

### Capabilities before actions

Agents and plugins request named capabilities; they do not acquire ambient
access merely by being installed or invoked. The kernel evaluates policy using
the registered meaning and risk of the capability, the requesting identity,
the affected resources, and the scope of granted authority.

Declaration is not permission. Installation is not activation. Compatibility
is not trust. Selection is not authority. Keeping these distinctions explicit
prevents convenience from quietly becoming privilege.

High-impact effects require stronger policy and clearer consent. External
communication, destructive changes, financial actions, access to private
material, and physical-world actuation cannot be treated like ordinary reads.
Secrets are protected resources, not ordinary preferences.

### Local-first ownership

The user’s durable space lives locally by default. Local-first is a statement
about ownership, availability, inspectability, and freedom from compulsory
service dependence. It does not mean local-only: users may deliberately sync,
share, mirror, or offload data and computation through providers they choose.

Crossing the local boundary must be explicit and policy-governed. Remote
convenience should not make the location, audience, or custody of personal data
ambiguous.

### Durable agency

Agentic work must be represented as durable state rather than as an ephemeral
side effect of an open interface. Jobs, Runs, Moves, checkpoints, questions,
outputs, cancellations, and failures should remain inspectable as the work
evolves.

Durability makes long-running collaboration recoverable, but it also makes it
accountable. A person should be able to understand what was attempted, under
which authority, with which inputs, and what became of the result.

### Entropy discipline

Every new abstraction creates a future obligation. Early convenience can
harden into permanent coupling when later systems grow around it. branespace
therefore prefers a small explicit primitive to a speculative framework, a
contract boundary to a direct dependency, a durable fact to hidden state, and
a revisable projection to a second source of truth.

Openness does not require predicting every future feature. It requires keeping
today’s choices from closing tomorrow’s legitimate paths.

## Security is part of the product meaning

Security in branespace is not a perimeter added after functionality. The system
is intended to join private context with increasingly capable software and
physical actors; its permission model is therefore part of what the product
means.

Users should be able to know what may observe, what may infer, what may change,
what may leave the local space, and what may affect the physical world. Risk is
not uniform. Observation, simulation, software mutation, external messaging,
and physical actuation require different authority and safeguards.

Auditability alone is insufficient: a perfect record of an unauthorized action
does not make the action acceptable. branespace must combine provenance with
least authority, explicit policy, bounded delegation, revocation, and human
control. The more consequential an action, the less the system may rely on
implicit context or optimistic assumptions.

## Open to the long horizon, grounded in the present

The architecture should remain open to more capable models, multimodal world
models, cooperating agents, user-owned device meshes, new interface forms,
robotics, and forms of human-machine collaboration that cannot yet be specified
precisely. These possibilities are reasons to preserve strong abstractions and
governance boundaries now.

They are not marketing claims. branespace does not claim to be AGI, to create
AGI, or to know what an AGI or post-AGI world will be. It should avoid
unsupported claims about intelligence, autonomy, consciousness, or future
outcomes. Architectural openness means that if systems become substantially
more capable, they can participate without forcing the user to abandon local
ownership, durable identity, provenance, replaceability, or consent.

The long horizon strengthens the human premise rather than weakening it: more
powerful intelligence should make a person’s operating space more coherent,
more expressive, and more governable—not more opaque or dependent.

## The compass

> **Small kernel. Durable events. Branes everywhere. Capabilities before
> actions. Plugins before features.**

When the project faces a new possibility, the enduring questions are:

- Is the meaningful thing represented with durable identity and provenance?
- Is the source of truth distinct from its projections and presentations?
- Does an effect pass through an explicit capability and policy boundary?
- Is concrete behavior outside the kernel unless the kernel must own the
  invariant?
- Can another provider, model, runtime, surface, or device participate through
  the same contract?
- Does the user retain ownership, legibility, and meaningful control?
- Does the design remain honest and safe if its participants become more
  capable?

The measure of branespace is not how many agents, integrations, or visual
effects it contains. It is whether human intent and machine capability can
inhabit one persistent semantic space without sacrificing ownership,
understanding, or freedom to evolve.
