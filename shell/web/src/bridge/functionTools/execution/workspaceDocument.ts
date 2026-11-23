import { canonicalJsonV1, canonicalJsonV1Bytes, type CanonicalJsonValue } from "../../../presenter/canonicalJson";
import type { DocumentCall, WorkspaceDocument } from "../../../contracts/plugins/workspaceDocument";
import { ApiClientError } from "../../transport/apiClient";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";

interface Selection {
  preset_id: string;
  expected_revision: string;
  computer_allowance: number;
  delegation_lifetime_seconds: number;
}
interface Attachment {
  session: string;
  doc: WorkspaceDocument;
  mount: string;
  stop: AbortController;
}
interface Review {
  review_id: string;
  profile: string;
  conversation: string;
  revision: string;
  document: ReturnType<typeof documentCoordinate>;
  recipients: string[];
  new_recipients: string[];
}

const chooseAgent = "Choose an Agent profile with tool support in the profile picker to work with this app.";

function documentCoordinate(attached?: Attachment) {
  if (!attached) return null;
  const view = attached.doc.view;
  return {
    mount: attached.mount,
    label: attached.doc.label,
    epoch: attached.doc.epoch,
    coordinate: {
      declaring_plugin_id: view.declaringPluginId,
      plugin_version: view.pluginVersion,
      view_type_id: view.viewTypeId,
      manifest_digest: view.manifestDigest,
      declaration_digest: view.declarationDigest,
      activation_lifecycle_revision: view.activationLifecycleRevision,
      runtime_artifact_revision: view.runtimeArtifactRevision,
    },
  };
}

function plain(value: string) {
  return value.replace(/[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/g, " ");
}
function describeReview(review: Review, appTitle?: string) {
  const lines = [];
  if (review.document) {
    const app = plain(appTitle || review.document.coordinate.declaring_plugin_id);
    lines.push(`Let this chat read “${plain(review.document.label)}” in ${app} and suggest changes for you to apply?`, "");
  }
  lines.push("Recipients for this turn", ...review.recipients.map(name => "• " + plain(name)));
  if (review.new_recipients.length) {
    lines.push("", "Share this chat’s history with these new recipients?",
      ...review.new_recipients.map(name => "• " + plain(name)));
  }
  return lines.join("\n");
}
const canonical = (value: unknown) => canonicalJsonV1Bytes(value as CanonicalJsonValue);

export function createWorkspaceDocumentConnection(
  client: TrustedRouteClient,
  headers: () => Record<string, string>,
  sign: ((digest: string) => Promise<string>) | undefined,
) {
  let selected: Attachment | undefined;
  let active: { session: string; grant: string; selection: string; stop: AbortController } | undefined;

  async function send(session: string, action: string, body: Record<string, unknown>, signal?: AbortSignal) {
    return await client.post(`/api/v1/agent-sessions/${session}/workspace-document/${action}`, {
      body, headers: headers(), signal, maxResponseBytes: 120_000,
      errorDetails: { 409: ["workspace_profile_unavailable"] },
    }) as Record<string, unknown>;
  }
  function release() {
    const previous = active;
    active = undefined;
    if (previous) {
      previous.stop.abort();
      void send(previous.session, "close", { grant: previous.grant }).catch(() => {});
    }
  }
  function select(session?: string, doc?: WorkspaceDocument) {
    if (selected?.doc === doc && selected?.session === session) return;
    const previous = selected;
    selected = undefined;
    previous?.stop.abort();
    previous?.doc.detach();
    release();
    if (session && doc && !doc.signal.aborted) {
      const stop = new AbortController();
      selected = { session, doc, stop, mount: crypto.randomUUID() };
      doc.signal.addEventListener("abort", () => select(), { once: true, signal: stop.signal });
    }
  }
  function requireStandaloneChat(session: string) {
    if (selected?.session === session) throw new ApiClientError(chooseAgent, "invalid_request");
  }
  async function serve(attachment: Attachment, grant: string, signal: AbortSignal) {
    try {
      while (!signal.aborted) {
        const packet = await send(attachment.session, "poll", { grant }, signal);
        if (packet.call == null) continue;
        const call = packet.call as DocumentCall;
        const reply = await attachment.doc.deliver(call, signal);
        await send(attachment.session, "reply", { grant, call_id: call.id, reply }, signal);
      }
    } catch {
      if (active?.grant === grant) {
        attachment.doc.detach();
        release();
      }
    }
  }
  async function prepare(session: string, body: Selection, history = false, signal?: AbortSignal) {
    const attached = selected?.session === session ? selected : undefined;
    if (!attached && !history) return undefined;
    const selection = {
      preset_id: body.preset_id,
      expected_revision: body.expected_revision,
      computer_allowance: body.computer_allowance,
      delegation_lifetime_seconds: body.delegation_lifetime_seconds,
    };
    const key = JSON.stringify(selection);
    if (active?.session === session && active.selection === key && !history) return active.grant;
    release();
    const document = documentCoordinate(attached);
    const checkCurrent = () => {
      if (signal?.aborted || (attached && (attached !== selected || attached.stop.signal.aborted))) {
        throw new Error("The open document changed. Review sharing again.");
      }
    };
    let packet;
    try {
      packet = await send(session, "review", { ...selection, document }, signal);
    } catch (error) {
      if (error instanceof ApiClientError && error.detailCode === "workspace_profile_unavailable") {
        throw new ApiClientError(chooseAgent, "invalid_request");
      }
      throw error;
    }
    checkCurrent();
    if (packet.review === null && !attached) return undefined;
    const review = packet.review as Review | undefined;
    if (!sign || !review || review.conversation !== session || review.profile !== body.preset_id ||
        review.revision !== body.expected_revision ||
        canonicalJsonV1(review.document as CanonicalJsonValue) !== canonicalJsonV1(document as CanonicalJsonValue) ||
        !Array.isArray(review.recipients) || !review.recipients.length || !Array.isArray(review.new_recipients)) {
      throw new Error("The sharing review does not match the selected chat, profile and document.");
    }
    const bytes = await crypto.subtle.digest("SHA-256", canonical(review));
    const fingerprint = Array.from(new Uint8Array(bytes), byte => byte.toString(16).padStart(2, "0")).join("");
    if (packet.fingerprint !== fingerprint) throw new Error("The sharing review changed.");
    checkCurrent();
    if (!window.confirm(describeReview(review, attached?.doc.view.title))) throw new Error("Sharing was cancelled.");
    checkCurrent();
    const signature = await sign(fingerprint);
    checkCurrent();
    const response = await send(session, "accept", { review_id: review.review_id, signature }, signal);
    checkCurrent();
    if (!attached) return undefined;
    if (typeof response.grant !== "string") throw new Error("The document connection could not be confirmed.");
    const grant = response.grant;
    const stop = new AbortController();
    active = { session, grant, selection: key, stop };
    void serve(attached, grant, AbortSignal.any([stop.signal, attached.stop.signal, attached.doc.signal]));
    return grant;
  }
  async function prepareSubmission(session: string, selection: Selection, history = false, signal?: AbortSignal) {
    try {
      return await prepare(session, selection, history, signal);
    } catch (error) {
      // Review precedes submission. The caller can release its pending slot on a definite refusal.
      throw new ApiClientError(error instanceof Error ? error.message : "Review document sharing again.", "invalid_request");
    }
  }
  return { select, prepare: prepareSubmission, requireStandaloneChat, close: () => select() };
}
