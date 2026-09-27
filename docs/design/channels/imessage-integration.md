# iMessage plugin integration

Status: R&D implementation, updated 2026-09-27; not release qualification.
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

The trusted **System → Modules → iMessage** panel presents local setup.
Module eligibility comes from exact mounted channel contracts. Native setup uses
the plugin's separate `channel.setup.inspect` (low risk) and
`channel.setup.action` (critical risk) capabilities. Core owns review, pairing,
grants and the managed listener. Plugin views receive no administrative bridge.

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

## Guided local setup

Use the updated Core and Web Shell source and iMessage plugin **0.1.4**. If an
older version is installed, open **System → Plugins → iMessage → Replace release**, then enable
and activate the new release as offered. An existing process must load the new
Core/Shell code; changing channel settings does not update running application
code. No release bundle was produced by this R&D change.

Version 0.1.2 fixes **Allow Messages automation** and **Open Messages** on the
supported macOS versions. The old `com.apple.iChat` target could produce
"Open Messages manually and check sign-in" before any permission request.
Both launch and permission checks now target `com.apple.MobileSMS`. That old
error did not establish a sign-in problem. Replace the installed plugin before
retrying; opening Messages manually alone does not correct the old target.

Version 0.1.3 keeps eligible conversations available when another native chat
has incomplete account or participant metadata. Those incomplete chats remain
unselectable; no identity is inferred. The matching Core/Web Shell distinguishes
a failed conversation lookup from an uncertain effect. **Review pairing** is
disabled until a conversation, Agent Profile, and the required consents are
selected. After **Choose a conversation → Confirm and continue**, use the new
**Conversation** selector. If no eligible chat is listed, create a direct chat
in Messages first; for self mode, use your own iMessage address. Read the list
again through a new explicit review. Actual read failures still require checking
the launcher permission and helper; an empty list does not prove either failed.

The matching Core/Web Shell also refreshes expired selected MCP tool catalogs
when the operator explicitly chooses **Review pairing** or **Review and enable**,
using the same preflight as normal Agent permission reviews and only existing
catalog-access grants. Unchanged tools retain the saved Profile. Changed tools,
missing access, or uncertain refresh results stop that attempt with recovery
instructions. Opening the module, **Refresh connection**, and confirmation do
not run discovery. A Profile-preparation failure now produces a bounded
explanation instead of a generic unavailable response.

Manual recovery, when requested by the error, is under **System → Settings →
Connections → connection menu → Setup → Tools → Discover tools**. The button is
inside the connection setup, not on the Connections grid. **Refresh saved state**
only reads saved status and does not renew catalog readiness. Changed tool
definitions require local Profile review; expiry alone does not require re-saving
an unchanged Profile.

Catalog preparation failures do not mean that pairing or an iMessage send ran.
If tool refresh has an unknown result, the panel says that pairing or connection
review did not start; that uncertainty remains owned by the tool connection.
Inspect its **Tools** setup before continuing. A later successful, independently
admitted catalog permits a new explicit review without replaying the uncertain
request. A confirmed refusal before refresh or a confirmed catalog reservation
rollback is a recoverable failure instead. Pending operations, lost responses
and uncertain OAuth refreshes still block automatic retry. An uncertain actual
channel action retains its separate warning through status refreshes.

When a paired Agent Profile has been edited, its old pairing still refers to
the previously reviewed revision. The panel explains the change and offers
**Pair again**. Confirm removal of the old pairing, then choose the same chat
and review the updated Profile and each remote-access permission. The Profile
and conversation type are preselected; reading conversation metadata, selecting
the chat, granting access and enabling the listener remain explicit steps.
The new pairing starts a new Branespace conversation, while the previous local
conversation remains available. A failed or unconfirmed removal does not advance
the recovery automatically. If using an older Shell without **Pair again**,
choose **Remove pairing**, confirm, and then pair the same chat again.

Version 0.1.4 fixes a confirmed rejection of native `any;-;` direct-chat IDs.
Both `any;-;` and `iMessage;-;` are accepted only with explicit iMessage service,
a single matching participant, and complete account evidence. The exact native
chat ID and account login remain unchanged; route drift still stops work. Replace
and activate this release before retrying a self-chat that already exists but was
excluded by earlier versions. No additional macOS permission is needed for this
parsing correction.

1. Open **System → Modules → iMessage**. The panel identifies the helper and
   pins its path and SHA-256 internally; no settings file is needed.
2. If needed, choose **Install iMessage helper** and review the fixed Homebrew
   installation. Homebrew must already be installed. Existing helpers are not
   silently updated. Open the macOS permission panes and Messages from this
   panel to complete the OS-controlled steps. Full Disk Access changes may
   require fully quitting and reopening the actual Branespace launcher.
3. Continue and choose the conversation type. **Choose a conversation** asks
   before reading bounded chat metadata. Select the direct conversation and a
   working saved Agent Profile by their displayed names.
4. Choose each authorization separately: Agent requests, replies/status, and
   action details/phone approvals. Full remote use needs all three. Review the
   exact pairing, then **Review and enable** its transport and Profile grants.
   Computer actions use the Profile resource's advertised shell with an approval
   for every operation. The review shows the exact action and time limits.
5. Choose **Send test message** and confirm the displayed destination and text.
   Helper acceptance is not proof of delivery: check the iPhone. An uncertain
   result is never retried automatically.

The Mac must stay awake, online and running Core. Closing the module window does
not stop listening. Enabled managed routes resume fresh intake after Core startup
recovery, with their original reviewed identities and policy. Old messages,
approvals and uncertain sends are not replayed. A listener failure pauses the
route; after fixing its cause, explicitly review and enable it again.

**Pause connection** fences new work; **Remove pairing** revokes the route and
retains its local conversation. Existing CLI routes without a reviewed host
policy need a new local pairing for managed listening. Plugin/helper/Profile
identity changes require review and pairing, not silent adoption.

Native checks do not inspect the inbox or prove helper compatibility. Metadata
inspection and an explicit test send establish separate facts. The current
implementation has not been verified against a real Mac/iPhone account.

## Advanced foreground setup

Prerequisites: Python 3.14, this Core revision, the independent plugin source,
an initialized private Branespace home, and an already configured working
function-tool Agent Profile. Set up its model credentials, computer resource and
tool connections locally. Do not place secrets in channel settings.

A compatible `imsg` helper must be selected separately and its resolved executable
SHA-256 pinned. No helper build has yet been qualified on a real Messages account.
The helper must expose complete account, direct-chat and participant evidence;
missing fields fail closed. Installation and native permission changes require
explicit local actions; updates are never automatic. With this advanced CLI path
the signed-in Mac must remain awake, online and running the foreground host.
There is no public listener or tunnel.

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
never silently adopted. This advanced command remains a foreground host; the
guided module uses Core-managed listening. No separate plugin login service,
Registry publication or web-repository change is included.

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
