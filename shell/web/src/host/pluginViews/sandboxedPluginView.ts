import type { Disposable } from "../../composition/contracts";
import type {
  DomainRecord,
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
} from "../../contracts/plugins/pluginViews";
import type { JsonValue } from "../../contracts/plugins/pluginSettings";
import { MAX_PLUGIN_VIEW_OPERATION_REPLY_BYTES, MAX_PLUGIN_VIEW_OPERATION_RESULT_BYTES } from "../../contracts/plugins/pluginViews";
import { samePluginViewCoordinate } from "../../bridge/plugins/pluginViewClient";
import type { DomainRecordPresentationOutcome } from "../recordPresentations/domainRecordPresentationHost";
import {
  canonicalJsonV1Bytes,
  type CanonicalJsonValue,
} from "../../presenter/canonicalJson";

export const SANDBOX_VIEW_PROTOCOL = "branespace.sandbox_view.bridge.v1";
export const SANDBOX_VIEW_PROTOCOL_V2 = "branespace.sandbox_view.bridge.v2";
export const SANDBOX_VIEW_HOST_PROTOCOL = "branespace.sandbox_view.host.v1";
export const SANDBOX_VIEW_HOST_PATH = "/plugin-view-host.html";

const MAX_MESSAGE_BYTES = 1 * 1_024 * 1_024;
const MAX_IN_FLIGHT = 16;
const MAX_REQUEST_ID_LENGTH = 128;
const MAX_CURSOR_LENGTH = 512;
const MAX_ISSUED_CURSORS = 256;
const MAX_SEEN_REQUESTS = 1_024;
const MAX_REQUESTS_PER_WINDOW = 64;
const REQUEST_RATE_WINDOW_MS = 10_000;
const HANDSHAKE_DEADLINE_MS = 5_000;
const RECORD_REQUEST_DEADLINE_MS = 30_000;
const PRESENTATION_REQUEST_DEADLINE_MS = 30 * 60_000;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const ROUTE_ID = /^[a-z0-9](?:[a-z0-9._-]{0,254})$/;
const METHODS = new Set<SandboxViewMethod>([
  "plugin.operation",
  "domain_records.query",
  "domain_records.read",
  "domain_records.present_create",
  "domain_records.present_update",
  "domain_records.present_delete",
]);

type SandboxViewMethod =
  | "plugin.operation"
  | "domain_records.query"
  | "domain_records.read"
  | "domain_records.present_create"
  | "domain_records.present_update"
  | "domain_records.present_delete";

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

export interface SandboxedPluginViewOptions {
  readonly view: PluginViewTypeDescriptor;
  readonly pluginViews: PluginViewOperations;
  readonly domainRecords?: DomainRecordOperations;
  readonly operations?: {
    invoke(operationId: string, payload: Readonly<Record<string, JsonValue>>, signal: AbortSignal): Promise<PluginViewOperationResult>;
  };
  readonly presentations: SandboxedPluginPresentationGateway;
  readonly onTerminated?: (message: string) => void;
  /** Test seam retained inside the trusted host; never exposed to a plugin. */
  readonly postHostChallenge?: (
    target: Window,
    message: Readonly<Record<string, unknown>>,
    port: MessagePort,
  ) => void;
}

type ParsedRequest = RecordRequest | OperationRequest;
interface OperationRequest {
  readonly requestId: string;
  readonly method: "plugin.operation";
  readonly operationId: string;
  readonly payload: Readonly<Record<string, JsonValue>>;
}
interface RecordRequest {
  readonly requestId: string;
  readonly method: Exclude<SandboxViewMethod, "plugin.operation">;
  readonly recordTypeId: string;
  readonly limit?: number;
  readonly cursor?: string;
  readonly recordId?: string;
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
  #handshakeTimer: number | undefined;
  #mountResolve: (() => void) | undefined;
  #mountReject: ((reason?: unknown) => void) | undefined;

  constructor(readonly options: SandboxedPluginViewOptions) {}

