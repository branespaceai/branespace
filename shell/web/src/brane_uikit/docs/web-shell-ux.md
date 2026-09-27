# Web Shell UX conventions

These are the product and presentation conventions agreed during the Web Shell
redesign. Use them when extending or repairing the interface. They describe the
desired experience, not proof that every screen or state already conforms.

The [Vision](../../../../../docs/vision/VISION.md), repository
[instructions](../../../../../AGENTS.md), and current Accepted decisions in the
[ADR register](../../../../../docs/adr/README.md) govern ownership and behavior.
This guide does not change contracts, permission rules, or architecture. The
[UIKit migration log](../../../../../docs/development/web-shell-uikit-integration.md)
contains historical implementation notes; later decisions here replace earlier
visual treatments in that log.

## Design approach

- Keep the interface compact, quiet, and legible. Prefer a label and value to a
  decorative panel. Avoid panels inside panels, repeated headings, and excessive
  padding. Give important actions and warnings enough breathing room.
- Use progressive disclosure for secondary detail. Keep the primary choice or
  action immediately understandable; put supporting facts in a detail dialog,
  accordion, or tooltip according to their importance.
- Speak to the user about their task. Internal explanations such as “Browser
  state is a disposable projection” belong in developer documentation. Messages
  such as “The Core projection is unavailable or invalid” are not useful recovery
  instructions and must not become a generic fallback for unrelated failures.
- Show real state. Unknown is not zero, loading is not failure, and unavailable
  is not healthy. Do not invent metrics, progress, durations, or success.
- Fix shared visual defects in the shared component or recipe. Do not accumulate
  per-screen patches for circular buttons, disclosure padding, or popup clipping.
  Keep explicitly requested exceptions local to their owning surface.
- Preserve keyboard operation, accessible names, focus visibility, readable
  contrast, touch access, and reduced-motion preferences while reducing clutter.

## Canonical components and ownership

Use the repository's SolidJS/UIKit implementation through
[`@brane-uikit`](../entry/index.ts). Load the ordered
[`@brane-uikit/styles.css`](../entry/styles.css) once in the owning document.
Some exports are ready compositions; others retain Kobalte's API and need their
existing `br-*` class recipes. Inspect a working local example before composing
one. Do not introduce another UI framework or copy the demonstration app into
the Shell.

| Need | Shared presentation |
| --- | --- |
| Menus and nested menus | `DropdownMenu`, including System, + View, profile selection, and item actions |
| Section navigation | `Tabs`; nested tabs when sections represent different things, such as Plugins and Skills |
| Small mutually exclusive filter | `SegmentedControl`, such as All / Installed / Available |
| Numeric input | `NumberField` with a label and decrement/increment triggers; bounds come from the owning schema |
| Key/value facts | `UiKeyValueTable` in [UiPrimitives](../../host/ui/UiPrimitives.tsx) |
| Secondary disclosure | `Accordion` or `Collapsible` with the shared trigger treatment |
| Warning or actionable failure | `UiAlert` and the shared alert styling |
| Asynchronous action | `UiAsyncButton` or the equivalent shared button loading state |
| Status emphasis | `Badge`, with semantic tones and text |
| Measured operation progress | `Progress` with meaningful textual status |
| Charts | UIKit `AreaChart` / `PieChart`, their labels, legends, tooltips, and options recipes |
| Dialog | `DialogWindow`, or `createDialogController` for an imperative owner |

`UiKeyValueTable` is a shared semantic table composition; Kobalte does not supply
a table primitive. Standardization means reusing the right composition, not
claiming every element is a Kobalte primitive. Existing imperative surfaces
should use the shared adapters and clean up their bindings on disposal.

## Buttons, icons, and tooltips

- Main actions such as Authorize, Install, Edit, and the wizard's next/final
  action use the primary filled treatment. Destructive row actions use a quiet
  red treatment, normally without a fill; Delete must not dominate Edit.
- Prefer compact icon buttons for table utilities and item actions. Give them
  an accessible name and a tooltip. Use the shared icon component, not text
  glyphs whose baselines make centering inconsistent.
- Circular buttons must have equal dimensions, centered icons, and protection
  against flex stretching or shrinking. A large border radius cannot turn an
  unequal rectangle into a circle. Apply the same rule to close, info, refresh,
  attach, submit, and ellipsis buttons.
- Disclosure triggers need comfortable padding after their caption, including
  on hover. Correct the component once so the fix propagates.
- Tooltips and popup menus must escape clipping containers and appear above the
  correct overlay. Use the shared portal/overlay ownership; increasing z-index
  alone cannot escape `overflow: hidden`. Check near viewport edges and inside
  nested dialogs. Tooltips also work on keyboard focus.
