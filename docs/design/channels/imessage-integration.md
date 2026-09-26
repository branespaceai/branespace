# iMessage plugin integration

Status: implemented R&D slice, 2026-09-25; not release qualification.
Authority: [Accepted ADR-170](../../adr/decisions/channels/ADR-170-remote-channel-conversation-and-approval-authority.md).
See the [OpenClaw comparison](openclaw-imessage-comparison.md) and
[verification record](imessage-rd-verification.md).

## What works

The independent plugin is `branespace_plugins/channel.imessage`, plugin id
`ai.branespace.channel.imessage`. It provides registered high-risk
`channel.inspect`, `channel.receive_text` and `channel.send_text` contracts
stewarded by Core Conversations. Discovery and registration perform no native I/O.
Generic capability invocation cannot call these contracts. The dedicated host
checks the exact mounted provider, registered risk and current explicit grants.

The foreground `branespace channels` host pairs an exact direct chat with a fresh
Core conversation and an exact saved function-tool Agent Profile. Fresh messages
enter the original session owner, start a real isolated Run, and publish canonical
answers. Tool and computer approvals return to their original owners for atomic
consumption and dispatch. The transport has no Core bearer, grant writer, private
Core imports, second agent runtime, or separate conversation database.

The first slice supports function-tool conversation Profiles with per-operation
computer/tool approval. Run-wide effect delegation, remembered phone approvals,
response construction, ordinary non-function-tool Profiles, attachments, groups,
reactions, thread replies and identified forwards are not admitted. Existing
model, Memory, native-tool and MCP grants remain conjunctive; phone consent never
creates them. Bound Memory's exact recall/observation scopes and child-model
permissions are reviewed locally before listening. Separate host tests exercise
real Memory recall/observation, typed-tool approval and native search/image
publication with synthetic providers. The installed-plugin rehearsal uses a text
Profile and synthetic computer/model.

A complete disposable rehearsal installs the actual plugin, receives through a
fake `imsg` subprocess, starts a real Run, sends a computer review, consumes its
phone control, executes once, and sends the canonical reply. This proves host
composition, not Apple interoperability. No real inbox or iMessage was used.

## Local setup

Prerequisites: Python 3.14, this Core revision, the independent plugin source,
an initialized private Branespace home, and an already configured working
function-tool Agent Profile. Set up its model credentials, computer resource and
tool connections locally. Do not place secrets in channel settings.

A compatible `imsg` helper must be selected separately and its resolved executable
SHA-256 pinned. No helper build has yet been qualified on a real Messages account.
The helper must expose complete account, direct-chat and participant evidence;
missing fields fail closed. Installation, updates and native permission changes
are never automatic. The signed-in Mac must remain awake, online and running the
foreground host. There is no public listener or tunnel.

For the examples, use a shell function that supplies the same home and catalogs
to every command. Replace the paths with your actual local setup; add any other
catalogs required by your Profile:

```sh
BRANESPACE_HOME_PATH=/absolute/path/to/private-branespace-home
BRANESPACE_CORE_SOURCE=/absolute/path/to/branespace
BRANESPACE_PLUGIN_SOURCES=/absolute/path/to/branespace_plugins
b() {
  branespace "$@" --home "$BRANESPACE_HOME_PATH" \
    --plugin-source-root "$BRANESPACE_CORE_SOURCE/plugins" \
    --plugin-source-root "$BRANESPACE_PLUGIN_SOURCES" \
    --plugin-source-root "$BRANESPACE_PLUGIN_SOURCES/agentic_computer_resource_local/plugins"
}

b plugins install ai.branespace.channel.imessage
b plugins enable ai.branespace.channel.imessage
b plugins activate ai.branespace.channel.imessage
b channels authorize-transport --plugin-id ai.branespace.channel.imessage \
  --capability channel.inspect --capability channel.receive_text \
  --capability channel.send_text
```

The last command presents the transport permissions on the controlling terminal.
It does not pair a chat or grant Agent actions. Inspection reads native chat
metadata only when explicitly invoked and may require macOS Full Disk Access for
the actual launcher. Sending uses Messages Automation permission. Use macOS's
normal permission controls for that launcher; no SIP, Gatekeeper or TCC bypass
is part of the plugin.

Create a local settings file with the exact helper identity. Replace both values;
the placeholder below is not a usable digest:

```json
{
  "helper_path": "/absolute/resolved/path/to/imsg",
  "helper_digest": "sha256:REPLACE_WITH_64_LOWERCASE_HEX_DIGITS"
}
```

Then inspect eligible chats and the existing saved Profile:

