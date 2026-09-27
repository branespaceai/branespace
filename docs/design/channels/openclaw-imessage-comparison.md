# iMessage interaction comparison

Reviewed 2026-09-25 against OpenClaw's current official documentation. This is
design evidence, not an audit of OpenClaw or additional architecture authority.
Branespace implementation notes were updated on 2026-09-27 for guided setup.
Branespace's governing decision is
[ADR-170](../../adr/decisions/channels/ADR-170-remote-channel-conversation-and-approval-authority.md).

| Interaction | Documented OpenClaw behavior | Branespace choice |
| --- | --- | --- |
| First contact | Default DM pairing; local Control UI can approve a pending sender. Short pairing codes expire and pending requests are bounded. | System → Modules selects an exact existing chat, account and Profile by readable choices. No pairing code is needed for that locally inspected destination. |
| Ordinary use | Admitted messages route to sessions; more extensive remote session and configuration commands are available. | Plain text in the selected incoming DM; `!brane` prefix in self-chat. `/status`, `/cancel`, `/new` affect only that route. |
| Approval | Policy and allowlists combine with approval. Text `/approve` commands coexist with native controls. | Copyable `/approve CODE` or `/deny CODE`, exact eight-character random code, five attempts, at most five minutes, one pending operation and one route. Only allow-once or deny. |
| Native shortcuts | Private bridge can send polls; tapbacks can resolve decisions from explicit approvers. | Keep SIP enabled. Text decisions satisfy full remote approval without installing the private bridge. |
| Permission review | Chat admission and privileged command ownership are distinct; the pairing CLI can bootstrap the first owner. | Transport, route disclosures and missing Profile permissions have separate local reviews in the module. Pairing creates neither agent capability grants nor administrative ownership. |
| Recovery | Persistent native-control bindings swallow old reactions after restart, but the interrupted command does not resume. | Restart invalidates approvals. Possibly dispatched effects and uncertain replies are never automatically retried. |

## What can safely become easier

The module selects a conversation and Agent Profile once, displays the separate
permission choices and reviews missing Profile permissions before listening.
Existing grants are reused without copying grant IDs. Native controls detect and
pin the helper, offer a reviewed fixed Homebrew installation, and open macOS
permission controls. OS sign-in and consent still require the user's interaction.
Core owns the listener independently of the module window. The advanced CLI
remains available, but ordinary setup needs no scripts or identifier copying.
Approval requests
include the complete action and a ready-to-copy control reply; no long challenge
digest needs manual transcription. The code's security comes from unpredictable
selection, exact operation and sender binding, expiry, bounded attempts and
atomic single-use consumption together. A code alone supplies no authority.

The local review must still explain that self-chat trusts devices sharing the
Apple Account, and that agent output and approval details leave the Mac through
iMessage. No repeated confirmation is needed for ordinary replies within that
explicitly enabled scope. Policy-required action approvals remain per action.
Plain text cannot prove whether an admitted sender typed or copied a control.
Ready-to-copy commands are intentional; stale codes, other routes and identified
quoted/forwarded material supply no authority.

## Differences that affect security or feasibility

OpenClaw documents several configurable trust models. Its iMessage native
approval shortcuts can use a wildcard approver; its text approval authorization
can fall back to the DM allowlist. Those options are broader than ADR-170's
exact paired principal. This does not establish that OpenClaw is insecure; it
means its available configurations are not interchangeable with our boundary.
Its host execution documentation likewise describes trusted operators, rather
than a multi-user isolation boundary.

OpenClaw's setup documentation states that basic sending and receiving works
with SIP enabled, while advanced private API actions require disabling SIP.
That is a material tradeoff, so native poll/reaction approval convenience is not
part of this implementation. The separately installed `imsg` process still needs
macOS access to Messages and its database. No iPhone-specific attestation is
claimed by either a chat handle or the self-chat direction bit.

Our first transport slice starts at the live tail and pauses on overflow. That
is less convenient than OpenClaw's documented inbound recovery. It is an
explicit initial limitation, not a security claim that catch-up is inherently
unsafe. Adding recovery requires account/database-generation-aware cursor and
admission evidence, while preserving the independent no-effect-retry rule.

## Primary sources

- [Pairing and owner setup](https://docs.openclaw.ai/channels/pairing)
- [iMessage access control and routing](https://docs.openclaw.ai/channels/imessage/access-control)
- [iMessage native approval controls](https://docs.openclaw.ai/channels/imessage/rich-messages)
- [iMessage setup and macOS permissions](https://docs.openclaw.ai/channels/imessage/setup)
- [Execution approvals and trust model](https://docs.openclaw.ai/tools/exec-approvals)
- [iMessage channel and inbound recovery](https://docs.openclaw.ai/channels/imessage)
- [imsg RPC parameters and lifecycle](https://github.com/openclaw/imsg/blob/main/docs/rpc.md)
- [imsg routing evidence](https://github.com/openclaw/imsg/blob/main/docs/json.md)

These are moving documentation URLs. Native interoperability must be measured
against explicit helper coordinates before a release claim.
