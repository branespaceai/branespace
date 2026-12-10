// @vitest-environment node
import { describe, expect, test, vi } from "vitest";
import type { FeedbackSubject } from "../../contracts/feedback/feedback";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createFeedbackOperations } from "./feedbackClient";

const subject: FeedbackSubject = {
  context: { authorityId: "conversations/local", braneId: "conversation", versionId: "context-v2" },
  target: { authorityId: "records/local", braneId: "record", versionId: "record-v2" },
  kind: "context_usefulness",
};
const command = {
  ...subject, commandId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
  revision: 1, direction: -1 as const, strength: 3 as const,
};

function response(targetVersion: unknown, contextVersion = "context-v2") {
  return { assessment: {
    revision: 2,
    command: {
      actor_id: "local.node.operator", kind: subject.kind, direction: -1, strength: 3,
      context: { authority_id: subject.context.authorityId, brane_id: subject.context.braneId,
        version_id: contextVersion },
      target: { authority_id: subject.target.authorityId, brane_id: subject.target.braneId,
        version_id: targetVersion },
    },
  } };
}

function clientReturning(value: unknown) {
  const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(value);
  return { post, operations: createFeedbackOperations({ post } as unknown as TrustedRouteClient) };
}

describe("trusted contextual feedback bridge", () => {
  test("preserves the observed target version when inspecting a historical assessment", async () => {
    const { operations } = clientReturning(response("record-v1", "context-v1"));
    await expect(operations.inspectFeedback(subject)).resolves.toEqual({
      revision: 2, direction: -1, strength: 3, observedTargetVersionId: "record-v1",
    });
  });

  test("confirms the exact written target version without changing the command wire", async () => {
    const { post, operations } = clientReturning(response("record-v2"));
    await expect(operations.setFeedback({ ...command, observedTargetVersionId: "record-v1" }))
      .resolves.toEqual({
        revision: 2, direction: -1, strength: 3, observedTargetVersionId: "record-v2",
      });
    expect(post).toHaveBeenCalledExactlyOnceWith("/api/v1/feedback/assessments", {
      body: {
        context: { authority_id: subject.context.authorityId, brane_id: subject.context.braneId,
          version_id: "context-v2" },
        target: { authority_id: subject.target.authorityId, brane_id: subject.target.braneId,
          version_id: "record-v2" },
        kind: subject.kind, command_id: command.commandId, direction: -1, strength: 3,
        expected_revision: 1,
      },
      signal: undefined, maxResponseBytes: 8192,
    });
  });

  test("refuses to confirm a response for another observed target version", async () => {
    const { post, operations } = clientReturning(response("record-v1"));
    await expect(operations.setFeedback(command)).rejects.toThrow("Feedback result could not be confirmed.");
    expect(post).toHaveBeenCalledTimes(1);
  });

  test.each([undefined, null, "", 17])("rejects an invalid observed target version: %s", async version => {
    const { operations } = clientReturning(response(version));
    await expect(operations.inspectFeedback(subject)).rejects.toBeInstanceOf(TypeError);
  });
});