- An info tooltip can explain supplementary context. Do not hide a failure,
  required consent, or the only recovery action inside one.

## Dialogs and wizards

All Shell dialogs share the Kobalte dialog frame, spacing, modal behavior,
keyboard handling, and circular close control. About and All Settings differ
in size and content, not in their basic interaction language.

Place header utilities immediately before the close button. All Settings has
its refresh icon there, with a tooltip. Do not create another toolbar row for
one utility. Keep header height modest and give the content the available space.
Long content scrolls without clipping actions or overlays. Preserve correct
focus return when a menu opens a dialog and when nested dialogs close.

Wizard warnings belong near the bottom, centered horizontally, above Back/Next
with balanced margins. They remain readable without being interleaved with the
step's form fields. While the final action runs, show a circular spinner in
that button. A separate top-of-dialog linear loading bar is unnecessary.

File/image previews use a compact header containing the filename and available
actions next to Close. Remove the footer when its actions fit there. Put format,
size, dimensions, and supplementary description in an info tooltip; keep the
full filename accessible if its visible text is truncated. Allow a responsive
header arrangement on small screens. Give the image or document most of the
space without overflowing the viewport.

## System menu and main session tabs

The normal System menu order is:

1. Notification Center.
2. Modules submenu, then a separator.
3. Settings submenu, then Themes submenu.
4. Separator, Operational status, separator, About.

The Settings submenu starts with All settings, then a separator and the settings
destinations. After those destinations: separator, Archived conversations,
spatial toggle, safe-mode toggle, separator, Onboarding Wizard. Preserve
contextual recovery actions when applicable. Do not add a “Workspace” heading
to System or a “Built in” heading to the + View menu.

Notification Center opens a standard scrollable dialog with Notifications and
Ongoing work tabs. Notifications are a durable local inbox, not transient toasts
or an event log. Opening the dialog does not mark notices read. Read and dismiss
are explicit actions; dismissed notices remain available in history. These
actions never approve an operation or resolve an operational failure.

Unread notices use the standard neutral Kobalte `Badge` on both the System
button and its Notification Center item; hide the badge when the known count is
zero. Keep it separate from the red operational-issue count. Observe the global
unread count while the page is visible, even with the dialog closed; refresh on
focus and after attention changes. Closed-dialog polling must not fetch ongoing
work or replace retained history pages. Keep a last-known count labelled as such
when a read fails, and clear it when its authority is replaced.

Ongoing work presents the states reported by existing task owners. Show known
source-revision counts for indexing and indeterminate progress when the owner
has no count. Do not invent percentages, ETAs, or proof that a recorded job is
still executing. Preserve uncertain outcomes. Refresh while the dialog is open
and visible; retain rows during refresh, reject stale responses, and distinguish
unavailable or stale information from an empty result. Notification counts do
not contribute to the operational-failure badge or change Normal/Alternate law.

Operational status belongs in System. Show a green check for a complete healthy
status and a red error indication for reported issues. A prominent red count
badge inside the System button draws attention to unresolved issues; it is
absent in normal law. An unavailable status must not imply a healthy result.
The status window's info tooltip can briefly explain its purpose and Airbus
fly-by-wire inspiration. Avoid generic warnings that every installed plugin
has not been tested. Normal law concerns the defined operational projection;
it is not a claim that every installation check or possible action will pass.

Main session tabs are an intentional exception to standard Tabs styling:

- Use Kobalte Tabs, but remove both the long list underline and selected-tab
  underline in this toolbar only.
- Put the compact circular ellipsis control inside the tab container on the
  right, with appropriate internal margins. The title remains readable.
- On devices with a fine pointer and hover, collapse the control's occupied
  width completely when idle. Reveal it and grow the tab naturally on hover,
  keyboard focus, or while its menu is open. Do not leave an empty right gap.
- On touch, small, or non-hover devices, keep the control visible and omit the
  dynamic width effect. Respect reduced motion on every device.
- Use `DropdownMenu` for its menu. Do not show a “Session options” tooltip on
  this particular control; retain its accessible name.

Other Tabs retain the standard UIKit treatment.

## Settings content and plugin boundaries

Use one consistent presentation across Registries, Plugins, Connections,
Browsers, Data Authority, Permissions, Profiles, and module settings.

- Counts such as “Registry sources: 1” are plain text, below the data table and
  aligned to the right. Remove decorative leading table icons when they add no
  information. Row utilities are circular icon buttons with tooltips.
- Detail dialogs present facts in the shared key/value grid. Editing forms do
  not need an extra filled rectangular panel around their contents. Connection
  add/edit flows follow the same wizard conventions as onboarding.
