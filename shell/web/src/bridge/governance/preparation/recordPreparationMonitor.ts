import { preparationReceipt, type RecordPreparationFailure, type RecordPreparationMonitor, type RecordPreparationPhase, type RecordPreparationStatus } from "../../../contracts/plugins/recordPreparation";
import { postJsonWithoutBody, startRequestDeadline } from "../../transport/apiClient";
import type { ManagedRuntimeHoldRecord } from "../../../browserBindings/browserBindingRecords";

const phases: ReadonlySet<string> = new Set<RecordPreparationPhase>(["checking", "preparing", "activating", "stopped", "failed", "reconnecting", "completed"]);

function failureReason(value: Record<string, unknown>): RecordPreparationFailure | undefined {
  if (!Object.hasOwn(value, "reason")) return;
  if (value.phase === "failed" && (value.reason === "storage_unavailable" || value.reason === "approval_changed" || value.reason === "schema_unverified")) {
    return value.reason;
  }
  throw new TypeError("The database preparation failure reason is invalid.");
}

type PreparationAction = "claim" | "status" | "stop" | "resume";

function postPreparation(action: PreparationAction, token: string, signal: AbortSignal, fetchImpl: typeof fetch, fence?: string) {
  return postJsonWithoutBody<Record<string, unknown>>(`/api/v1/plugins/record-preparation/${action}`, {
    headers: { Authorization: `Bearer ${token}`, ...(fence ? { "Idempotency-Key": fence } : {}) },
    acceptedStatuses: [200], maxResponseBytes: 1_024, signal,
    fetchImpl: async (input, init) => {
      const response = await fetchImpl(input, { ...init, mode: "same-origin", redirect: "error", referrerPolicy: "no-referrer" });
      if (response.ok && (response.status !== 200 || response.redirected
        || !/^application\/json(?:\s*;|$)/i.test(response.headers.get("Content-Type") ?? "")
        || !response.headers.get("Cache-Control")?.split(",").some(directive => directive.trim().toLowerCase() === "no-store"))) {
        throw new TypeError("The database preparation response is invalid.");
      }
      return response;
    },
  });
}

export interface PreparationRecoverySession {
  readonly pluginId: string;
  readonly version: string;
  readonly monitor: RecordPreparationMonitor;
}

export async function claimPreparationRecovery(claim: string, signal: AbortSignal, fetchImpl: typeof fetch = fetch): Promise<PreparationRecoverySession> {
  const result = await postPreparation("claim", claim, AbortSignal.any([signal, AbortSignal.timeout(8_000)]), fetchImpl);
  if (!result || Object.keys(result).length !== 4 || typeof result.plugin_id !== "string"
    || result.plugin_id.length > 128 || !/^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/.test(result.plugin_id)
    || typeof result.version !== "string" || result.version.length > 128 || !/^\d+\.\d+\.\d+$/.test(result.version)) {
    throw new TypeError("The plugin update could not be identified.");
  }
  return {
    pluginId: result.plugin_id, version: result.version,
    monitor: createRecordPreparationMonitor(preparationReceipt(result.request_id, result.monitor_token), fetchImpl),
  };
}

export async function restorePreparationMonitor(hold: ManagedRuntimeHoldRecord | undefined, fetchImpl?: typeof fetch) {
  if (!hold?.preparation) return;
  const monitor = createRecordPreparationMonitor(hold.preparation, fetchImpl);
  if (hold.preparation.requestId || await monitor.read().catch(() => undefined)) {
    return { pluginId: hold.subject.pluginId, holdId: hold.holdId, monitor };
  }
}

export function createRecordPreparationMonitor(
  receipt: { readonly monitorToken: string; readonly requestId?: string },
  fetchImpl: typeof fetch = fetch,
): RecordPreparationMonitor {
  let reading: Promise<RecordPreparationStatus> | undefined;
  let completedStatus: RecordPreparationStatus | undefined;
  let requestId = receipt.requestId;
  async function request(action: "status" | "stop" | "resume", fence?: string): Promise<RecordPreparationStatus> {
    if (fence !== undefined) preparationReceipt(fence, receipt.monitorToken);
    const controller = new AbortController();
    const clear = startRequestDeadline(controller, 8_000);
    try {
      const value = await postPreparation(action, receipt.monitorToken, controller.signal, fetchImpl, fence);
      if (!value || typeof value !== "object" || Object.keys(value).length !== (Object.hasOwn(value, "reason") ? 8 : 7)
        || (requestId !== undefined && value.request_id !== requestId)
        || typeof value.phase !== "string" || !phases.has(value.phase) || typeof value.stop_requested !== "boolean"
        || !(value.completed === null && value.total === null || typeof value.completed === "number" && typeof value.total === "number"
          && Number.isSafeInteger(value.completed) && Number.isSafeInteger(value.total) && value.completed >= 0 && value.total >= value.completed)) {
        throw new TypeError("The database preparation status could not be verified.");
      }
      const reason = failureReason(value);
      requestId = preparationReceipt(value.request_id, receipt.monitorToken).requestId;
      const attemptId = value.attempt_id === null ? null : preparationReceipt(value.attempt_id, receipt.monitorToken).requestId;
      const resumeId = value.resume_id === null ? null : preparationReceipt(value.resume_id, receipt.monitorToken).requestId;
      if (attemptId !== null && value.phase !== "checking" && value.phase !== "preparing"
        || resumeId !== null && value.phase !== "stopped" && value.phase !== "failed") throw new TypeError("Invalid update controls.");
      const status = { requestId, phase: value.phase as RecordPreparationPhase, completed: value.completed, total: value.total,
        stopRequested: value.stop_requested, attemptId, resumeId, ...(reason ? { reason } : {}) };
      if (status.phase === "completed") completedStatus = Object.freeze(status);
      return status;
    } finally {
      clear();
    }
  }
  function read(): Promise<RecordPreparationStatus> {
    if (completedStatus) return Promise.resolve(completedStatus);
    if (reading) return reading;
    const current = request("status").finally(() => {
      if (reading === current) reading = undefined;
    });
    reading = current;
    return current;
  }
  async function control(action: "stop" | "resume", fence: string): Promise<RecordPreparationStatus> {
    try {
      return await request(action, fence);
    } finally {
      // A poll started before the command settled can describe the previous attempt.
      reading = undefined;
    }
  }
  return { read, stop: (attemptId) => control("stop", attemptId), resume: (resumeId) => control("resume", resumeId) };
}
