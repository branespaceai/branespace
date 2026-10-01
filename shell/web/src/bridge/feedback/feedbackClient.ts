import type { FeedbackAssessment, FeedbackOperations, FeedbackReference, FeedbackSubject } from "../../contracts/feedback/feedback";
import { requireExactRecord, requireRecord, requireString } from "../agents/agenticProjectionValidation";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

function reference(value: FeedbackReference) {
  return {
    authority_id: requireString(value.authorityId, 1, 512, "Feedback authority"),
    brane_id: requireString(value.braneId, 1, 512, "Feedback brane"),
    version_id: requireString(value.versionId, 1, 512, "Feedback version"),
  };
}

function subject(value: FeedbackSubject) {
  return { context: reference(value.context), target: reference(value.target), kind: value.kind };
}

function assessment(value: unknown, expected: FeedbackSubject): FeedbackAssessment | null {
  const response = requireExactRecord(value, ["assessment"]);
  if (response.assessment === null) return null;
  const item = requireRecord(response.assessment, "Feedback assessment");
  const command = requireRecord(item.command, "Feedback command");
  let observedTargetVersionId = "";
  for (const key of ["context", "target"] as const) {
    const actual = requireExactRecord(command[key], ["authority_id", "brane_id", "version_id"]);
    const wanted = reference(expected[key]);
    const observedVersionId = requireString(actual.version_id, 1, 512, "Feedback observed version");
    if (key === "target") observedTargetVersionId = observedVersionId;
    // Previous observations may have a different version; the voting identity
    // belongs to the same actor, context, target, and assessment kind.
    if (actual.authority_id !== wanted.authority_id || actual.brane_id !== wanted.brane_id) {
      throw new TypeError("Feedback identity changed.");
    }
  }
  if (command.actor_id !== "local.node.operator" || command.kind !== expected.kind ||
    !Number.isSafeInteger(item.revision) || (item.revision as number) < 1 ||
    ![-1, 0, 1].includes(command.direction as number) ||
    !(command.direction === 0 ? [0] : [1, 2, 3]).includes(command.strength as number)) {
    throw new TypeError("Feedback assessment is invalid.");
  }
  return { revision: item.revision as number, direction: command.direction as -1 | 0 | 1,
    strength: command.strength as 0 | 1 | 2 | 3, observedTargetVersionId };
}

export function createFeedbackOperations(client: TrustedRouteClient): FeedbackOperations {
  return Object.freeze({
    async inspectFeedback(value: FeedbackSubject, signal?: AbortSignal) {
      return assessment(await client.post("/api/v1/feedback/inspect", {
        body: { ...subject(value), command_id: crypto.randomUUID(), direction: 0, strength: 0, expected_revision: 0 },
        signal, maxResponseBytes: 8192,
      }), value);
    },
    async setFeedback(value: FeedbackSubject & FeedbackAssessment & { readonly commandId: string }, signal?: AbortSignal) {
      const result = assessment(await client.post("/api/v1/feedback/assessments", {
        body: { ...subject(value), command_id: value.commandId, direction: value.direction,
          strength: value.strength, expected_revision: value.revision },
        signal, maxResponseBytes: 8192,
      }), value);
      if (result === null || result.revision !== value.revision + 1 ||
        result.observedTargetVersionId !== value.target.versionId ||
        result.direction !== value.direction || result.strength !== value.strength) {
        throw new TypeError("Feedback result could not be confirmed.");
      }
      return result;
    },
  });
}