  private get protocol(): string {
    return this.options.view.bridgeVersion === 2 ? SANDBOX_VIEW_PROTOCOL_V2 : SANDBOX_VIEW_PROTOCOL;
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
      this.options.view.assets.map(async (asset) => {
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
    iframe.src = exactPluginViewHostUrl();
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
      ...(this.options.view.bridgeVersion === 2 ? { application_protocol: this.protocol } : {}),
      ...(this.#styleBytesBase64 === undefined
        ? {}
        : { style_bytes_base64: this.#styleBytesBase64 }),
    }, [applicationChannel.port2]);
  }

  private onMessage(value: unknown): void {
    if (this.#disposed || !messageWithinBound(value)) {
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
    if (this.#seenRequestIds.has(request.requestId)) {
      this.postError(request.requestId, "invalid_request", "The request identity was already used.");
      return;
    }
    if (this.#seenRequestIds.size >= MAX_SEEN_REQUESTS) {
      this.fail("The installed plugin view exhausted its request identity budget.");
      return;
    }
    this.#seenRequestIds.add(request.requestId);
    if (!this.acceptRate() || this.#inFlight >= MAX_IN_FLIGHT) {
      this.postError(request.requestId, "rate_limited", "Too many view requests are in progress.");
      return;
    }
    this.#inFlight += 1;
    void this.executeRequest(request).finally(() => {
      this.#inFlight -= 1;
    });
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
    if (currentView.recordAccess.length === 0) return new Map();
    if (!this.options.domainRecords) throw new NotCurrentError();
    const domainCatalog = await this.options.domainRecords.listDomainRecordTypes({ signal });
    return closeRecordTypes(currentView, domainCatalog);
  }

  private postResponse(request: ParsedRequest, result: unknown): void {
    this.#port?.postMessage({
      protocol: this.protocol,
      kind: "response",
      mount_nonce: this.#mountNonce,
      request_id: request.requestId,
      method: request.method,
      outcome: "completed",
      result,
    });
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
  return method === "domain_records.query" || method === "domain_records.read"
    ? RECORD_REQUEST_DEADLINE_MS
    : PRESENTATION_REQUEST_DEADLINE_MS;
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

function parseRequest(value: unknown, mountNonce: string, protocol = SANDBOX_VIEW_PROTOCOL): ParsedRequest {
  const record = requireObject(value);
  const method = requireEnum(record.method, METHODS);
  if (method === "plugin.operation") {
    requireExactKeys(record, ["protocol", "kind", "mount_nonce", "request_id", "method", "operation_id", "payload"]);
    if (protocol !== SANDBOX_VIEW_PROTOCOL_V2 || record.protocol !== protocol || record.kind !== "request" || record.mount_nonce !== mountNonce) throw new TypeError();
    const payload = requireObject(record.payload);
    if (canonicalJsonV1Bytes(payload as CanonicalJsonValue).byteLength > 65_536) throw new TypeError();
    return { method, requestId: requireText(record.request_id, 1, MAX_REQUEST_ID_LENGTH),
      operationId: requireMatchingText(record.operation_id, ROUTE_ID), payload: payload as Record<string, JsonValue> };
  }
  const common = ["protocol", "kind", "mount_nonce", "request_id", "method", "record_type_id"];
  const optional: string[] = [];
  if (method === "domain_records.query") {
    common.push("limit");
    optional.push("cursor");
  } else if (method !== "domain_records.present_create") {
    common.push("record_id");
  }
  requireExactKeys(record, common, optional);
  if (
    record.protocol !== protocol ||
    record.kind !== "request" ||
    record.mount_nonce !== mountNonce
  ) throw new TypeError();
  const requestId = requireText(record.request_id, 1, MAX_REQUEST_ID_LENGTH);
  const recordTypeId = requireMatchingText(record.record_type_id, ROUTE_ID);
  if (method === "domain_records.query") {
    return {
      requestId,
      method,
      recordTypeId,
      limit: requireInteger(record.limit, 1, 50),
      ...(record.cursor === undefined
        ? {}
        : { cursor: requireUnpaddedText(record.cursor, 1, MAX_CURSOR_LENGTH) }),
    };
  }
  return {
    requestId,
    method,
    recordTypeId,
    ...(method === "domain_records.present_create"
      ? {}
      : { recordId: requireMatchingText(record.record_id, UUID) }),
  };
}

function safeRequestAddress(value: unknown, mountNonce: string, protocol = SANDBOX_VIEW_PROTOCOL): string | undefined {
  try {
    const record = requireObject(value);
    if (
      record.protocol !== protocol ||
      record.kind !== "request" ||
      record.mount_nonce !== mountNonce
    ) return undefined;
    return requireText(record.request_id, 1, MAX_REQUEST_ID_LENGTH);
  } catch {
    return undefined;
  }
}

function isReadyMessage(value: unknown, mountNonce: string, protocol = SANDBOX_VIEW_PROTOCOL): boolean {
  try {
    const record = requireObject(value);
    requireExactKeys(record, ["protocol", "kind", "mount_nonce"]);
    return record.protocol === protocol &&
      record.kind === "ready" &&
      record.mount_nonce === mountNonce;
  } catch {
    return false;
  }
}

function messageWithinBound(value: unknown, maximumBytes = MAX_MESSAGE_BYTES): boolean {
  try {
    requireStrictJson(value);
    return canonicalJsonV1Bytes(value as CanonicalJsonValue).byteLength <=
      maximumBytes;
  } catch {
    return false;
  }
}

export function exactPluginViewHostUrl(location: Location = window.location): string {
  const url = new URL(SANDBOX_VIEW_HOST_PATH, location.href);
  if (
    url.origin !== location.origin ||
    url.pathname !== SANDBOX_VIEW_HOST_PATH ||
    url.search !== "" ||
    url.hash !== ""
  ) {
    throw new Error("The installed plugin view host URL is invalid.");
  }
  return url.href;
}

function hostMessage(
  value: unknown,
  challenge: string,
): { readonly kind: "ready" | "installed" | "failed" } | undefined {
  try {
    const record = requireObject(value);
    const kind = requireEnum(
      record.kind,
      new Set(["ready", "installed", "failed"] as const),
    );
    requireExactKeys(
      record,
      kind === "failed"
        ? ["protocol", "kind", "challenge", "message"]
        : ["protocol", "kind", "challenge"],
    );
    if (
      record.protocol !== SANDBOX_VIEW_HOST_PROTOCOL ||
      record.challenge !== challenge
    ) return undefined;
    if (kind === "failed") requireText(record.message, 1, 256);
    return { kind };
  } catch {
    return undefined;
  }
}

async function verifyUtf8Asset(
  bytesBase64: string,
  expectedSize: number,
  expectedDigest: string,
): Promise<string> {
  const bytes = decodeBase64(bytesBase64);
  if (bytes.byteLength !== expectedSize) throw new Error("Plugin view asset size drifted.");
  const digest = await crypto.subtle.digest("SHA-256", new Uint8Array(bytes).buffer);
  const hex = [...new Uint8Array(digest)]
    .map((value) => value.toString(16).padStart(2, "0"))
    .join("");
  if (`sha256:${hex}` !== expectedDigest) {
    throw new Error("Plugin view asset digest drifted.");
  }
  return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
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
  return /^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/.test(value);
}

function randomNonce(bytes: number): string {
  const buffer = new Uint8Array(bytes);
  crypto.getRandomValues(buffer);
  let binary = "";
  for (const value of buffer) binary += String.fromCharCode(value);
  return btoa(binary).replace(/\+/gu, "-").replace(/\//gu, "_").replace(/=+$/u, "");
}

function requireObject(value: unknown): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError();
  }
  return value as Record<string, unknown>;
}

function requireExactKeys(
  record: Record<string, unknown>,
  required: readonly string[],
  optional: readonly string[] = [],
): void {
  const allowed = new Set([...required, ...optional]);
  if (
    !required.every((key) => Object.hasOwn(record, key)) ||
    Object.keys(record).some((key) => !allowed.has(key))
  ) throw new TypeError();
}

function requireEnum<T extends string>(value: unknown, allowed: ReadonlySet<T>): T {
  if (typeof value !== "string" || !allowed.has(value as T)) throw new TypeError();
  return value as T;
}

function requireMatchingText(value: unknown, pattern: RegExp): string {
  if (typeof value !== "string" || !pattern.test(value)) throw new TypeError();
  return value;
}

function requireInteger(value: unknown, minimum: number, maximum: number): number {
  if (!Number.isSafeInteger(value) || (value as number) < minimum || (value as number) > maximum) {
    throw new TypeError();
  }
  return value as number;
}

function requireText(value: unknown, minimum: number, maximum: number): string {
  if (typeof value !== "string" || [...value].length < minimum || [...value].length > maximum) {
    throw new TypeError();
  }
  return value;
}

function requireUnpaddedText(
  value: unknown,
  minimum: number,
  maximum: number,
): string {
  const text = requireText(value, minimum, maximum);
  if (text.trim() !== text) throw new TypeError();
  return text;
}

function requireStrictJson(value: unknown, depth = 0): void {
  if (depth > 32) throw new TypeError();
  if (
    value === null ||
    typeof value === "boolean" ||
    typeof value === "string"
  ) return;
  if (typeof value === "number") {
    if (!Number.isSafeInteger(value) || Object.is(value, -0)) throw new TypeError();
    return;
  }
  if (Array.isArray(value)) {
    const keys = Reflect.ownKeys(value);
    if (keys.some((key) => typeof key !== "string")) throw new TypeError();
    for (let index = 0; index < value.length; index += 1) {
      if (!Object.hasOwn(value, index)) throw new TypeError();
      requireStrictJson(value[index], depth + 1);
    }
    return;
  }
  if (typeof value !== "object" || value === null) throw new TypeError();
  const prototype = Object.getPrototypeOf(value);
  if (prototype !== Object.prototype && prototype !== null) throw new TypeError();
  for (const key of Reflect.ownKeys(value)) {
    if (typeof key !== "string") throw new TypeError();
    const descriptor = Object.getOwnPropertyDescriptor(value, key);
    if (
      descriptor === undefined ||
      !descriptor.enumerable ||
      !("value" in descriptor)
    ) throw new TypeError();
    requireStrictJson(descriptor.value, depth + 1);
  }
}
