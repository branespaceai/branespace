import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import {
  ACTIVE_GRANT_REVIEW,
  GRANT_PROFILE,
  GRANT_REVIEW,
} from "../../test-support/functionToolGrants";
import { PRESET_ID, REVISION, UUID } from "../../test-support/functionTools";
import {
  FunctionToolGrantMutationError,
  type FunctionToolGrantOperations,
  type FunctionToolGrantReview,
} from "../contracts/functionToolGrants";
import { FunctionToolGrantPanel } from "./FunctionToolGrantPanel";

const disposers: (() => void)[] = [];
afterEach(() => {
  disposers.splice(0).forEach((dispose) => dispose());
  document.body.replaceChildren();
  vi.useRealTimers();
  vi.restoreAllMocks();
});
function fixture() {
  const operations = {
    listRememberedToolConsents: vi.fn().mockResolvedValue({ approvals: [], nextCursor: null }),
    revokeRememberedToolConsent: vi.fn(),
    inspectFunctionToolGrants: vi
      .fn<FunctionToolGrantOperations["inspectFunctionToolGrants"]>()
      .mockResolvedValue(GRANT_REVIEW),
    authorizeFunctionToolGrants: vi
      .fn<FunctionToolGrantOperations["authorizeFunctionToolGrants"]>()
      .mockResolvedValue({
        presetId: PRESET_ID,
        presetRevision: REVISION,
        operation: "authorize_all",
        duplicate: false,
      }),
    revokeFunctionToolGrant: vi
      .fn<FunctionToolGrantOperations["revokeFunctionToolGrant"]>()
      .mockResolvedValue({
        presetId: PRESET_ID,
        presetRevision: REVISION,
        operation: "revoke",
        duplicate: false,
      }),
  };
  const [current, setOperations] = createSignal<
    FunctionToolGrantOperations | undefined
  >(operations);
  const [profile, setProfile] = createSignal(GRANT_PROFILE);
  const busy = vi.fn();
  const host = document.createElement("div");
  document.body.append(host);
  disposers.push(
    render(
      () => (
        <FunctionToolGrantPanel
          profile={profile()}
          operations={current()}
          onBusyChange={busy}
        />
      ),
      host,
    ),
  );
  return { host, operations, setOperations, setProfile, busy };
}
function button(host: HTMLElement, name: string) {
  const result = [...host.querySelectorAll<HTMLButtonElement>("button")].find(
    (item) =>
      (item.getAttribute("aria-label") ?? item.textContent?.trim()) === name,
  );
  if (!result) throw new Error(`Button missing: ${name}`);
  return result;
}
function setNumber(host: HTMLElement, index: number, value: string) {
  const input =
    host.querySelectorAll<HTMLInputElement>("input[type=number]")[index]!;
  input.value = value;
  input.dispatchEvent(new Event("input", { bubbles: true }));
}
const reviewButton = (host: HTMLElement) =>
  button(host, "Review current permissions");
const authorizeButton = (host: HTMLElement) =>
  button(host, "Authorize captured permission set");
const flush = async () => {
  await Promise.resolve();
  await Promise.resolve();
};

