import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import type { OperationalFailureOperations } from "./types";
import { parseOperationalActionResult, parseOperationalHistory, parseOperationalStatus } from "./validation";

function pageQuery(after?: string): string {
  const query = new URLSearchParams({ limit: "50" });
  if (after !== undefined) query.set("after", after);
  return query.toString();
}

export function createOperationalFailureOperations(client: TrustedRouteClient): OperationalFailureOperations {
  return Object.freeze({
    async readOperationalStatus(after?: string, signal?: AbortSignal) {
      return parseOperationalStatus(await client.get(`/api/v1/operational-status?${pageQuery(after)}`, {
        signal, maxResponseBytes: 262144,
        errorDetails: { 503: ["operational_reporting_incomplete", "operational_startup_check_failed",
          "operational_reporting_pending", "operational_status_unavailable"] },
      }));
    },
    async acknowledgeReportingGap(gapId: string, historyDigest: string) {
      return parseOperationalStatus(await client.post("/api/v1/operational-status/reporting-gap/acknowledge", {
        body: { gap_id: gapId, history_digest: historyDigest }, maxResponseBytes: 262144,
      }));
    },
    async readOperationalFailureHistory(id: string, after?: string, signal?: AbortSignal) {
      return parseOperationalHistory(await client.get(`/api/v1/operational-failures/${encodeURIComponent(id)}/history?${pageQuery(after)}`, {
        signal, maxResponseBytes: 131072,
      }));
    },
    async requestOperationalRecovery(command) {
      // A lost response is never replayed by this client. Core owns the claim.
      return parseOperationalActionResult(await client.post(`/api/v1/operational-failures/${encodeURIComponent(command.failureId)}/actions`, {
        body: { action_id: command.actionId, expected_revision: command.expectedRevision, request_id: command.requestId },
        maxResponseBytes: 32768,
      }), command.failureId);
    },
  } satisfies OperationalFailureOperations);
}
