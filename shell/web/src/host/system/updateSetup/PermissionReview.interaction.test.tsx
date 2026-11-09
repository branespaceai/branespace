import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import { UpdatePermissionAuthorizationError, type UpdatePermissionEntry, type UpdatePermissionOperations,
  type UpdatePermissionReview, type UpdateSetupItem } from "../../../contracts/plugins/updateSetup";
import { createUpdateSetupController, type UpdateSetupController } from "./controller";
import { FinishUpdateSetup } from "./FinishUpdateSetup";

const disposers: (() => void)[] = [];
const tick = () => new Promise(resolve => setTimeout(resolve, 0));
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); localStorage.clear(); vi.useRealTimers(); });
function entry(id: string, state: UpdatePermissionEntry["state"] = "eligible", revoked = false): UpdatePermissionEntry {
  return { ownerKey: `basic_profile:${id}`, ownerKind: "basic_profile", displayName: id, state, reasonCode: null,
    target: { kind: "basic_profile", pluginId: null, profileId: id, profileRevision: "r1", family: "agent.run.composition_preset.model_only.v1",
      connectionId: null, connectionTypeId: null, sourcePluginId: null, focusSessionId: null, focusTurnId: null },
    requirements: [{ key: `model:${id}`, label: "Model and conversation access", capabilityName: "model.inference", callerPluginId: "caller",
      recipient: "Example provider · exact-model", dataEgressClass: "external", authorityScopeDigest: "digest", riskClass: "critical", effectClass: "unclassified_external",
      disclosures: ["Keep private summaries in the conversation database. Separate model calls may incur usage charges."],
      grantStatus: state === "ready" ? "active" : revoked ? "revoked" : "missing" }] };
}
function mount(entries: readonly UpdatePermissionEntry[], authorize = vi.fn<UpdatePermissionOperations["authorize"]>(async options => ({ ownerKey: options.ownerKey, state: "authorized" }))) {
  const review = vi.fn<UpdatePermissionOperations["review"]>(async () => ({ reviewId: "review", expiresInSeconds: 300, entries }));
  const items: UpdateSetupItem[] = entries.map(row => ({ ownerKind: row.ownerKind, ownerId: row.target.profileId ?? row.target.connectionId ?? row.target.sourcePluginId!,
    displayName: row.displayName, state: row.state === "ready" ? "ready" : row.state === "needs_attention" ? "connection_review" : "permissions",
    dependencyPluginIds: ["updated"], reasonCodes: [], target: row.target }));
  const inspectUpdateSetup = vi.fn(async () => ({ complete: false, checkedOwnerCount: items.length, items }));
  const operations = { inspectUpdateSetup, permissions: { review, authorize } };
  const [enabled, setEnabled] = createSignal(true), onOpen = vi.fn(async () => undefined);
  let controller!: UpdateSetupController;
  const host = document.createElement("div"); document.body.append(host);
  disposers.push(render(() => {
    controller = createUpdateSetupController({ operations: () => operations, controls: () => undefined,
      enabled, focus: () => undefined, onOpen });
    return <FinishUpdateSetup controller={controller} />;
  }, host));
  controller.open(["updated"]);
  return { controller, inspectUpdateSetup, review, authorize, setEnabled, onOpen };
}
function button(label: string) {
  const result = [...document.querySelectorAll<HTMLButtonElement>("button")].find(node => node.textContent?.trim() === label);
  expect(result, label).toBeTruthy(); return result!;
}
function deferred<T>() { let resolve!: (value: T) => void; const promise = new Promise<T>(done => { resolve = done; }); return { promise, resolve }; }
async function openReview() { await tick(); button("Review permissions together").click(); await tick(); }