- Separate Plugins and Skills with Tabs. Use a SegmentedControl for plugin
  availability filters. Keep plugin cards compact; the whole card opens details
  with an accessible equivalent, and the title is a regular label. The card's
  ellipsis menu remains a separate action and does not accidentally open details.
- Plugin cards omit internal contract namespaces. Details use key/value facts,
  standard accordions, and room for plugin artwork. Reuse the same cards in the
  registry catalog. Support declared plugin icons/artwork through the admitted
  resource boundary, not arbitrary remote loads or unverified markup.
- The onboarding review prioritizes the selected default inference and
  embedding models. Put all selected providers in a compact collapsible
  sub-table below. Render `Provider (model-id)` on one line where space permits;
  the parenthesized model can use the secondary monospace treatment. Avoid
  confusing labels such as “Inference profile” for an additional provider.
- Capability contracts use one summary row per capability. Open its distinct
  contract variants in a detail dialog rather than expanding grouped rows in
  the main table. Show the identifiers or properties that distinguish variants.
  Applicable policy actions belong to the contract that owns them.

The Shell renders plugin-declared settings schemas and owner-described policy
metadata. It must not contain provider/engine-specific field lists, defaults,
or business rules. Plugin implementation defaults and user overrides belong to
plugin configuration; kernel policy belongs to its owning capability and remains
authoritative in the backend. A policy editor is not a plugin preferences form.
Do not restore the redundant All Settings → Settings tab or a compiled Agentic
Engine settings screen. System → Modules is the generic entry to declared
plugin settings. Custom plugin views retain their separate verified boundary.

## Overview, health, and recovery

Overview should show useful facts and standard charts, without developer-facing
projection commentary. Daily token consumption uses an AreaChart, initially
covering 30 days, with period selection through the chart-options treatment.
Only show consumption actually reported by providers through native statistics;
missing reporting is not zero usage and these figures are not a billing promise.
Tooltips explain labels and units without turning the page into a manual.

Health uses the shared key/value presentation. Failures have a red badge, not
just a red word. Warnings use the standard alert and identify the affected
plugin/check and the actionable cause. Put “Operational status (N issues)” next
to Refresh node health, outside the warning. Count operational issues from their
own projection; do not assume that count equals failed health checks. Recovery
links should open the relevant item or sub-tab, not leave users to search.

Permission, setup, indexing readiness, and operational failure are distinct
states. Do not send users to approve a nonexistent pending request when a route,
plugin release, or index generation is unavailable. Routine refresh must not
flash a warning or overwrite a newer result with a stale response. After a
successful permission change, refresh dependent state so users do not need a
full-page reload. Retain drafts and selections through recoverable read errors.

Reindexing is an explicit operation with a time/usage explanation, standard
progress, and useful textual status. Offer it wherever the user changes the
embedding target through supported flows. Once it finishes, a pre-start “Later”
action becomes “Close”. An uncertain external outcome must remain uncertain;
never silently retry an embedding call. An explicit discard-and-rebuild action
preserves failure history and explains that a new attempt may repeat model work.

## Conversation and composer

- Keep the composer compact. Remove the redundant “Profile ready.” label. Start
  with two visible text lines and grow with actual content, including wrapping,
  up to eight lines before scrolling. Minimize the gap above the bottom controls.
- Attach is on the left, followed by the Kobalte profile dropdown; Submit is on
  the right. Their icons are precisely centered in circular controls.
- Put contextual warnings immediately above the relevant composer, centered
  horizontally. Include the primary recovery action inside the warning and
  navigate to the correct settings sub-tab. A plain error label is insufficient.
- Profile authorization uses one collapsible “Authorization required” panel
  containing the explanation and a primary filled authorization action. Avoid
  a second nested panel. Authorizing must not imply submitting a conversation.
- Message metadata and actions are small, quiet, unfilled, and close to the
  message. Reveal them on hover/focus while retaining touch access. Show time,
  model, token usage, and other useful facts only when actually available.
- Replace the repetitive successful “State completed” label with
  `Worked for <duration>` derived from the job. Clicking it reveals the real activity history.
  Failure, interruption, and uncertain outcomes must still be communicated.
- In a new empty conversation, center the composer vertically and horizontally.
  Enter the spatial arrangement only after a first turn and real semantic
  particles are available; animate the composer toward the bottom right. Do not
  override an explicit disabled/safe-mode preference or repeatedly move the
  composer as background reads refresh.
- Returning to an open view retains its loaded Profile, conversation and semantic
  particles. Revalidate changed projections in the background without replaying
  loading skeletons. Retained stale particles must be visibly labelled and have
  their navigation, actions and media fenced until current results arrive.
