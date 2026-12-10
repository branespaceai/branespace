// @vitest-environment node
import { afterEach, expect, test, vi } from "vitest";
import { functionToolOperations } from "../../../../test-support/functionToolConversation";
import { createAgenticHostOperations } from "../../agents/agenticClient";
import {
  AGENT_PROVIDER, CURRENT_PRESENTER_ID, MODEL_ID, PRESET_ID, PRESET_REVISION, SESSION_ID, TURN_ID,
  currentPresenterAuthority, routeClient, sessionTurnResponse,
} from "../../agents/agenticClient.test.fixture";
import { ApiClientError } from "../../transport/apiClient";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";
import { createStableShellAuthorityController, ShellAuthorityUnavailableError } from "./stableShellAuthority";
import { deferred, fakeSession } from "./stableShellAuthority.test.fixture";

const cleanups: (() => void)[] = [];
afterEach(() => { for (const cleanup of cleanups.splice(0)) cleanup(); });

const submission = { sessionId: SESSION_ID, presetId: PRESET_ID, presetRevision: PRESET_REVISION,
  modelId: MODEL_ID, goalTextBlocks: ["Recover this exact message."] };
const query = { sessionId: SESSION_ID, agentProviderId: AGENT_PROVIDER };
const attribution = { moduleId: "ai.branespace.shell.agentic", viewId: "survives-renewal" };

function generation(label: string, authorityScope?: string) {
  let available = false;
  const get = vi.fn<TrustedRouteClient["get"]>(async (path) => {
    if (path.includes("/turn-submission?")) return { turn_id: available ? TURN_ID : null };
    if (path.endsWith(`/turns/${TURN_ID}`)) return sessionTurnResponse();
    throw new Error("Unexpected receipt read");
  });
  const post = vi.fn<TrustedRouteClient["post"]>().mockRejectedValue(new ApiClientError("Lost acknowledgement", "network"));
  const parent = currentPresenterAuthority();
  const metadata = parent.currentMetadata();
  const host = createAgenticHostOperations(routeClient(get, post), {
    ...parent,
    currentMetadata: () => ({ ...metadata, presenterSessionId: label === "first-presenter" ? CURRENT_PRESENTER_ID : TURN_ID,
      authorityScope: authorityScope ?? metadata.authorityScope }),
  }, { bindView: () => functionToolOperations(), clear() {} });
  const base = fakeSession(label);
  const session = { ...base.session, commands: { ...base.session.commands, ...host.operations },
    invalidate() { base.session.invalidate(); host.clear(); } };
  cleanups.push(() => session.invalidate());
  return { session, host, get, post, makeReceiptAvailable() { available = true; } };
}

test.each(["before", "after"] as const)("recovers an exact ordinary receipt when acknowledgement fails %s renewal", async (failureTiming) => {
  const first = generation("first-presenter"), second = generation("second-presenter");
  const controller = createStableShellAuthorityController(first.session);
  cleanups.push(() => controller.dispose());
  const view = controller.commands.bindAgenticView(attribution);
  const otherView = controller.commands.bindAgenticView(attribution);
  const accepted = deferred<unknown>();
  first.post.mockImplementationOnce(() => accepted.promise);
  const failed = expect(view.submitAgentSessionTurn!(submission)).rejects.toBeInstanceOf(ApiClientError);
  if (failureTiming === "before") {
    accepted.reject(new ApiClientError("Lost acknowledgement", "network"));
    await failed;
  }
  first.session.invalidate();
  await expect(view.recoverAgentSessionTurnSubmission!(query)).rejects.toBeInstanceOf(ShellAuthorityUnavailableError);
  controller.installSession(second.session);
  if (failureTiming === "after") {
    accepted.reject(new ApiClientError("Lost acknowledgement", "network"));
    await failed;
  }
  expect(await otherView.recoverAgentSessionTurnSubmission!(query)).toBeNull();
  const freshView = controller.commands.bindAgenticView(attribution);
  expect(await freshView.recoverAgentSessionTurnSubmission!(query)).toBeNull();
  expect(second.get).not.toHaveBeenCalled();
  expect(await view.recoverAgentSessionTurnSubmission!({ ...query, sessionId: TURN_ID })).toBeNull();
  expect(await view.recoverAgentSessionTurnSubmission!(query)).toBeNull();
  const key = first.post.mock.calls[0]![1].headers!["Idempotency-Key"];
  expect(second.get.mock.calls[0]![1]?.headers?.["Idempotency-Key"]).toBe(key);
  second.makeReceiptAvailable();
  const abort = new AbortController();
  const recovered = await view.recoverAgentSessionTurnSubmission!({ ...query, signal: abort.signal });
  expect(recovered?.turn.turnId).toBe(TURN_ID);
  expect(second.get.mock.calls[1]![1]?.signal).toBe(abort.signal);
  expect(second.get.mock.calls[1]![0]).not.toContain(key);
  expect(first.get).not.toHaveBeenCalled();
  expect(first.post).toHaveBeenCalledOnce();
  expect(second.post).not.toHaveBeenCalled();
  await expect(freshView.submitAgentSessionTurn!(submission)).rejects.toBeInstanceOf(ApiClientError);
  expect(second.post.mock.calls[0]![1].headers!["Idempotency-Key"]).not.toBe(key);
  expect((await view.recoverAgentSessionTurnSubmission!(query))?.turn.turnId).toBe(TURN_ID);
  expect(second.get.mock.calls.at(-2)![1]?.headers?.["Idempotency-Key"]).toBe(key);
});

test("does not transfer an ordinary receipt into a different authority scope", async () => {
  const first = generation("first-presenter"), second = generation("second-presenter", "app_home:/different-node");
  const controller = createStableShellAuthorityController(first.session);
  cleanups.push(() => controller.dispose());
  const view = controller.commands.bindAgenticView(attribution);
  await expect(view.submitAgentSessionTurn!(submission)).rejects.toBeInstanceOf(ApiClientError);
  controller.installSession(second.session);
  expect(await view.recoverAgentSessionTurnSubmission!(query)).toBeNull();
  expect(second.get).not.toHaveBeenCalled();
  expect(second.post).not.toHaveBeenCalled();
});
