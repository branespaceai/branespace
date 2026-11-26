import type { PluginViewTypeDescriptor } from "../../../contracts/plugins/pluginViews";

const MAX_BYTES = 65_536;
const DEADLINE_MS = 10_000;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const encoder = new TextEncoder();

export type AppOperation = "describe" | "propose";
export interface AppToolCall {
  readonly id: string;
  readonly operation: AppOperation;
  readonly payload: string;
  readonly revision: string | null;
  readonly replaces: string | null;
}
export type AppToolReply =
  | { status: "described"; payload: string; revision: string; preview_id: string | null }
  | { status: "previewed"; revision: string; preview_id: string }
  | { status: "invalid"; reason: string }
  | { status: "unavailable" | "stale" | "outcome_unknown" };

function boundedText(value: unknown, limit: number): value is string {
  return typeof value === "string" && value.length > 0 && value.length <= limit &&
    encoder.encode(value).byteLength <= limit;
}

function jsonObject(text: unknown): text is string {
  if (!boundedText(text, MAX_BYTES)) return false;
  try {
    const value: unknown = JSON.parse(text);
    return typeof value === "object" && value !== null && !Array.isArray(value);
  } catch { return false; }
}

function parseReply(value: unknown, call: AppToolCall): AppToolReply {
  const lost = { status: call.operation === "propose" ? "outcome_unknown" : "unavailable" } as const;
  if (!value || typeof value !== "object" || Array.isArray(value)) return lost;
  const v = value as Record<string, unknown>;
  const keys = Object.keys(v).length;
  switch (v.status) {
    case "described":
      if (call.operation === "describe" && keys === 4 && jsonObject(v.payload) &&
          boundedText(v.revision, 128) && (!call.revision || call.revision === v.revision) &&
          (v.preview_id === null || typeof v.preview_id === "string" && UUID.test(v.preview_id))) {
        return { status: v.status, revision: v.revision, payload: v.payload, preview_id: v.preview_id };
      }
      break;
    case "previewed":
      if (call.operation === "propose" && keys === 3 && v.revision === call.revision &&
          call.revision && v.preview_id === call.id) {
        return { status: v.status, revision: call.revision, preview_id: call.id };
      }
      break;
    case "invalid":
      if (call.operation === "propose" && keys === 2 && boundedText(v.reason, 512)) {
        return { status: v.status, reason: v.reason };
      }
      break;
    case "stale":
    case "unavailable":
    case "outcome_unknown":
      if (keys === 1) return { status: v.status };
  }
  return lost;
}

/** One document in one verified mount. Only the trusted Shell receives this transport. */
export class LiveAppDocument {
  readonly #closed = new AbortController();
  readonly signal = this.#closed.signal;
  #busy = false;

  constructor(
    readonly view: PluginViewTypeDescriptor,
    readonly label: string,
    readonly epoch: number,
    readonly mountId: string,
    private readonly nonce: string,
    private readonly port: MessagePort,
    private readonly revalidate: (signal: AbortSignal) => Promise<unknown>,
  ) {}

  /** A caller must already hold the matching Core-reviewed Run and recipient scope. */
  async deliver(call: AppToolCall, authority: AbortSignal): Promise<AppToolReply> {
    if (this.#busy || this.signal.aborted || authority.aborted || !UUID.test(call.id) ||
        (call.operation !== "describe" && call.operation !== "propose") || !jsonObject(call.payload) ||
        (call.revision !== null && !boundedText(call.revision, 128)) ||
        (call.replaces !== null && !UUID.test(call.replaces)) ||
        (call.operation === "describe" ? call.replaces !== null : call.revision === null)) {
      return { status: "unavailable" };
    }
    this.#busy = true;
    const timeout = new AbortController();
    const timer = setTimeout(() => timeout.abort(), DEADLINE_MS);
    const signal = AbortSignal.any([this.signal, authority, timeout.signal]);
    let dispatched = false;
    try {
      await this.revalidate(signal);
      if (signal.aborted) return { status: "unavailable" };
      const response = await new Promise<AppToolReply>((resolve) => {
        const { port1, port2 } = new MessageChannel();
        const finish = (result: AppToolReply) => {
          signal.removeEventListener("abort", abort);
          port1.close();
          resolve(result);
        };
        const abort = () => {
          try { port1.postMessage("cancel"); } catch { /* The document may have closed. */ }
          finish({ status: dispatched && call.operation === "propose" ? "outcome_unknown" : "unavailable" });
        };
        signal.addEventListener("abort", abort, { once: true });
        port1.onmessage = (event) => finish(parseReply(event.data, call));
        port1.onmessageerror = abort;
        try {
          this.port.postMessage({
            protocol: "branespace.sandbox_view.bridge.v6", kind: "agent_call", mount_nonce: this.nonce,
            epoch: this.epoch, operation: call.operation, call_id: call.id, payload: call.payload,
            revision: call.revision, replaces: call.replaces,
          }, [port2]);
          dispatched = true;
        } catch { port2.close(); abort(); }
      });
      if (response.status === "outcome_unknown" && call.operation === "propose") this.detach();
      if (response.status === "unavailable" || response.status === "outcome_unknown") return response;
      await this.revalidate(signal);
      if (signal.aborted) throw new Error();
      return response;
    } catch {
      if (dispatched && call.operation === "propose") this.detach();
      return { status: dispatched && call.operation === "propose" ? "outcome_unknown" : "unavailable" };
    } finally {
      clearTimeout(timer);
      this.#busy = false;
    }
  }

  detach(): void {
    if (this.signal.aborted) return;
    try {
      this.port.postMessage({
        kind: "agent_detach", protocol: "branespace.sandbox_view.bridge.v6",
        mount_nonce: this.nonce, epoch: this.epoch,
      });
    } catch { /* A closed mount has already retired its document. */ }
  }

  close(): void {
    this.detach();
    this.#closed.abort();
  }
}
