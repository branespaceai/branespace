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
      const value = await postJsonWithoutBody<Record<string, unknown>>(`/api/v1/plugins/record-preparation/${action}`, {
        headers: { Authorization: `Bearer ${receipt.monitorToken}`, ...(fence ? { "Idempotency-Key": fence } : {}) },
        fetchImpl: async (input, init) => {
          const response = await fetchImpl(input, { ...init, mode: "same-origin", redirect: "error", referrerPolicy: "no-referrer" });
          if (response.ok && (response.status !== 200 || response.redirected
            || !/^application\/json(?:\s*;|$)/i.test(response.headers.get("Content-Type") ?? "")
            || !response.headers.get("Cache-Control")?.split(",").some((directive) => directive.trim().toLowerCase() === "no-store"))) {
            throw new TypeError("The database preparation response is invalid.");
          }
          return response;
        },
        acceptedStatuses: [200], maxResponseBytes: 1_024, signal: controller.signal,
      });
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
