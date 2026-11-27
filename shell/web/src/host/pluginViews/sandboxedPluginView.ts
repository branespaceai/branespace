import { isWorkspaceAppVersion } from "../../contracts/plugins/pluginViews";
import {
  SANDBOX_VIEW_PROTOCOL, SANDBOX_VIEW_PROTOCOL_V2, SANDBOX_VIEW_PROTOCOL_V3, SANDBOX_VIEW_PROTOCOL_V4, SANDBOX_VIEW_PROTOCOL_V5, SANDBOX_VIEW_PROTOCOL_V6, SANDBOX_VIEW_PROTOCOL_V7,
  SANDBOX_VIEW_HOST_PROTOCOL, parseRequest, safeRequestAddress, isReadyMessage,
  messageWithinBound, toolResultReplyWithinBound, hostMessage, acceptV5RequestSequence, type ParsedRequest, type SandboxViewMethod,
} from "./sandboxViewProtocol";
export { SANDBOX_VIEW_PROTOCOL, SANDBOX_VIEW_PROTOCOL_V2, SANDBOX_VIEW_PROTOCOL_V3, SANDBOX_VIEW_PROTOCOL_V4, SANDBOX_VIEW_PROTOCOL_V5, SANDBOX_VIEW_PROTOCOL_V6, SANDBOX_VIEW_HOST_PROTOCOL } from "./sandboxViewProtocol";
import { PluginFileHost } from "./pluginFileHost";
import { LiveAppDocument } from "../workspace/appAgent/liveAppDocument";
import type { Disposable } from "../../composition/contracts";
import type {
  DomainRecord,
  DomainRecordDocument,
  DomainRecordOperations,
  DomainRecordPage,
  DomainRecordType,
  DomainRecordTypeCatalog,
  DomainRecordTypeReference,
} from "../../contracts/records/domainRecords";
import type {
  PluginViewOperations,
  PluginViewRecordOperation,
  PluginViewTypeDescriptor,
  PluginViewOperationResult,
  PluginFilePreview,
} from "../../contracts/plugins/pluginViews";
import type { JsonValue } from "../../contracts/plugins/pluginSettings";
import { MAX_PLUGIN_VIEW_OPERATION_REPLY_BYTES, MAX_PLUGIN_VIEW_OPERATION_RESULT_BYTES } from "../../contracts/plugins/pluginViews";
import { samePluginViewCoordinate } from "../../bridge/plugins/pluginViewClient";
import type { DomainRecordPresentationOutcome } from "../recordPresentations/domainRecordPresentationHost";
import { observePluginViewAppearance, readPluginViewAppearance } from "./pluginViewAppearance";

export const SANDBOX_VIEW_HOST_PATH = "/plugin-view-host.html";

const MAX_IN_FLIGHT = 16;
const MAX_ISSUED_CURSORS = 256;
const MAX_SEEN_REQUESTS = 1_024;
const MAX_REQUESTS_PER_WINDOW = 64;
const REQUEST_RATE_WINDOW_MS = 10_000;
const HANDSHAKE_DEADLINE_MS = 5_000;
const RECORD_REQUEST_DEADLINE_MS = 30_000;
const PRESENTATION_REQUEST_DEADLINE_MS = 30 * 60_000;
type SandboxViewErrorCode =
  | "invalid_request"
  | "not_found"
  | "not_current"
  | "rate_limited"
  | "deadline_exceeded"
  | "unavailable"
  | "internal_error";

export interface SandboxedPluginPresentationGateway {
  presentCreate(
    reference: DomainRecordTypeReference,
    signal?: AbortSignal,
  ): Promise<DomainRecordPresentationOutcome>;
  presentUpdate(
    reference: DomainRecordTypeReference,
    recordId: string,
    signal?: AbortSignal,
  ): Promise<DomainRecordPresentationOutcome>;
  presentDelete(
    reference: DomainRecordTypeReference,
    recordId: string,
    signal?: AbortSignal,
  ): Promise<DomainRecordPresentationOutcome>;
}

/** Host-bound target identity; plugin requests cannot choose or replace it. */
export interface SandboxedPluginContextualSubject extends DomainRecordTypeReference {
  readonly kind: "domain_record";
  readonly recordId: string;
  readonly observedRevision: number;
  readonly authorityId?: string;
}

export interface SandboxedPluginContextualGateway {
  readonly subject: SandboxedPluginContextualSubject;
  read(signal: AbortSignal): Promise<{
    readonly subject: SandboxedPluginContextualSubject;
    readonly record: DomainRecord;
    readonly host: { readonly theme: "light" | "dark"; readonly displayMode: "inline" | "expanded" };
  }>;
  proposeUpdate(proposal: {
    readonly expectedRevision: number;
    readonly document: DomainRecordDocument;
  }, signal: AbortSignal): Promise<DomainRecordPresentationOutcome>;
}

