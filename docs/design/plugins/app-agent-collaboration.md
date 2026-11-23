# An Agent beside the open app

**Owner brief · R&D proposal · 23 November 2026.** A person opens **Ask Agent** in Shumbark and asks for four chairs around their table, evening light and a pendant. They say “make the chairs wooden,” inspect the revised scene and choose **Apply** once. Keep the scene visible beside the ordinary Branespace conversation. Use its Profile picker, history, Memory settings and approvals. If a Profile cannot use app tools, offer **Choose a compatible profile** before sharing anything.

## What we can reuse

At Core `c0c1583ad406` and plugins `0a50ba45acd8`, the Shell already hosts exact-release app frames and human-directed file saves. Agent Runs already have a model-facing tool catalogue, policy checks, tool results and another model round. Shumbark already describes scenes, validates changes, previews them and applies a review as one undo step. Its current description can omit objects in a large scene. Cutroom already has a searchable project record, a card and a contextual editor that proposes a reviewed record update. A workspace file save and a record update are distinct operations. [App SDK](../../../shell/web/public/plugin-app-api.d.ts) · [Installed views](../../adr/decisions/surfaces/ADR-153-installed-plugin-sandboxed-view-application-boundary.md) · [Agent tools](../../adr/decisions/agents/ADR-159-profile-bound-agent-tools-and-resilient-invocation-boundary.md)

The missing link runs from a tool call in Core to the exact browser window holding unsaved work, then back into **that same turn**. A Shell button alone cannot supply this. OpenAI and Ollama currently declare the contextual function-tool contract. Check the chosen Profile, engine and exact model at use time. Anthropic, Gemini and vLLM structured text support by itself is insufficient.

## The contract for both app teams

An app opts in on its workspace view with a versioned declaration of two operations and their bounded data schemas. Its JavaScript implements both. Core brokers registered capability calls through the trusted Shell to that frame’s existing private message port. The reply must match the pending Run, call and live mount. Shumbark and Cutroom can supply their own vocabulary and validators without app-specific Core code or Python.

| Operation | What the app receives | What the app returns or shows |
| --- | --- | --- |
| `describe` | A request for an overview, selection, viewport or a page of objects. Follow-up requests carry the snapshot revision and opaque cursor or object reference. | Bounded structured data, a revision and an optional next cursor. A stale cursor requests a fresh read. Geometry and footage stay in the editor. |
| `propose` | A change set in the app’s declared format, its base revision and, for refinements, the preview being replaced. | Validation errors the Agent can correct this turn, or an acknowledged preview the person can Apply or Discard. An invalid refinement preserves the prior preview. Apply rechecks the revision and makes one undo step. Save stays a separate human action. |

The Shell owns the chat and shows the app, document, model and destination before sharing. The frame receives only the app request. One consent covers repeated reads and previews for that conversation, verified app release, live mount, document and reviewed recipients. A different recipient or document requires a fresh choice. Local-only covers every recipient, including Memory. Scene text stays untrusted data. Closing the window retires access and rejects late replies. A dispatched call with no acknowledgement keeps its outcome unknown. A provider request already sent can still incur a charge. Ordinary chats should create zero app bindings, extra requests or polls.

## Landings and release tradeoffs

| Landing | Effort estimate and main risk |
| --- | --- |
| Local Shumbark first | **3–5 engineering days** across Core/Shell, assuming the Studio adapter is built alongside them. Deliver the opt-in bridge and ordinary chat, then the full inspect → rejected proposal → corrected preview → Apply/Undo loop with a tool-capable local model. The main risk is getting replies to the right Run after an edit, close or remount. |
| Hosted profile and second app | **2–4 additional engineering days** with both app owners available. Verify OpenAI recipient disclosure, Cutroom refinement, close mid-turn and unchanged ordinary chat. Measure local bridge round-trip p50/p95 separately from model latency, plus ordinary-chat request counts and latency versus the same baseline. Hand-test one frozen commit per repo with the checks run on that exact pair. |
| After the heart | Rendered frames add image disclosure and payload budgets. Save-linked scene cards add durable record identity, publication consent and reopen behavior. Meshes add a generator contract, editable asset validation, weights, licensing and guided setup. Ollama already has reviewed installation and model acquisition. Additional model adapters can land independently. LLaMA-Mesh’s authors specify non-commercial use plus Llama 3.1 terms. [Model terms](https://huggingface.co/Zhengyi/LLaMA-Mesh#licenseterms-of-use) |

**Decision requested.** Approve the two-operation, window-scoped design and the first two landings as the v1 requirement. Amend the existing view and Agent-tool decisions through the [ADR register](../../adr/README.md), including their affected consent and model-disclosure rules. Keep rendered frames, cross-chat discovery, mesh setup and additional providers separately deliverable. These are planning estimates for integrated R&D and depend on the app adapters and a compatible local model. Release qualification is a separate step.