describe("combined update permission consent", () => {
  test("shows exact access and separate repairs; skips current and previously revoked access until explicitly selected", async () => {
    const account = { ...entry("Repair sign-in", "needs_attention"), ownerKind: "connection" as const,
      target: { ...entry("x").target, kind: "connection" as const, connectionId: "account", connectionTypeId: "mcp", profileId: null, profileRevision: null, family: null } };
    const state = mount([entry("Basic"), entry("Current", "ready"), entry("Revoked", "eligible", true), account]);
    await tick(); expect(state.review).not.toHaveBeenCalled(); expect(state.authorize).not.toHaveBeenCalled();
    await openReview();
    expect(document.body.textContent).toContain("Example provider · exact-model");
    expect(document.body.textContent).toContain("Model and conversation access");
    expect(document.body.textContent).toContain("File access not listed here requires a separate review");
    expect(document.body.textContent).toContain("Review window: up to 5 minutes");
    expect(document.body.textContent).toContain("1 already current");
    expect(document.body.textContent).toContain("Previously revoked");
    expect(document.body.textContent).toContain("critical risk");
    expect(document.body.textContent).toContain("Separate model calls may incur usage charges");
    expect(document.body.textContent).toContain("Setup needs attention");
    expect(state.controller.permissions.selected()).toEqual(["basic_profile:Basic"]);
    expect(state.authorize).not.toHaveBeenCalled();
    button("Allow reviewed permissions").click(); await tick();
    expect(state.authorize).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ ownerKey: "basic_profile:Basic", reviewId: "review" }));
    expect(document.body.textContent).toContain("Allowed");
  });
  test("groups owners in one labelled table without hiding consent or revoked access", async () => {
    const profile = entry("Profile");
    const existing = { ...profile.requirements[0]!, key: "existing", label: "Existing model access", grantStatus: "active" as const };
    const service = (kind: "conversation_relevance" | "semantic_indexing", revoked = false): UpdatePermissionEntry => ({
      ...entry(kind, "eligible", revoked), displayName: "Simple ERP", ownerKey: `${kind}:erp`, ownerKind: kind,
      target: { ...entry(kind).target, kind, sourcePluginId: "erp", profileId: null, profileRevision: null, family: null },
    });
    const related = service("conversation_relevance", true), indexing = service("semantic_indexing");
    const state = mount([{ ...profile, requirements: [...profile.requirements, existing] }, related, indexing]);
    await openReview();
    const table = document.querySelector<HTMLTableElement>('table[aria-label="Reviewed permissions"]')!;
    expect(table).toBeTruthy();
    expect(document.querySelectorAll("table")).toHaveLength(1);
    expect(table.querySelectorAll("thead")).toHaveLength(1);
    expect([...table.tBodies].map(body => body.getAttribute("aria-label"))).toEqual([
      "Profile · Basic profile", "Simple ERP · Related items", "Simple ERP · Semantic indexing",
    ]);
    expect(table.textContent).toContain("Needs approval");
    expect(table.textContent).toContain("Already allowed");
    expect(table.textContent).toContain("Previously revoked");
    expect(table.textContent).toContain("Includes access you previously revoked");
    expect(table.querySelectorAll(".update-setup__permission-disclosure")).toHaveLength(4);
    expect(table.querySelector(".br-accordion, [hidden]")).toBeNull();
    expect(state.controller.permissions.selected()).toEqual(["basic_profile:Profile", "semantic_indexing:erp"]);
    expect(state.authorize).not.toHaveBeenCalled();
  });
  test("keyboard focus reveals exact recipients and supplementary details without granting access", async () => {
    const profile = entry("Profile");
    const recipient = "ai.example.provider.inference · ai.example.provider.inference.account · exact-model-version";
    const state = mount([{ ...profile, requirements: [{ ...profile.requirements[0]!, recipient }] }]);
    await openReview();
    const target = document.querySelector<HTMLElement>(".update-setup__permission-recipient")!;
    expect(target.textContent).toBe(recipient);
    expect(target.tabIndex).toBe(0);
    target.focus();
    await vi.waitFor(() => expect(document.querySelector('[role="tooltip"][aria-hidden="false"]')?.textContent).toBe(recipient));
    const details = document.querySelector<HTMLButtonElement>('[aria-label="Permission details: Model and conversation access"]')!;
    details.focus();
    await vi.waitFor(() => {
      const tooltip = document.querySelector('[role="tooltip"][aria-hidden="false"]')!;
      expect(tooltip.textContent).toContain("Requested by caller");
      expect(tooltip.textContent).toContain("Capability: model.inference");
      expect(tooltip.textContent).toContain("Effect: unclassified external");
      expect(details.getAttribute("aria-describedby")).toContain(tooltip.id);
    });
    details.click();
    expect(state.authorize).not.toHaveBeenCalled();
    expect(state.controller.permissions.selected()).toEqual(["basic_profile:Profile"]);
  });
  test("an empty review keeps the no-access message and disables approval", async () => {
    const state = mount([entry("Current", "ready")]);
    await tick();
    await state.controller.permissions.startReview();
    expect(document.querySelector('table[aria-label="Reviewed permissions"]')).toBeNull();
    expect(document.body.textContent).toContain("No additional access is available to approve");
    expect(button("Allow reviewed permissions").disabled).toBe(true);
    expect(state.authorize).not.toHaveBeenCalled();
  });
  test("runs each selected owner sequentially and stops future commands on cancellation", async () => {
    const first = deferred<{ ownerKey: string; state: "authorized" }>();
    const authorize = vi.fn<UpdatePermissionOperations["authorize"]>(() => first.promise);
    const state = mount([entry("First"), entry("Second")], authorize); await openReview();
    button("Allow reviewed permissions").click(); await tick();
    expect(authorize).toHaveBeenCalledTimes(1);
    button("Stop after current request").click();
    expect(authorize.mock.calls[0]![0].signal!.aborted).toBe(false);
    first.resolve({ ownerKey: "basic_profile:First", state: "authorized" }); await tick();
    expect(authorize).toHaveBeenCalledTimes(1);
    expect(state.controller.permissions.results()).toEqual({ "basic_profile:First": "authorized", "basic_profile:Second": "pending" });
    expect(document.body.textContent).toContain("remaining permissions were not changed");
    button("Check current setup").click(); await tick();
    expect(state.inspectUpdateSetup).toHaveBeenCalledTimes(2);
    expect(authorize).toHaveBeenCalledTimes(1);
  });
  test.each(["rejected", "unknown"] as const)("retains partial results and stops on %s without replay or automatic resume", async disposition => {
    const authorize = vi.fn<UpdatePermissionOperations["authorize"]>()
      .mockImplementationOnce(async options => ({ ownerKey: options.ownerKey, state: "already_active" }))
      .mockRejectedValueOnce(new UpdatePermissionAuthorizationError(disposition));
    const state = mount([entry("First"), entry("Second"), entry("Third")], authorize); await openReview();
    button("Allow reviewed permissions").click(); await tick();
    expect(authorize).toHaveBeenCalledTimes(2);
    expect(state.controller.permissions.results()).toEqual({ "basic_profile:First": "already_active", "basic_profile:Second": disposition, "basic_profile:Third": "pending" });
    expect(state.controller.permissions.phase()).toBe("stopped");
    await state.controller.permissions.allow(); expect(authorize).toHaveBeenCalledTimes(2);
    state.controller.close(); state.controller.open(["updated"]); await tick();
    expect(state.review).toHaveBeenCalledTimes(1); expect(authorize).toHaveBeenCalledTimes(2);
  });
  test("authority replacement stops the review and never resumes after reconnection", async () => {
    const state = mount([entry("Basic")]); await openReview();
    state.setEnabled(false); await tick(); state.setEnabled(true); await tick();
    expect(state.controller.permissions.phase()).toBe("stopped");
    expect(state.controller.permissions.canAllow()).toBe(false);
    await state.controller.permissions.allow(); expect(state.authorize).not.toHaveBeenCalled();
    expect(document.body.textContent).toContain("no request will resume automatically");
  });
  test("a timed-out grant keeps its uncertain result even if a late success arrives", async () => {
    const pending = deferred<{ ownerKey: string; state: "authorized" }>();
    const authorize = vi.fn<UpdatePermissionOperations["authorize"]>(() => pending.promise);
    const state = mount([entry("First"), entry("Second")], authorize); await openReview();
    vi.useFakeTimers();
    const applying = state.controller.permissions.allow();
    await vi.advanceTimersByTimeAsync(30_001);
    await applying;
    expect(authorize).toHaveBeenCalledTimes(1);
    expect(authorize.mock.calls[0]![0].signal!.aborted).toBe(true);
    expect(state.controller.permissions.results()).toEqual({ "basic_profile:First": "unknown", "basic_profile:Second": "pending" });
    expect(state.controller.permissions.phase()).toBe("stopped");
    pending.resolve({ ownerKey: "basic_profile:First", state: "authorized" });
    await vi.advanceTimersByTimeAsync(1);
    await state.controller.permissions.allow();
    expect(authorize).toHaveBeenCalledTimes(1);
    expect(state.controller.permissions.results()["basic_profile:First"]).toBe("unknown");
    expect(document.body.textContent).toContain("no request was repeated");
  });
  test("review lifetime is enforced locally before any command", async () => {
    const state = mount([entry("Basic")]); await tick();
    state.review.mockResolvedValueOnce({ reviewId: "expired", expiresInSeconds: 0.001, entries: [entry("Basic")] } as UpdatePermissionReview);
    await state.controller.permissions.startReview();
    await new Promise(resolve => setTimeout(resolve, 5));
    await state.controller.permissions.allow();
    expect(state.authorize).not.toHaveBeenCalled(); expect(state.controller.permissions.phase()).toBe("stopped");
  });
  test("semantic services use the same owner review and existing connection repair stays actionable", async () => {
    const semantic = (kind: "semantic_indexing" | "conversation_relevance") => ({ ...entry(kind), ownerKind: kind, ownerKey: `${kind}:source`,
      target: { ...entry(kind).target, kind, sourcePluginId: "source", profileId: null, profileRevision: null, family: null } });
    const account = { ...entry("MCP", "needs_attention"), ownerKind: "connection" as const,
      target: { ...entry("x").target, kind: "connection" as const, connectionId: "account", connectionTypeId: "mcp", profileId: null, profileRevision: null, family: null } };
    const state = mount([semantic("semantic_indexing"), semantic("conversation_relevance"), account]); await openReview();
    expect(state.controller.permissions.selected()).toEqual(["semantic_indexing:source", "conversation_relevance:source"]);
    button("Open setup").click(); await tick(); await tick();
    expect(state.onOpen).toHaveBeenCalledWith(expect.objectContaining({ ownerKind: "connection", target: expect.objectContaining({ connectionId: "account" }) }));
    expect(state.authorize).not.toHaveBeenCalled();
  });
});