export interface SandboxedPluginViewOptions {
  readonly view: PluginViewTypeDescriptor;
  readonly pluginViews: PluginViewOperations;
  readonly domainRecords?: DomainRecordOperations;
  readonly operations?: {
    invoke(operationId: string, payload: Readonly<Record<string, JsonValue>>, signal: AbortSignal): Promise<PluginViewOperationResult>;
  };
  readonly presentations: SandboxedPluginPresentationGateway;
  readonly contextual?: SandboxedPluginContextualGateway;
  readonly filePreview?: { read(signal: AbortSignal): Promise<PluginFilePreview> };
  readonly toolResult?: {
    readonly resultId: string;
    readonly conversationId: string;
    read(signal: AbortSignal, includeRecordLabels?: true): Promise<Readonly<Record<string, JsonValue>>>;
  };
  readonly onTerminated?: (message: string) => void;
  readonly onAgentDocument?: (document: LiveAppDocument | undefined) => void;
  readonly onAgentConversation?: (document: LiveAppDocument) => void;
  /** Test seam retained inside the trusted host; never exposed to a plugin. */
  readonly postHostChallenge?: (
    target: Window,
    message: Readonly<Record<string, unknown>>,
    port: MessagePort,
  ) => void;
}

class NotCurrentError extends Error {}
class NotFoundError extends Error {}

/**
 * One disposable ADR-153 opaque-origin frame and its closed record bridge.
 * It never exposes the bearer-bearing route client or direct mutations.
 */
export class SandboxedPluginViewController implements Disposable {
  readonly #abort = new AbortController();
  readonly #mountNonce = randomNonce(24);
  readonly #hostChallenge = randomNonce(24);
  readonly #seenRequestIds = new Set<string>();
  readonly #issuedCursors = new Map<string, Set<string>>();
  readonly #requestTimes: number[] = [];
  #iframe: HTMLIFrameElement | undefined;
  #controlPort: MessagePort | undefined;
  #port: MessagePort | undefined;
  #scriptBytesBase64: string | undefined;
  #styleBytesBase64: string | undefined;
  #hostReady = false;
  #hostInstalled = false;
  #ready = false;
  #disposed = false;
  #inFlight = 0;
  #lastSequence = 0;
  #fileHost: PluginFileHost | undefined;
  #agentDocument: LiveAppDocument | undefined;
  #documentEpoch = 0;
  #agentWindowId?: string;
  #handshakeTimer: number | undefined;
  #mountResolve: (() => void) | undefined;
  #mountReject: ((reason?: unknown) => void) | undefined;
  #appearanceSubscription: Disposable | undefined;

  constructor(readonly options: SandboxedPluginViewOptions) {}

  private get protocol(): string {
    if (this.options.view.bridgeVersion === 7) return SANDBOX_VIEW_PROTOCOL_V7;
    return this.options.view.bridgeVersion === 6 ? SANDBOX_VIEW_PROTOCOL_V6 :
      this.options.view.bridgeVersion === 5 ? SANDBOX_VIEW_PROTOCOL_V5 :
      this.options.view.bridgeVersion === 4 ? SANDBOX_VIEW_PROTOCOL_V4 :
      this.options.view.bridgeVersion === 3 ? SANDBOX_VIEW_PROTOCOL_V3 :
      this.options.view.bridgeVersion === 2 ? SANDBOX_VIEW_PROTOCOL_V2 : SANDBOX_VIEW_PROTOCOL;
  }