- Generic related-item read failures have a five-second presentation grace.
  Recovery before that interval ends produces no alert; an unannounced old
  failure stays quiet while its replacement read is pending. Once shown, keep
  the notice stable through a retry until a current result supersedes it.
  Track conversations, records and source failures independently and discard
  their timers when leaving the conversation. Known permission, source setup
  and indexing problems remain immediately actionable. This grace changes
  presentation only: it neither proves a cause nor authorizes another request.

## Themes, assets, and verification

Use theme tokens and the existing theme owner, including for portals. “A touch
of glass” enables a visible blur on dialog backdrops as well as the intended
translucent surfaces. Glass-off keeps the ordinary non-blurred treatment. Keep
scrim dimming distinct from panel translucency, and maintain legibility in every
skin. Diagnose ownership and clipping before introducing a skin-specific patch.

The full spatial scene is a hologram lit by one token, `--spatial-hologram`,
which each skin sets through `--br-spatial-hologram` and which falls back to
the accent. Role colors still identify user and assistant branes; the hologram
color owns the globe, rings, glows, links, brackets and ordinals. Decorative
scene furniture (the globe shell, rings, glows and link pulses) is named
`spatial-atmosphere:*`, is never pickable, never depends on semantic results,
and must never be mistaken for a semantic particle. The full scene is never
dead-still: when no other motion requests a frame, a bounded heartbeat
(about 30 fps) keeps the globe turning and the rings precessing. It pauses
while the document or the pane is hidden, never runs under reduced motion,
and the reader overlay keeps the older rule that a still scene requests no
frames. Light behaves like light: on the WebGPU backend a bloom pass makes
the few "hot" materials (live run rings, an active provider's glow, the globe
core) shine while ordinary lines stay crisp, and on dark skins exponential
fog fades far elements toward the backdrop (light skins get no fog: additive
light cannot fade toward white without vanishing); the WebGL fallback renders
the same scene without bloom. Rings are closed `THREE.Line` strips, because the WebGPU
renderer rejects `LineLoop`. Card dimensions, CSS3D transforms, picking and
layout radii are owned by the scene modules and are not restyled.

Three data-bearing layers sit beside the decoration and show only facts the
Agentic view already holds, reduced through the same-realm spatial seam
(`getTurnFacts`, `getProviderBodies`): no prompt text, tool arguments,
results, secrets or context selection cross it.

- **Provider bodies** place every provider bound to the current Profile by
  Core's `dataEgressClass`: `none`/`local_process` ride the orrery ring,
  `local_network`/`user_owned_remote` take the middle orbit, and external
  providers hang overhead on a tether. The facts come from the run authority
  inspection or, for a Tool Profile, from the grant review the composer
  already holds joined with the saved profile's provider identity. Labels
  state Core's egress class, authority state and (when reported) provider
  class verbatim; nothing is inferred from a plugin name or endpoint. A
  tether pulses only while a live turn is bound to that provider.
- **Provenance threads** appear on hover or selection: a reply to its prompt,
  the message to the provider that produced it, and one amber bead per tool
  attempt the browser observed. They never claim which earlier messages the
  model saw, because that selection is not a fact the Shell holds.
- **Run gyroscopes** ring the live result card while Core reports a turn as
  queued or running; this is the one layer allowed to keep the frame loop
  alive on its own. The rings spin and their axes precess; a ticked reticle
  advances one notch per observed tool event; a scan line crosses the card
  being worked on; a beam with a travelling pulse joins the card to the
  provider body serving the turn, and a bare mono readout shows the time
  elapsed since Core started it. Waiting for an approval turns the outer
  ring amber, and `outcome_unknown` freezes into a single dashed ring that
  stays until Core settles the turn. Reduced motion keeps every ring still.
  Panes carry a slow scan band and a faint brightness waver in CSS, so
  projected light never looks perfectly steady; both stop under reduced
  motion.
- **HUD callouts** snap a bracket reticle onto the hovered or selected card
  and lead a line to a small plate: the turn's state and model, the tool
  attempts the browser observed, artifact and attachment counts, a live
  turn's elapsed time and the message's clock time. Progressive disclosure
  keeps the scene quiet until a message is in focus; nothing on the plate is
  inferred.
