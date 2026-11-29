import { canonicalJsonV1, canonicalJsonV1Bytes, type CanonicalJsonValue } from "../../../presenter/canonicalJson";
import type { DocumentCall, WorkspaceConversation, WorkspaceDocument } from "../../../contracts/plugins/workspaceDocument";
import { requireExactRecord, requireIdentity, requireString } from "../../agents/agenticProjectionValidation";
import { MAX_SESSION_TITLE } from "../../agents/agentSessionProjections";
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
  stop: AbortController;
  active?: { grant: string; selection: string; stop: AbortController };
  review?: { selection: string; result: Promise<string | undefined> };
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

function documentCoordinate(doc?: WorkspaceDocument) {
  if (!doc) return null;
  const view = doc.view;
  return {
    mount: doc.mountId,
    label: doc.label,
    epoch: doc.epoch,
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
  const attachments = new Map<string, Attachment>();
  const openings = new WeakMap<WorkspaceDocument, Promise<WorkspaceConversation>>();
  let closed = false;

  async function send(session: string, action: string, body: Record<string, unknown>, signal?: AbortSignal) {
    return await client.post(`/api/v1/agent-sessions/${session}/workspace-document/${action}`, {
      body, headers: headers(), signal, maxResponseBytes: 120_000,
      errorDetails: { 409: ["workspace_profile_unavailable"], 503: ["workspace_review_storage_unavailable"] },
    }) as Record<string, unknown>;
  }
  function release(attachment: Attachment) {
    const previous = attachment.active;
    attachment.active = undefined;
    if (previous) {
      previous.stop.abort();
      void send(attachment.session, "close", { grant: previous.grant }).catch(() => {});
    }
  }
  function retire(attachment: Attachment) {
    const { session, doc, stop } = attachment;
    stop.abort();
    doc.detach();
    // Retiring the window also closes its grant on Core.
    attachment.active?.stop.abort();
    attachment.active = undefined;
    attachments.delete(session);
    openings.delete(doc);
    void send(session, "retire", { document: documentCoordinate(doc) }).catch(() => {});
  }

  async function register(doc: WorkspaceDocument): Promise<WorkspaceConversation> {
    const reply = requireExactRecord(await client.post("/api/v1/workspace-documents/conversation", {
      headers: headers(), body: { document: documentCoordinate(doc) }, maxResponseBytes: 4096,
    }), ["session_id", "title"]);
    const sessionId = requireIdentity(reply.session_id, "App conversation");
    const title = requireString(reply.title, 1, MAX_SESSION_TITLE, "App conversation title");
    if (closed || doc.signal.aborted) {
      void send(sessionId, "retire", { document: documentCoordinate(doc) }).catch(() => {});
      throw new Error("The app document closed while opening its conversation.");
    }
    if (attachments.has(sessionId)) throw new Error("The conversation already belongs to another document.");
    const attachment = { session: sessionId, doc, stop: new AbortController() };
    attachments.set(sessionId, attachment);
    doc.signal.addEventListener("abort", () => retire(attachment), { once: true, signal: attachment.stop.signal });
    return { sessionId, title };
  }
  function open(doc: WorkspaceDocument) {
    if (closed || doc.signal.aborted) return Promise.reject(new Error("The app document has closed."));
    let pending = openings.get(doc);
    if (!pending) {
      pending = register(doc).catch(error => { openings.delete(doc); throw error; });
      openings.set(doc, pending);
    }
    return pending;
  }
  function requireStandaloneChat(session: string) {
    if (attachments.has(session)) throw new ApiClientError(chooseAgent, "invalid_request", undefined, "workspace_profile_unavailable");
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
      if (attachment.active?.grant === grant) {
        attachment.doc.detach();
        release(attachment);
      }
    }
  }
  async function prepare(session: string, body: Selection, history = false, signal?: AbortSignal) {
    const attached = attachments.get(session);
    if (!attached && !history) return undefined;
    const selection = {
      preset_id: body.preset_id,
      expected_revision: body.expected_revision,
      computer_allowance: body.computer_allowance,
      delegation_lifetime_seconds: body.delegation_lifetime_seconds,
    };
    const key = JSON.stringify(selection);
    if (attached?.review) {
      if (attached.review.selection !== key) throw new Error("Finish the open sharing review before changing profiles.");
      const grant = await attached.review.result;
      signal?.throwIfAborted();
      return grant;
    }
    if (attached?.active?.selection === key && !history) return attached.active.grant;
    if (attached) release(attached);
    const result = reviewAndAttach(session, selection, key, attached, signal);
    if (!attached) return result;
    attached.review = { selection: key, result };
    try { return await result; }
    finally { attached.review = undefined; }
  }
  async function reviewAndAttach(session: string, selection: Selection, key: string, attached?: Attachment, signal?: AbortSignal) {
    const document = documentCoordinate(attached?.doc);
    const checkCurrent = () => {
      if (signal?.aborted || (attached && (attached !== attachments.get(session) || attached.stop.signal.aborted))) {
        throw new Error("The open document changed. Review sharing again.");
      }
    };
    let packet;
    try {
      packet = await send(session, "review", { ...selection, document }, signal);
    } catch (error) {
      if (error instanceof ApiClientError && error.detailCode === "workspace_profile_unavailable") {
        throw new ApiClientError(chooseAgent, "invalid_request", undefined, "workspace_profile_unavailable");
      }
      throw error;
    }
    checkCurrent();
    if (packet.review === null && !attached) return undefined;
    const review = packet.review as Review | undefined;
    if (!sign || !review || review.conversation !== session || review.profile !== selection.preset_id ||
        review.revision !== selection.expected_revision ||
        canonicalJsonV1(review.document as CanonicalJsonValue) !== canonicalJsonV1(document as CanonicalJsonValue) ||
        !Array.isArray(review.recipients) || !review.recipients.length || !Array.isArray(review.new_recipients)) {
      throw new Error("The sharing review does not match the selected chat, profile and document.");
    }
    const bytes = await crypto.subtle.digest("SHA-256", canonical(review));
    const fingerprint = Array.from(new Uint8Array(bytes), byte => byte.toString(16).padStart(2, "0")).join("");
    if (packet.fingerprint !== fingerprint) throw new Error("The sharing review changed.");
    checkCurrent();
    if (!window.confirm(describeReview(review, attached?.doc.view.title))) {
      throw new ApiClientError("Sharing was cancelled.", "invalid_request", undefined, "workspace_review_cancelled");
    }
    checkCurrent();
    const signature = await sign(fingerprint);
    checkCurrent();
    const response = await send(session, "accept", { review_id: review.review_id, signature }, signal);
    try { checkCurrent(); }
    catch (error) {
      if (typeof response.grant === "string") void send(session, "close", { grant: response.grant }).catch(() => {});
      throw error;
    }
    if (!attached) return undefined;
    if (typeof response.grant !== "string") throw new Error("The document connection could not be confirmed.");
    const grant = response.grant;
    const stop = new AbortController();
    attached.active = { grant, selection: key, stop };
    void serve(attached, grant, AbortSignal.any([stop.signal, attached.stop.signal, attached.doc.signal]));
    return grant;
  }
  async function prepareSubmission(session: string, selection: Selection, history = false, signal?: AbortSignal) {
    try {
      return await prepare(session, selection, history, signal);
    } catch (error) {
      // Review precedes submission. The caller can release its pending slot on a definite refusal.
      if (error instanceof ApiClientError && error.kind === "invalid_request") throw error;
      const code = error instanceof ApiClientError && error.detailCode === "workspace_review_storage_unavailable"
        ? error.detailCode : "workspace_review_unavailable";
      throw new ApiClientError(error instanceof Error ? error.message : "Review document sharing again.", "invalid_request", undefined, code);
    }
  }
  return {
    open, prepare: prepareSubmission, requireStandaloneChat,
    lifetime: (session: string) => attachments.get(session)?.stop.signal,
    close() { closed = true; for (const attachment of attachments.values()) retire(attachment); },
  };
}