  async mount(container: HTMLElement): Promise<void> {
    if (this.#disposed || this.#iframe !== undefined) {
      throw new Error("Sandboxed plugin view cannot be mounted.");
    }
    const currentTypes = await this.revalidateCurrent(this.#abort.signal);
    if (this.#disposed) throw new Error("Sandboxed plugin view was closed.");
    // Current record-type closure is proven before any executable byte is read.
    void currentTypes;
    const assets = await Promise.all(
      this.options.view.assets.filter(asset => asset.role === "script" || asset.role === "style").map(async (asset) => {
        const response = await this.options.pluginViews.readPluginViewAsset({
          view: this.options.view,
          asset,
          signal: this.#abort.signal,
        });
        const verified = await verifyUtf8Asset(
          response.bytesBase64,
          asset.sizeBytes,
          asset.contentDigest,
        );
        return { role: asset.role, bytesBase64: response.bytesBase64, verified };
      }),
    );
    await this.revalidateCurrent(this.#abort.signal);
    if (this.#disposed) throw new Error("Sandboxed plugin view was closed.");
    const script = assets.find((asset) => asset.role === "script");
    const style = assets.find((asset) => asset.role === "style");
    if (script === undefined) throw new Error("Sandboxed plugin view script is unavailable.");
    // `verified` is intentionally consumed before mount; only the original
    // catalog-bound base64 crosses the private fixed-host control port.
    void script.verified;
    void style?.verified;
    this.#scriptBytesBase64 = script.bytesBase64;
    this.#styleBytesBase64 = style?.bytesBase64;
    const iframe = document.createElement("iframe");
    iframe.className = "sandbox-plugin-view-frame";
    iframe.title = this.options.view.title;
    iframe.setAttribute("sandbox", "allow-scripts");
    iframe.referrerPolicy = "no-referrer";
    iframe.src = exactPluginViewHostUrl(window.location, this.options.view);
    if (isWorkspaceAppVersion(this.options.view.bridgeVersion)) this.#fileHost = new PluginFileHost({
      view: this.options.view, signal: this.#abort.signal,
      isCurrent: async () => {
        if (this.#disposed) return false;
        try { await this.revalidateCurrent(this.#abort.signal); return !this.#disposed; } catch { return false; }
      },
    });
    this.#iframe = iframe;
    let loaded = false;
    iframe.addEventListener("load", () => {
      if (this.#disposed) return;
      if (loaded) {
        this.fail("The installed plugin view navigated unexpectedly.");
        return;
      }
      loaded = true;
      this.initializeHost();
    }, { signal: this.#abort.signal });
    iframe.addEventListener("error", () => {
      this.fail("The installed plugin view failed to load.");
    }, { signal: this.#abort.signal });
    const mounted = new Promise<void>((resolve, reject) => {
      this.#mountResolve = resolve;
      this.#mountReject = reject;
    });
    container.replaceChildren(iframe);
    return mounted;
  }

  dispose(): void {
    if (this.#disposed) return;
    this.#disposed = true;
    this.#abort.abort();
    this.#agentDocument?.close();
    if (this.#agentDocument) this.options.onAgentDocument?.(undefined);
    this.#agentDocument = undefined;
    this.#fileHost?.dispose();
    this.#fileHost = undefined;
    this.#appearanceSubscription?.dispose();
    this.#appearanceSubscription = undefined;
    if (this.#handshakeTimer !== undefined) {
      window.clearTimeout(this.#handshakeTimer);
      this.#handshakeTimer = undefined;
    }
    this.#port?.close();
    this.#port = undefined;
    this.#controlPort?.close();
    this.#controlPort = undefined;
    this.#scriptBytesBase64 = undefined;
    this.#styleBytesBase64 = undefined;
    const iframe = this.#iframe;
    this.#iframe = undefined;
    iframe?.remove();
    this.#mountReject?.(new Error("Sandboxed plugin view was closed."));
    this.#mountResolve = undefined;
    this.#mountReject = undefined;
    this.#issuedCursors.clear();
    this.#seenRequestIds.clear();
  }

  private initializeHost(): void {
    const frameWindow = this.#iframe?.contentWindow;
    if (frameWindow === null || frameWindow === undefined) {
      this.fail("The installed plugin view frame is unavailable.");
      return;
    }
    const channel = new MessageChannel();
    this.#controlPort = channel.port1;
    channel.port1.onmessage = (event) => this.onHostMessage(event.data);
    channel.port1.onmessageerror = () => {
      this.fail("The installed plugin view host sent an unreadable message.");
    };
    channel.port1.start();
    this.#handshakeTimer = window.setTimeout(() => {
      this.#handshakeTimer = undefined;
      if (!this.#ready) this.fail("The installed plugin view handshake timed out.");
    }, HANDSHAKE_DEADLINE_MS);
    const message = {
      protocol: SANDBOX_VIEW_HOST_PROTOCOL,
      kind: "challenge",
      challenge: this.#hostChallenge,
    } as const;
    if (this.options.postHostChallenge !== undefined) {
      this.options.postHostChallenge(frameWindow, message, channel.port2);
    } else {
      frameWindow.postMessage(message, "*", [channel.port2]);
    }
  }

  private onHostMessage(value: unknown): void {
    if (this.#disposed || !messageWithinBound(value)) {
      this.fail("The installed plugin view host sent an invalid message.");
      return;
    }
    const record = hostMessage(value, this.#hostChallenge);
    if (record === undefined) {
      this.fail("The installed plugin view host handshake was invalid.");
      return;
    }
    if (!this.#hostReady) {
      if (record.kind !== "ready") {
        this.fail("The installed plugin view host was not ready.");
        return;
      }
      this.#hostReady = true;
      this.installIntoHost();
      return;
    }
    if (record.kind === "failed") {
      this.fail("The installed plugin view could not start in its sandbox.");
      return;
    }
    if (record.kind !== "installed" || this.#hostInstalled) {
      this.fail("The installed plugin view host handshake was invalid.");
      return;
    }
    this.#hostInstalled = true;
    this.#controlPort?.close();
    this.#controlPort = undefined;
    this.#scriptBytesBase64 = undefined;
    this.#styleBytesBase64 = undefined;
  }

  private installIntoHost(): void {
    const controlPort = this.#controlPort;
    const scriptBytesBase64 = this.#scriptBytesBase64;
    if (controlPort === undefined || scriptBytesBase64 === undefined) {
      this.fail("The installed plugin view host is unavailable.");
      return;
    }
    const applicationChannel = new MessageChannel();
    this.#port = applicationChannel.port1;
    applicationChannel.port1.onmessage = (event) => this.onMessage(event.data);
    applicationChannel.port1.onmessageerror = () => {
      this.fail("The installed plugin view sent an unreadable message.");
    };
    applicationChannel.port1.start();
    controlPort.postMessage({
      protocol: SANDBOX_VIEW_HOST_PROTOCOL,
      kind: "install",
      challenge: this.#hostChallenge,
      mount_nonce: this.#mountNonce,
      view_type_id: this.options.view.viewTypeId,
      script_bytes_base64: scriptBytesBase64,
      ...(isWorkspaceAppVersion(this.options.view.bridgeVersion) ? { file_access: this.options.view.fileAccess ?? [], worker_access: this.options.view.workerAccess ?? false } : {}),
      ...(this.options.view.bridgeVersion === undefined ? {} : { application_protocol: this.protocol }),
      ...(this.#styleBytesBase64 === undefined
        ? {}
        : { style_bytes_base64: this.#styleBytesBase64 }),
    }, [applicationChannel.port2]);
  }

  private onMessage(value: unknown): void {
    if (this.#disposed) return;
    if (this.#ready && isWorkspaceAppVersion(this.options.view.bridgeVersion)) {
      const envelope = value as Record<string, unknown> | null;
      if (this.protocol === SANDBOX_VIEW_PROTOCOL_V6 && envelope?.protocol === this.protocol &&
          envelope.mount_nonce === this.#mountNonce && envelope.kind === "agent_document") {
        this.observeAgentDocument(envelope);
        return;
      }
      if (this.protocol === SANDBOX_VIEW_PROTOCOL_V6 && envelope?.protocol === this.protocol &&
          envelope.mount_nonce === this.#mountNonce && envelope.kind === "agent_conversation") {
        this.observeAgentConversation(envelope);
        return;
      }
      if (envelope && envelope.protocol === this.protocol && envelope.mount_nonce === this.#mountNonce &&
          envelope.kind === "terminate" && Object.keys(envelope).length === 3) {
        this.fail("The installed plugin app closed its connection.");
        return;
      }
      const address = safeRequestAddress(value, this.#mountNonce, this.protocol);
      if (address === undefined) {
        this.fail("The installed plugin app request could not be safely identified.");
        return;
      }
      // Consume first, including malformed/rate-refused requests. A duplicate
      // must never send a second result that settles the original live action.
      try { this.#lastSequence = acceptV5RequestSequence(address, this.#lastSequence); }
      catch { return; }
    }
    if (!messageWithinBound(value)) {
      this.fail("The installed plugin view sent an invalid message.");
      return;
    }
    if (!this.#ready) {
      if (!isReadyMessage(value, this.#mountNonce, this.protocol)) {
        this.fail("The installed plugin view handshake was invalid.");
        return;
      }
      this.#ready = true;
      if (this.#handshakeTimer !== undefined) {
        window.clearTimeout(this.#handshakeTimer);
        this.#handshakeTimer = undefined;
      }
      this.#mountResolve?.();
      this.#mountResolve = undefined;
      this.#mountReject = undefined;
      return;
    }
    const safelyAddressed = safeRequestAddress(value, this.#mountNonce, this.protocol);
    if (safelyAddressed === undefined) {
      this.fail("The installed plugin view request could not be safely identified.");
      return;
    }
    let request: ParsedRequest;
    try {
      request = parseRequest(value, this.#mountNonce, this.protocol);
    } catch {
      this.postError(safelyAddressed, "invalid_request", "The view request is invalid.");
      return;
    }
    if (!isWorkspaceAppVersion(this.options.view.bridgeVersion)) {
      if (this.#seenRequestIds.has(request.requestId)) {
        this.postError(request.requestId, "invalid_request", "The request identity was already used.");
        return;
      }
      if (this.#seenRequestIds.size >= MAX_SEEN_REQUESTS) {
        this.fail("The installed plugin view exhausted its request identity budget.");
        return;
      }
      this.#seenRequestIds.add(request.requestId);
    }
    if (!this.acceptRate() || this.#inFlight >= MAX_IN_FLIGHT) {
      this.postError(request.requestId, "rate_limited", "Too many view requests are in progress.");
      return;
    }
    this.#inFlight += 1;
    void this.executeRequest(request).finally(() => {
      this.#inFlight -= 1;
    });
  }

  private observeAgentDocument(message: Record<string, unknown>): void {
    const { label, epoch } = message;
    if (!this.#port || !this.options.view.agentAccess || Object.keys(message).length !== 5 ||
        typeof epoch !== "number" || !Number.isSafeInteger(epoch) || epoch <= this.#documentEpoch ||
        (label !== null && (typeof label !== "string" || !label.trim() || label.length > 128 ||
          /[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/u.test(label))) ||
        !this.acceptRate()) {
      this.fail("The app reported an invalid document change.");
      return;
    }
    this.#documentEpoch = epoch;
    this.#agentDocument?.close();
    this.#agentDocument = label === null ? undefined : new LiveAppDocument(
      this.options.view, label, epoch, this.#agentWindowId ??= crypto.randomUUID(), this.#mountNonce, this.#port,
      (signal) => this.revalidateCurrent(signal),
    );
    this.options.onAgentDocument?.(this.#agentDocument);
  }

  private observeAgentConversation(message: Record<string, unknown>): void {
    const { epoch } = message;
    if (!this.options.view.agentAccess || Object.keys(message).length !== 4 ||
        typeof epoch !== "number" || !Number.isSafeInteger(epoch) || epoch < 0 ||
        epoch > this.#documentEpoch || !this.acceptRate()) {
      this.fail("The app sent an invalid conversation request.");
      return;
    }
    if (epoch === this.#documentEpoch && this.#agentDocument && document.activeElement === this.#iframe &&
        navigator.userActivation?.isActive === true) this.options.onAgentConversation?.(this.#agentDocument);
  }

  private async executeRequest(request: ParsedRequest): Promise<void> {
    const controller = new AbortController();
    let timedOut = false;
    let operationRequested = false;
    const abort = () => controller.abort();
    this.#abort.signal.addEventListener("abort", abort, { once: true });
    const timer = window.setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, requestDeadlineMilliseconds(request.method));
    try {
      const types = await this.revalidateCurrent(controller.signal);
      if (request.method === "host.appearance.subscribe") {
        if (this.#disposed) return;
        if (timedOut) {
          this.postError(request.requestId, "deadline_exceeded", "The view request deadline elapsed.");
          return;
        }
        this.#appearanceSubscription ??= observePluginViewAppearance((appearance) => {
          this.#port?.postMessage({
            protocol: this.protocol,
            kind: "host_appearance_changed",
            mount_nonce: this.#mountNonce,
            appearance,
          });
        });
        this.postResponse(request, readPluginViewAppearance());
        return;
      }
      if (request.method === "files.open" || request.method === "files.save" || request.method === "files.export" || request.method === "files.release") {
        const permission = request.method === "files.release" ? "save" : request.method.slice("files.".length) as "open" | "save" | "export";
        if (!isWorkspaceAppVersion(this.options.view.bridgeVersion) || !this.options.view.fileAccess?.includes(permission) || !this.#fileHost)
          throw new NotFoundError();
        const result = await this.#fileHost.invoke(request, controller.signal);
        if (this.#disposed) return;
        // An entered physical action cannot be undone when release authority
        // changes while the browser picker/writer is open.
        try { await this.revalidateCurrent(controller.signal); }
        catch {
          this.postResponse(request, { outcome: result.outcome === "saved" || result.outcome === "outcome_unknown" || result.outcome === "download_started" ? "outcome_unknown" : "refused" });
          this.fail("The installed plugin app is no longer current.");
          return;
        }
        this.postResponse(request, result);
        return;
      }
      if (request.method === "assets.read") {
        const asset = this.options.view.assets.find(item => item.resourceId === request.resourceId && (item.role === "worker" || item.role === "data"));
        if (!isWorkspaceAppVersion(this.options.view.bridgeVersion) || !asset || (asset.role === "worker" && !this.options.view.workerAccess)) throw new NotFoundError();
        const response = await this.options.pluginViews.readPluginViewAsset({ view: this.options.view, asset, signal: controller.signal });
        const bytes = await verifyAssetBytes(response.bytesBase64, asset.sizeBytes, asset.contentDigest);
        if (asset.role === "worker") new TextDecoder("utf-8", { fatal: true }).decode(bytes);
        await this.revalidateCurrent(controller.signal);
        if (this.#disposed) return;
        if (timedOut) { this.postError(request.requestId, "deadline_exceeded", "The asset request deadline elapsed."); return; }
        this.postResponse(request, { resourceId: asset.resourceId, kind: asset.role,
          blob: new Blob([new Uint8Array(bytes).buffer], { type: asset.role === "worker" ? "text/javascript" : "application/octet-stream" }) });
        return;
      }
      if (request.method === "context.read" && this.options.view.bridgeVersion === 7) {
        const gateway = this.options.filePreview;
        if (!gateway) throw new NotCurrentError();
        const value = await gateway.read(controller.signal);
        await this.revalidateCurrent(controller.signal);
        if (!controller.signal.aborted) this.postResponse(request, value);
        else if (timedOut) this.postError(request.requestId, "deadline_exceeded", "The file preview request timed out.");
        return;
      }
      if (request.method === "context.read" && this.options.view.bridgeVersion === 4) {
        const gateway = this.options.toolResult;
        if (!gateway || !this.options.view.toolResultAccess) throw new NotCurrentError();
        const value = request.includeRecordLabels ? await gateway.read(controller.signal, true) : await gateway.read(controller.signal);
        await this.revalidateCurrent(controller.signal);
        const subject = value.subject as Record<string, JsonValue> | undefined;
        if (!subject || subject.kind !== "tool_result" || subject.result_id !== gateway.resultId ||
            subject.conversation_id !== gateway.conversationId) throw new NotCurrentError();
        if (timedOut) this.postError(request.requestId, "deadline_exceeded", "The view request deadline elapsed.");
        else this.postResponse(request, value);
        return;
      }
      if (request.method === "context.read" || request.method === "domain_records.propose_update") {
        const gateway = this.requireContextualGateway(request.method === "domain_records.propose_update");
        if (request.method === "context.read") {
          const context = await gateway.read(controller.signal);
          await this.revalidateCurrent(controller.signal);
          if (!sameContextualSubject(gateway.subject, context.subject) ||
              !recordMatchesSubject(context.record, gateway.subject)) throw new NotCurrentError();
          const result = {
            schema_version: 1,
            subject: {
              kind: context.subject.kind,
              declaring_plugin_id: context.subject.declaringPluginId,
              record_type_id: context.subject.recordTypeId,
              declaration_digest: context.subject.declarationDigest,
              record_id: context.subject.recordId,
              observed_revision: context.subject.observedRevision,
              ...(context.subject.authorityId === undefined ? {} : { authority_id: context.subject.authorityId }),
            },
            record: readBridgeResult(context.record),
            host: { theme: context.host.theme, display_mode: context.host.displayMode },
          };
          if (!messageWithinBound(result)) throw new TypeError();
          if (!timedOut) this.postResponse(request, result);
          else this.postError(request.requestId, "deadline_exceeded", "The view request deadline elapsed.");
        } else {
          // The host retains action identity and authority. A frame can only
          // submit an expected revision and complete document for human review.
          operationRequested = true;
          const outcome = await gateway.proposeUpdate({ expectedRevision: request.expectedRevision, document: request.document }, controller.signal);
          if (this.#disposed) return;
          await this.revalidateCurrent(controller.signal);
          this.postPresentationResponse(request, timedOut ? "outcome_unknown" : outcome);
        }
        return;
      }
      if (request.method === "plugin.operation") {
        operationRequested = this.options.operations !== undefined;
        const result = await this.options.operations?.invoke(request.operationId, request.payload, controller.signal)
          ?? { outcome: "refused" as const };
        if (this.#disposed) return;
        await this.revalidateCurrent(controller.signal);
        const message = {
          protocol: this.protocol, kind: "response", mount_nonce: this.#mountNonce,
          request_id: request.requestId, method: request.method,
          ...(timedOut ? { outcome: "outcome_unknown" } : result),
        };
        if ((result.outcome === "completed" && !messageWithinBound(result.result, MAX_PLUGIN_VIEW_OPERATION_RESULT_BYTES)) ||
            !messageWithinBound(message, MAX_PLUGIN_VIEW_OPERATION_REPLY_BYTES)) throw new TypeError();
        this.#port?.postMessage(message);
        return;
      }
      const access = this.options.view.recordAccess.find(
        (candidate) => candidate.recordTypeId === request.recordTypeId,
      );
      const recordType = types.get(request.recordTypeId);
      const requiredOperation = bridgeOperation(request.method);
      if (
        access === undefined ||
        recordType === undefined ||
        !access.operations.includes(requiredOperation)
      ) {
        throw new NotFoundError();
      }
      if (request.method === "domain_records.query") {
        const cursor = request.cursor;
        if (
          cursor !== undefined &&
          !this.#issuedCursors.get(request.recordTypeId)?.has(cursor)
        ) {
          this.postError(request.requestId, "invalid_request", "The query cursor was not issued to this view.");
          return;
        }
        const page = await this.options.domainRecords!.queryDomainRecords({
          ...reference(recordType),
          limit: request.limit ?? 50,
          ...(cursor === undefined ? {} : { cursor }),
          signal: controller.signal,
        });
        if (page.nextCursor !== undefined) this.rememberCursor(request.recordTypeId, page.nextCursor);
        this.postResponse(request, queryBridgeResult(page));
        return;
      }
      if (request.method === "domain_records.read") {
        const record = await this.options.domainRecords!.readDomainRecord({
          ...reference(recordType),
          recordId: request.recordId ?? "",
          signal: controller.signal,
        });
        if (record.lifecycleState !== "active" || record.document === null) {
          throw new NotFoundError();
        }
        this.postResponse(request, readBridgeResult(record));
        return;
      }
      const recordReference = reference(recordType);
      const outcome = request.method === "domain_records.present_create"
        ? await this.options.presentations.presentCreate(recordReference, controller.signal)
        : request.method === "domain_records.present_update"
          ? await this.options.presentations.presentUpdate(
            recordReference,
            request.recordId ?? "",
            controller.signal,
          )
          : await this.options.presentations.presentDelete(
            recordReference,
            request.recordId ?? "",
            controller.signal,
          );
      if (timedOut) {
        this.postError(request.requestId, "deadline_exceeded", "The view request deadline elapsed.");
        return;
      }
      this.postPresentationResponse(request, outcome);
    } catch (error) {
      if (this.#disposed) return;
      if (operationRequested) {
        this.#port?.postMessage({
          protocol: this.protocol, kind: "response", mount_nonce: this.#mountNonce,
          request_id: request.requestId, method: request.method, outcome: "outcome_unknown",
        });
        if (error instanceof NotCurrentError) queueMicrotask(() => this.fail("The installed plugin view is no longer current."));
      } else if (timedOut) {
        this.postError(request.requestId, "deadline_exceeded", "The view request deadline elapsed.");
      } else if (error instanceof NotCurrentError) {
        this.postError(request.requestId, "not_current", "The installed view is no longer current.");
        queueMicrotask(() => this.fail("The installed plugin view is no longer current."));
      } else if (error instanceof NotFoundError) {
        this.postError(request.requestId, "not_found", "The requested record is unavailable.");
      } else if (error instanceof TypeError) {
        this.postError(request.requestId, "internal_error", "The view operation returned invalid data.");
      } else {
        this.postError(request.requestId, "unavailable", "The requested view operation is unavailable.");
      }
    } finally {
      window.clearTimeout(timer);
      this.#abort.signal.removeEventListener("abort", abort);
    }
  }

  private async revalidateCurrent(
    signal: AbortSignal,
  ): Promise<ReadonlyMap<string, DomainRecordType>> {
    const pluginCatalog = await this.options.pluginViews.listPluginViewTypes({ signal });
    const currentView = pluginCatalog.viewTypes.find(
      (candidate) =>
        candidate.declaringPluginId === this.options.view.declaringPluginId &&
        candidate.viewTypeId === this.options.view.viewTypeId,
    );
    if (
      currentView === undefined ||
      !samePluginViewCoordinate(currentView, this.options.view)
    ) {
      throw new NotCurrentError();
    }
    if (currentView.bridgeVersion === 7) {
      if (!this.options.filePreview || !currentView.fileSubject || currentView.placement !== "contextual" ||
          currentView.recordAccess.length || currentView.operationAccess?.length) throw new NotCurrentError();
    } else if (currentView.bridgeVersion === 4) {
      if (!this.options.toolResult || !currentView.toolResultAccess || currentView.recordAccess.length || currentView.operationAccess?.length)
        throw new NotCurrentError();
    } else if (currentView.placement === "contextual") this.requireContextualGateway(false);
    if (currentView.recordAccess.length === 0) return new Map();
    if (!this.options.domainRecords) throw new NotCurrentError();
    const domainCatalog = await this.options.domainRecords.listDomainRecordTypes({ signal });
    return closeRecordTypes(currentView, domainCatalog);
  }

  private requireContextualGateway(proposal: boolean): SandboxedPluginContextualGateway {
    const view = this.options.view;
    const gateway = this.options.contextual;
    const subject = gateway?.subject;
    const access = view.recordAccess.find((entry) => entry.recordTypeId === subject?.recordTypeId &&
      entry.declarationDigest === subject.declarationDigest);
    if (view.bridgeVersion !== 3 || view.placement !== "contextual" || gateway === undefined ||
        subject?.kind !== "domain_record" || subject.declaringPluginId !== view.declaringPluginId ||
        !view.subjectAccess?.some((entry) => entry.kind === subject.kind && entry.recordTypeId === subject.recordTypeId &&
          entry.declarationDigest === subject.declarationDigest) ||
        !access?.operations.includes("read") || (proposal && !access.operations.includes("propose_update"))) {
      throw new NotCurrentError();
    }
    return gateway;
  }

  private postResponse(request: ParsedRequest, result: unknown): void {
    const response = {
      protocol: this.protocol,
      kind: "response",
      mount_nonce: this.#mountNonce,
      request_id: request.requestId,
      method: request.method,
      outcome: "completed",
      result,
    };
    if (this.#disposed) return;
    const withinBound = this.protocol === SANDBOX_VIEW_PROTOCOL_V4 && request.method === "context.read"
      ? toolResultReplyWithinBound(response) : messageWithinBound(response);
    if (withinBound) this.#port?.postMessage(response);
    else this.postError(request.requestId, "internal_error", "The view returned invalid data.");
  }

  private postPresentationResponse(
    request: ParsedRequest,
    outcome: DomainRecordPresentationOutcome,
  ): void {
    this.#port?.postMessage({
      protocol: this.protocol,
      kind: "response",
      mount_nonce: this.#mountNonce,
      request_id: request.requestId,
      method: request.method,
      outcome,
    });
  }

  private postError(
    requestId: string,
    code: SandboxViewErrorCode,
    message: string,
  ): void {
    this.#port?.postMessage({
      protocol: this.protocol,
      kind: "error",
      mount_nonce: this.#mountNonce,
      request_id: requestId,
      code,
      message,
    });
  }

  private rememberCursor(recordTypeId: string, cursor: string): void {
    let cursors = this.#issuedCursors.get(recordTypeId);
    if (cursors === undefined) {
      cursors = new Set();
      this.#issuedCursors.set(recordTypeId, cursors);
    }
    if (cursors.size >= MAX_ISSUED_CURSORS) {
      const oldest = cursors.values().next().value as string | undefined;
      if (oldest !== undefined) cursors.delete(oldest);
    }
    cursors.add(cursor);
  }

  private acceptRate(): boolean {
    const now = Date.now();
    while (
      this.#requestTimes.length > 0 &&
      (this.#requestTimes[0] ?? now) <= now - REQUEST_RATE_WINDOW_MS
    ) this.#requestTimes.shift();
    if (this.#requestTimes.length >= MAX_REQUESTS_PER_WINDOW) return false;
    this.#requestTimes.push(now);
    return true;
  }

  private fail(message: string): void {
    if (this.#disposed) return;
    this.options.onTerminated?.(message);
    this.dispose();
  }
}

function closeRecordTypes(
  view: PluginViewTypeDescriptor,
  catalog: DomainRecordTypeCatalog,
): ReadonlyMap<string, DomainRecordType> {
  const result = new Map<string, DomainRecordType>();
  for (const access of view.recordAccess) {
    const type = catalog.recordTypes.find(
      (candidate) =>
        candidate.recordTypeId === access.recordTypeId &&
        candidate.declaringPluginId === view.declaringPluginId &&
        candidate.declarationDigest === access.declarationDigest,
    );
    if (type === undefined) throw new NotCurrentError();
    result.set(access.recordTypeId, type);
  }
  return result;
}

function reference(recordType: DomainRecordType): DomainRecordTypeReference {
  return {
    declaringPluginId: recordType.declaringPluginId,
    recordTypeId: recordType.recordTypeId,
    declarationDigest: recordType.declarationDigest,
  };
}

function bridgeOperation(method: SandboxViewMethod): PluginViewRecordOperation {
  return method.slice("domain_records.".length) as PluginViewRecordOperation;
}

function requestDeadlineMilliseconds(method: SandboxViewMethod): number {
  return method === "domain_records.query" || method === "domain_records.read" || method === "context.read" || method === "host.appearance.subscribe" || method === "assets.read"
    ? RECORD_REQUEST_DEADLINE_MS
    : PRESENTATION_REQUEST_DEADLINE_MS;
}

function sameContextualSubject(left: SandboxedPluginContextualSubject, right: SandboxedPluginContextualSubject): boolean {
  return left.kind === right.kind && left.declaringPluginId === right.declaringPluginId &&
    left.recordTypeId === right.recordTypeId && left.declarationDigest === right.declarationDigest &&
    left.recordId === right.recordId && left.observedRevision === right.observedRevision && left.authorityId === right.authorityId;
}

function recordMatchesSubject(record: DomainRecord, subject: SandboxedPluginContextualSubject): boolean {
  return record.declaringPluginId === subject.declaringPluginId && record.recordTypeId === subject.recordTypeId &&
    record.declarationDigest === subject.declarationDigest && record.recordId === subject.recordId &&
    record.lifecycleState === "active" && record.document !== null;
}

function queryBridgeResult(page: DomainRecordPage): unknown {
  return {
    schema_version: 1,
    declaring_plugin_id: page.declaringPluginId,
    record_type_id: page.recordTypeId,
    declaration_digest: page.declarationDigest,
    corpus_revision: page.corpusRevision,
    records: page.records.map((record) => ({
      record_id: record.recordId,
      revision: record.revision,
      lifecycle_state: record.lifecycleState,
      label: record.label,
      summary: record.summary,
      created_event_sequence: record.createdEventSequence,
      created_at: record.createdAt,
      changed_event_sequence: record.changedEventSequence,
      changed_at: record.changedAt,
    })),
    ...(page.nextCursor === undefined ? {} : { next_cursor: page.nextCursor }),
  };
}

function readBridgeResult(record: DomainRecord): unknown {
  return {
    schema_version: 1,
    record: {
      record_id: record.recordId,
      revision: record.revision,
      lifecycle_state: record.lifecycleState,
      label: record.label,
      summary: record.summary,
      created_event_sequence: record.createdEventSequence,
      created_at: record.createdAt,
      changed_event_sequence: record.changedEventSequence,
      changed_at: record.changedAt,
      declaring_plugin_id: record.declaringPluginId,
      record_type_id: record.recordTypeId,
      declaration_digest: record.declarationDigest,
    },
    document: record.document,
    corpus_revision: record.corpusRevision,
  };
}

export function exactPluginViewHostUrl(location: Location = window.location, view?: PluginViewTypeDescriptor): string {
  const path = view && isWorkspaceAppVersion(view.bridgeVersion) ? (view.workerAccess ? "/plugin-worker-app-host.html" : "/plugin-app-host.html") : SANDBOX_VIEW_HOST_PATH;
  const url = new URL(path, location.href);
  if (
    url.origin !== location.origin ||
    url.pathname !== path ||
    url.search !== "" ||
    url.hash !== ""
  ) {
    throw new Error("The installed plugin view host URL is invalid.");
  }
  return url.href;
}

async function verifyUtf8Asset(
  bytesBase64: string,
  expectedSize: number,
  expectedDigest: string,
): Promise<string> {
  return new TextDecoder("utf-8", { fatal: true }).decode(await verifyAssetBytes(bytesBase64, expectedSize, expectedDigest));
}

async function verifyAssetBytes(bytesBase64: string, expectedSize: number, expectedDigest: string): Promise<Uint8Array> {
  const bytes = decodeBase64(bytesBase64);
  if (bytes.byteLength !== expectedSize) throw new Error("Plugin view asset size drifted.");
  const digest = await crypto.subtle.digest("SHA-256", new Uint8Array(bytes).buffer);
  const hex = [...new Uint8Array(digest)]
    .map((value) => value.toString(16).padStart(2, "0"))
    .join("");
  if (`sha256:${hex}` !== expectedDigest) {
    throw new Error("Plugin view asset digest drifted.");
  }
  return bytes;
}

function decodeBase64(value: string): Uint8Array {
  if (!isBase64(value)) throw new TypeError("Plugin view asset encoding is invalid.");
  const decoded = atob(value);
  const bytes = new Uint8Array(decoded.length);
  for (let index = 0; index < decoded.length; index += 1) {
    bytes[index] = decoded.charCodeAt(index);
  }
  return bytes;
}

function isBase64(value: string): boolean {
  const padding = value.endsWith("==") ? 2 : value.endsWith("=") ? 1 : 0;
  if (value.length % 4 !== 0 || /[^A-Za-z0-9+/]/.test(value.slice(0, value.length - padding))) return false;
  return btoa(atob(value)) === value;
}

function randomNonce(bytes: number): string {
  const buffer = new Uint8Array(bytes);
  crypto.getRandomValues(buffer);
  let binary = "";
  for (const value of buffer) binary += String.fromCharCode(value);
  return btoa(binary).replace(/\+/gu, "-").replace(/\//gu, "_").replace(/=+$/u, "");
}