- **The instrument frame** makes the scene read as a console rather than a
  picture. A readout in the top-left corner shows the camera's bearing around
  the orbit pivot (azimuth, elevation and distance, with a compass needle)
  and what the frame really renders: messages, related particles and other
  sources. The renderer publishes it only when a rounded value changes and
  clears it in the reader; it is `aria-hidden` because it changes with every
  orbit step and repeats counts the reader and the Related dock already
  expose. Around the globe a billboarded chronometer dial carries one tick
  per rendered message in reading order (longer for replies, the newest lit);
  while Core reports a live turn a sweep hand runs from the newest tick on
  real elapsed time, one revolution per minute. Both are facts, never
  atmosphere: the dial is empty when there are no messages and the hand
  disappears when the turn settles.
- **Reactive particles** answer the pointer. Hovering a related particle (or
  a message) lights its relation edges from the hovered end, and a hot scan
  pulse leaves that end and travels each edge to the other; a bracket reticle
  snaps onto the hovered particle from slightly outside and holds, and stays
  on the selected particle while the inspector is open. Every edge and pulse
  is a real relation from the projection; nothing is drawn for a particle
  without one. Reduced motion keeps the lit edge and the reticle but shows no
  pulse and no snap. The Related dock item glows in step through the same
  hover state.

Message cards in the scene are glanceable tiles, not reading surfaces. A
tile carries no role label: the role is a glyph and a color (and stays in
the accessible name), a mono strip holds ordinal and clock time, and the
first phrase of the message itself is the visual title, with the rest
beneath it. A short message is a query strip lit from its leading edge, a
message that is essentially an image leads with the image, and everything
else is a pane; tile heights follow their content and feed the layout as
measured footprints. A prompt docks onto the top edge of the reply Core
produced for it, so one turn reads as one tile; the pairing follows the
turn facts alone and a prompt without a durable reply stays on its own.
Reading happens in the inspector: who and when in a
mono eyebrow with the role's glyph, the picture first when the message is
one, one headline that the body never repeats, Core's facts about the
message and its turn as chips, a one-line note on why a related item is
here (the relevance provider and a compact conversation id, never a raw
UUID row), and one action bar. A thumbnail, or a file row beneath the text,
opens the conversation's own file preview dialog for that exact artifact —
the same dialog, renderers and download path the reader uses, reached
through the surface seam under the media lane's freshness fence; a related
message's file opens from its own conversation without leaving the scene.
Excerpts are plain words everywhere: markdown syntax is stripped before any
tile, pane, dock item or panel shows them. In the full scene a click selects and reads a
particle in place; leaving the scene for its conversation ("Open
conversation" for a related message, "Show in conversation" for a current
one) is the inspector's one explicit action, never a side effect of a click.
The Related list is a horizontal dock of compact items linked to their
particles, so hovering on either side previews the same thing.

The reader's related-card grid offers a UIKit/Kobalte **Minimum cosine** slider
beside its loaded-object count. It starts at **0.64**, is local to that view, and
filters loaded cards immediately without querying, reloading, or changing Agent
context. Only explicitly declared cosine evidence qualifies; ordinal ranks and
feedback-adjusted priorities are not cosine values. Retain cards with missing or
unqualified contributions and state their count beside the control. With several
qualified contributions, retain a card if any reaches the cutoff; never average
scores or reorder results. Preserve the slider and explicit loading of more
results when no loaded card matches. This filter does not alter the full spatial
scene or the provider's whole-conversation matching scope.

Use the canonical [brand assets](../../../../../shell/web/README.md#brand-assets)
and preserve their proportions and original colors.

For a change, check the affected real interface and the smallest relevant tests:
normal, empty, loading, failed, disabled, and recovered states as applicable.
Check keyboard focus, narrow/touch layouts, tooltip clipping, and relevant
theme/glass settings. Test motion preferences when animation changes. Verify
that rendering and opening a dialog do not initiate effects or grant authority.
Do not turn a minor visual change into a release-qualification run.

Useful implementation starting points:

- [DialogWindow](../components/overlays/dialog/dialog-window.tsx) and
  [imperative dialog owner](../components/overlays/dialog/dialog-controller.tsx).
- [Shared Shell controls](../../host/ui/UiPrimitives.tsx) and
  [imperative tooltip adapter](../../host/ui/tooltipOverlay.ts).
- [Composer](../components/conversation/message-composer.tsx),
  [profile read warning](../../modules/agentic/profiles/ProfileLoadNotice.tsx), and
  [System menu](../../host/app/SystemMenu.tsx).
- [Schema-driven module form](../../host/system/modules/ModuleSettingsForm.tsx)
  and [indexing dialog](../../host/indexing/IndexingDialog.tsx).

The original local UIKit examples under `dev/scratch_pads/brane_uikit` can be
useful design references when present, particularly charts and disclosure. They
are optional references, not a runtime dependency or a replacement for this
repository's shared components and current contracts.