```sh
b channels inspect --plugin-id ai.branespace.channel.imessage \
  --settings-file /absolute/path/to/imessage-settings.json --direction incoming
branespace agent-runs function-tool-presets list --home "$BRANESPACE_HOME_PATH"
```

Choose the exact account and chat from inspection and the saved Profile's id and
revision. `--direction self` selects messages sent from the shared Apple Account;
`incoming` selects the other participant. Pairing reinspects the exact destination
and creates an inactive route:

```sh
b channels pair --plugin-id ai.branespace.channel.imessage \
  --settings-file /absolute/path/to/imessage-settings.json --direction incoming \
  --account-id ACCOUNT_ID_FROM_INSPECT --chat-id CHAT_ID_FROM_INSPECT \
  --profile-id SAVED_PROFILE_ID --profile-revision SAVED_PROFILE_REVISION \
  --allow-submission --allow-replies --allow-approval-details
b channels enable ROUTE_ID_FROM_PAIR
b channels run ROUTE_ID_FROM_PAIR --exact-executable /bin/ls
```

Pairing and enablement display the exact route and independent submission,
answer-disclosure and approval-disclosure consents. Full remote use requires all
three. `run` locally reviews any missing Profile permissions before listening.
Repeat `--exact-executable` for each permitted computer executable, at most 16.
Each execution still requires a complete phone review of its exact arguments;
this flag never grants run-wide consent. The default Run allowance is 16 computer
operations and the default lifetime is 900 seconds. Existing tighter limits apply.

Keep the foreground process open. Ctrl-C stops it. `channels list` shows durable
route state; `channels pause ROUTE_ID` and `channels revoke ROUTE_ID` use the local
route owner and fence later effects. A failed native listener pauses its route.
After resolving the cause, explicitly enable and run it again. Profile, plugin or
helper identity changes require local review and a new pairing; identities are
never silently adopted. Setup is CLI-only in this slice; no manager view,
background login service, Registry publication or web-repository change is included.

## Phone interaction

Send ordinary text in the paired incoming DM. In self-chat, prefix every message
with `!brane `, including controls. Host replies start with `[Branespace]` and
cannot become self-chat input.

| Message | Result |
| --- | --- |
| `Help with this task` | Start one turn in the paired conversation |
| `/status` | Report running, waiting for approval, ready, or an unfinished task needing local inspection |
| `/approve CODE` | Approve the displayed exact operation once |
| `/deny CODE` | Deny that exact operation |
| `/cancel` | Request cancellation from the current turn owner |
| `/new` | Start a fresh conversation when no turn is active; keep the same route and Profile |

Only one turn runs at a time. Messages arriving while busy receive a status reply;
they are not queued for later execution. Malformed or unsolicited approval controls
never become model input. `/new` commits its input receipt, new conversation and
route revision together; the old conversation remains inspectable locally.

The complete action, arguments, destination, scope and expiry accompany an
unpredictable eight-character code. It expires within five minutes, is bounded
by the operation deadline and has a five-attempt limit. Approval only becomes
available after the full review send is acknowledged. Phone decisions cannot
remember future consent, broaden grants, change a Profile or administer plugins.
An oversized review is refused; it is never shortened into an approvable action.

Self-chat trusts every device sharing the Apple Account, not a hardware-attested
iPhone. A copied plain-text message has no reliable human-intent attestation.
Tool/provider output stays untrusted even when it contains approval-like text.

## Delivery and recovery

Subscriptions start at the live tail. Offline messages are not replayed. Wrong
sender/chat/direction, account drift, old or future messages, duplicate GUIDs,
malformed RPC and queue overflow are rejected. Native loss ends the listener;
there is no automatic reconnect or hidden catch-up.

Each outbound attempt has a committed canonical intent before the provider gets
single-use dispatch custody. A helper acknowledgement means accepted, not delivered
or read. Lost, contradictory or uncertain acknowledgements remain uncertain and
are never resent. Long final answers are ordered bounded chunks; an uncertain
chunk stops the rest. Files remain available in the local conversation.

Revocation, expiry, restart and cancellation fence outstanding approvals at the
original owner. They cannot undo an effect already sent. Run completion and reply
delivery are separate facts: inspect the local conversation before retrying an
uncertain task. No crash-time resumption of old approval codes is supported.

## Native verification still required

Select a compatible immutable helper build, establish launcher-specific macOS
permission attribution, and agree an exact test chat and harmless content before
a real Mac/iPhone round trip. Exercise text, one approved action, one denied action,
revocation, helper loss and restart. The current disposable evidence is not a
claim of native interoperability, device authentication or release qualification.
