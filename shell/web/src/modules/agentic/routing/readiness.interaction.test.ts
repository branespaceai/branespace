import { describe, expect, test, vi } from "vitest";
import type { RoutingProfileReadiness } from "../../../contracts/routing/routingProfiles";
import { deferred, queryButton, selectComposerProfile, waitFor } from "../interactionFixtures/browser.test.fixture";
import { profile, routing } from "../interactionFixtures/routing.test.fixture";
import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { routingSelectionValue } from "./profiles";

describe("checking the selected routing profile", () => {
  const { renderAgentic } = createWorkspaceFixture();

  test("an interrupted check can be retried without opening permissions or resending the draft", async () => {
    const operations = routing();
    const pending = deferred<RoutingProfileReadiness>();
    const retry = deferred<RoutingProfileReadiness>();
    const read = operations.profiles.inspectReadiness.mockReturnValueOnce(pending.promise).mockReturnValueOnce(retry.promise);
    const open = vi.fn();
    const { host } = await renderAgentic({ routing: operations, onOpenRoutingProfileDetails: open });
    const draft = host.querySelector("textarea")!;
    draft.value = "List our domains.";
    draft.dispatchEvent(new Event("input", { bubbles: true }));
    selectComposerProfile(host, routingSelectionValue(profile.profileId));
    await waitFor(() => read.mock.calls.length === 1);
    expect(draft.disabled).toBe(false);
    expect(queryButton(host, "Review routing Profile")).toBeUndefined();
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    pending.reject(new Error("The status request timed out"));
    await waitFor(() => !!queryButton(host, "Check again"));
    expect(host.textContent).toContain("Couldn’t check this routing profile");
    const updated = { ...profile, revision: "updated-router-revision" };
    operations.profiles.listProfiles.mockResolvedValue({ profiles: [updated], limit: 100, returnedCount: 1, nextAfterProfileId: null });
    queryButton(host, "Check again")!.click();
    await waitFor(() => read.mock.calls.length === 2);
    expect(queryButton(host, "Check again")).toBeUndefined();
    expect(queryButton(host, "Review routing Profile")).toBeUndefined();
    retry.resolve({ state: "available", affectedDestinations: [] });
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    expect(read.mock.calls[0]).toMatchObject([{ profileId: profile.profileId, expectedRevision: profile.revision }]);
    expect(read.mock.calls[1]).toMatchObject([{ profileId: profile.profileId, expectedRevision: updated.revision }]);
    expect(draft.value).toBe("List our domains.");
    expect(open).not.toHaveBeenCalled();
    expect(operations.profiles.authorize).not.toHaveBeenCalled();
    expect(operations.submit).not.toHaveBeenCalled();
  });

  test("a delayed response from a previous selection cannot clear the current router's permission requirement", async () => {
    const operations = routing();
    const other = { ...profile, profileId: "other-router", revision: "other-revision", displayName: "Other router" };
    operations.profiles.listProfiles.mockResolvedValue({ profiles: [profile, other], limit: 100, returnedCount: 2, nextAfterProfileId: null });
    const pending = deferred<RoutingProfileReadiness>();
    const read = operations.profiles.inspectReadiness.mockReturnValueOnce(pending.promise)
      .mockResolvedValueOnce({ state: "needs_permission", affectedDestinations: [] });
    const { host } = await renderAgentic({ routing: operations, onOpenRoutingProfileDetails: vi.fn() });
    selectComposerProfile(host, routingSelectionValue(profile.profileId));
    await waitFor(() => read.mock.calls.length === 1);
    selectComposerProfile(host, routingSelectionValue(other.profileId));
    await waitFor(() => !!queryButton(host, "Review routing Profile"));
    pending.resolve({ state: "available", affectedDestinations: [] });
    await pending.promise;
    expect(host.querySelector(".agentic-profile-trigger")?.textContent).toContain(other.displayName);
    expect(queryButton(host, "Review routing Profile")).toBeDefined();
    expect(queryButton(host, "Check again")).toBeUndefined();
    expect(read).toHaveBeenCalledTimes(2);
    expect(operations.submit).not.toHaveBeenCalled();
  });
});