describe("Profile permission review", () => {
  test("discloses the exact authenticated destination before authorizing its permissions", async () => {
    const { host, operations } = fixture();
    operations.inspectFunctionToolGrants.mockResolvedValue({
      ...GRANT_REVIEW,
      requirements: GRANT_REVIEW.requirements.map((item) => ({
        ...item,
        authenticationClass:
          item.toolBindingId === null ? null : "static_bearer",
      })),
    });
    reviewButton(host).click();
    await flush();
    expect(host.textContent).toContain("https://mcp.example/tools");
    expect(host.textContent).toContain(
      "receives the connection's bearer credential",
    );
    expect(host.textContent).toContain(
      "do not guarantee credential confidentiality",
    );
    expect(host.textContent).toContain("may contain prompt injection");
    expect(host.textContent).toContain("this Profile's selected model");
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    authorizeButton(host).click();
    await flush();
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledTimes(1);
  });

  test("reviews explicitly, discloses shared effects, and submits only the captured set", async () => {
    const { host, operations, busy } = fixture();
    expect(operations.inspectFunctionToolGrants).not.toHaveBeenCalled();
    reviewButton(host).click();
    await flush();
    expect(operations.inspectFunctionToolGrants).toHaveBeenCalledWith(
      expect.objectContaining({
        presetId: PRESET_ID,
        expectedRevision: REVISION,
        computerAllowance: 16,
        delegationLifetimeSeconds: 1800,
      }),
    );
    expect(host.textContent).toContain("Conversation context disclosure");
    expect(host.textContent).toContain("https://mcp.example/tools");
    expect(host.textContent).toContain(
      "every Profile, running task, or direct caller",
    );
    expect(host.textContent).toContain("critical risk");
    expect(host.textContent).toContain(
      "MCP calls use your explicit operation or remembered approval choices.",
    );
    authorizeButton(host).click();
    expect(busy).toHaveBeenLastCalledWith(true);
    expect(authorizeButton(host).disabled).toBe(true);
    await flush();
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
    const sent = operations.authorizeFunctionToolGrants.mock.calls[0]![0];
    expect(Object.keys(sent).sort()).toEqual([
      "expectedPresetRevision",
      "idempotencyKey",
      "presetId",
      "signal",
      "snapshotId",
    ]);
    expect(sent).toMatchObject({
      presetId: PRESET_ID,
      expectedPresetRevision: REVISION,
      snapshotId: GRANT_REVIEW.grantRequirementsSnapshotId,
    });
    expect(host.textContent).toContain("Captured permissions authorized");
    expect(host.textContent).not.toContain("Authorize captured permission set");
    expect(busy).toHaveBeenLastCalledWith(false);
    expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
    expect(operations.revokeFunctionToolGrant).not.toHaveBeenCalled();
  });

  test("revokes the selected shared grant with its observed revision", async () => {
    const { host, operations } = fixture();
    operations.inspectFunctionToolGrants.mockResolvedValue(ACTIVE_GRANT_REVIEW);
    reviewButton(host).click();
    await flush();
    expect(authorizeButton(host).disabled).toBe(true);
    button(
      host,
      "Revoke Remote lookup · MCP invocation for all exact grant dependents",
    ).click();
    await flush();
    expect(operations.revokeFunctionToolGrant).toHaveBeenCalledWith(
      expect.objectContaining({
        presetId: PRESET_ID,
        expectedPresetRevision: REVISION,
        requirementId: UUID("4"),
        expectedGrantRevision: 3,
      }),
    );
    expect(host.textContent).toContain(
      "Permission revoked for every consumer of this exact grant",
    );
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("disables an expired review even when a suspended page has not fired its timer", async () => {
    vi.useFakeTimers();
    const { host, operations } = fixture();
    reviewButton(host).click();
    await flush();
    vi.setSystemTime(Date.now() + 61_000);
    authorizeButton(host).click();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    expect(host.textContent).toContain("This permission review expired");
    expect(authorizeButton(host).disabled).toBe(true);
  });

  test("invalidates a pending read on policy or Profile changes and ignores late completion", async () => {
    const { host, operations, setProfile } = fixture();
    let finish!: (value: FunctionToolGrantReview) => void;
    operations.inspectFunctionToolGrants.mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve;
      }),
    );
    reviewButton(host).click();
    const signal =
      operations.inspectFunctionToolGrants.mock.calls[0]![0].signal;
    setNumber(host, 0, "4");
    expect(signal?.aborted).toBe(true);
    finish(GRANT_REVIEW);
    await flush();
    expect(host.textContent).not.toContain("Authorize captured permission set");
    operations.inspectFunctionToolGrants.mockResolvedValue({
      ...GRANT_REVIEW,
      computerAllowance: 4,
    });
    reviewButton(host).click();
    await flush();
    expect(authorizeButton(host).disabled).toBe(false);
    setProfile({ ...GRANT_PROFILE, revision: `rev_${"f".repeat(32)}` });
    expect(host.textContent).not.toContain("Authorize captured permission set");
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("keeps a lost command uncertain until an explicit current read, without retrying", async () => {
    const { host, operations } = fixture();
    operations.authorizeFunctionToolGrants.mockRejectedValueOnce(
      new FunctionToolGrantMutationError("outcome_unknown"),
    );
    reviewButton(host).click();
    await flush();
    authorizeButton(host).click();
    await flush();
    expect(host.textContent).toContain(
      "The permission change could not be confirmed",
    );
    expect(host.textContent).not.toContain("Authorize captured permission set");
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
    expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
    operations.inspectFunctionToolGrants.mockResolvedValueOnce(
      ACTIVE_GRANT_REVIEW,
    );
    reviewButton(host).click();
    await flush();
    expect(host.textContent).not.toContain(
      "The permission change could not be confirmed",
    );
    expect(authorizeButton(host).disabled).toBe(true);
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
  });

  test("preserves uncertainty if authority disappears during a command", async () => {
    const { host, operations, setOperations, busy } = fixture();
    let finish!: () => void;
    operations.authorizeFunctionToolGrants.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = () =>
            resolve({
              presetId: PRESET_ID,
              presetRevision: REVISION,
              operation: "authorize_all",
              duplicate: false,
            });
        }),
    );
    reviewButton(host).click();
    await flush();
    authorizeButton(host).click();
    const signal =
      operations.authorizeFunctionToolGrants.mock.calls[0]![0].signal;
    setOperations(undefined);
    expect(signal?.aborted).toBe(true);
    expect(busy).toHaveBeenLastCalledWith(false);
    finish();
    await flush();
    expect(host.textContent).toContain(
      "The permission change could not be confirmed",
    );
    expect(host.textContent).not.toContain("Captured permissions authorized");
    expect(reviewButton(host).disabled).toBe(true);
  });

  test("refuses invalid limits and a review for different saved tool choices", async () => {
    const { host, operations } = fixture();
    setNumber(host, 0, "1.5");
    expect(reviewButton(host).disabled).toBe(true);
    setNumber(host, 0, "1");
    setNumber(host, 1, "3601");
    expect(reviewButton(host).disabled).toBe(true);
    expect(operations.inspectFunctionToolGrants).not.toHaveBeenCalled();
    setNumber(host, 0, "16");
    setNumber(host, 1, "1800");
    operations.inspectFunctionToolGrants.mockResolvedValueOnce({
      ...GRANT_REVIEW,
      requirements: GRANT_REVIEW.requirements.slice(0, 2),
    });
    reviewButton(host).click();
    await flush();
    expect(host.textContent).toContain("Permissions could not be reviewed");
    expect(host.textContent).not.toContain("Authorize captured permission set");
  });
});
