import { describe, expect, test, vi } from "vitest";
import type { WebShellPresenterSessionMetadata } from "../../../contracts/governance/authority/shellAuthority";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";
import { createUpdateSetupOperations, parseUpdateSetup } from "./updateSetupClient";

const authority = { presenterSessionId: "presenter", authorityScope: "home-one", shellOrigin: "http://127.0.0.1:5173" } as WebShellPresenterSessionMetadata;
function snapshot(state = "settings_review") {
  return { complete: state === "ready", checked_owner_count: 1, items: [{ owner_kind: "plugin_settings", owner_id: "module.example", display_name: "Example", state, reason_codes: state === "ready" ? [] : ["settings_release_changed"], dependency_plugin_ids: ["module.example"], target: { kind: "plugin_settings", plugin_id: "module.example", profile_id: null, profile_revision: null, family: null, source_plugin_id: null, focus_session_id: null, focus_turn_id: null, connection_id: null, connection_type_id: null } }] };
}
describe("read-only update setup", () => {
  test("discard response after authority or origin replacement even with the same presenter ID", async () => {
    for (const change of [{ authorityScope: "home-two" }, { shellOrigin: "https://other.example" }]) {
      let parent = authority;
      const client = { get: vi.fn(async () => { parent = { ...parent, ...change }; return snapshot("ready"); }) } as unknown as TrustedRouteClient;
      await expect(createUpdateSetupOperations(client, () => parent).inspectUpdateSetup()).rejects.toThrow("presenter changed");
    }
  });
  test("passes exact filters, controls and presenter using GET only", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(snapshot());
    const client = { get, post: vi.fn(), put: vi.fn(), delete: vi.fn(), postBinary: vi.fn(), postWithoutBody: vi.fn() };
    const signal = new AbortController().signal;
    const result = await createUpdateSetupOperations(client, () => authority).inspectUpdateSetup({ updatedPluginIds: ["module.example"], computerAllowance: 16, delegationLifetimeSeconds: 1800, focus: { sessionId: "session", turnId: "turn" }, signal });
    expect(get).toHaveBeenCalledWith("/api/v1/update-setup?updated_plugin_id=module.example&computer_allowance=16&delegation_lifetime_seconds=1800&focus_session_id=session&focus_turn_id=turn", { signal, headers: { "Branespace-Presenter-Session-Id": "presenter" }, maxResponseBytes: 4_194_304 });
    expect(result.items[0]?.target.pluginId).toBe("module.example");
    expect(client.post).not.toHaveBeenCalled(); expect(client.put).not.toHaveBeenCalled();
  });
  test("rejects incomplete summary, duplicate owner and cross-owner target", () => {
    expect(() => parseUpdateSetup({ ...snapshot(), complete: true })).toThrow();
    const duplicate = snapshot(); duplicate.items.push(duplicate.items[0]!); duplicate.checked_owner_count = 2;
    expect(() => parseUpdateSetup(duplicate)).toThrow();
    const mismatch = snapshot(); mismatch.items[0]!.target.plugin_id = "other";
    expect(() => parseUpdateSetup(mismatch)).toThrow();
  });
  test("unavailable remains actionable uncertainty rather than complete", () => {
    const result = parseUpdateSetup(snapshot("unavailable"));
    expect(result.complete).toBe(false); expect(result.items[0]?.state).toBe("unavailable");
  });
  test("connection review carries an exact account and type, with no mutation", () => {
    const value = snapshot("connection_review"), row = value.items[0]!;
    row.owner_kind = "connection"; row.owner_id = "saved-account";
    Object.assign(row.target, { kind: "connection", plugin_id: null,
      connection_id: "saved-account", connection_type_id: "example.account" });
    expect(parseUpdateSetup(value).items[0]).toMatchObject({ ownerKind: "connection", state: "connection_review",
      target: { connectionId: "saved-account", connectionTypeId: "example.account" } });
    for (const change of [{ connection_id: "another-account" }, { connection_id: null }, { connection_type_id: null }]) {
      expect(() => parseUpdateSetup({ ...value, items: [{ ...row, target: { ...row.target, ...change } }] })).toThrow();
    }
    expect(() => parseUpdateSetup(snapshot("connection_review"))).toThrow();
  });
  test("discard response after presenter replacement", async () => {
    let parent = authority;
    const get = vi.fn<TrustedRouteClient["get"]>().mockImplementation(async () => { parent = { ...authority, presenterSessionId: "replacement" }; return snapshot("ready"); });
    const client = { get } as unknown as TrustedRouteClient;
    await expect(createUpdateSetupOperations(client, () => parent).inspectUpdateSetup()).rejects.toThrow("presenter changed");
  });
  test("rejects incomplete controls before transport and closed-response fields", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(snapshot());
    const client = { get, post: vi.fn(), put: vi.fn(), delete: vi.fn(), postBinary: vi.fn(), postWithoutBody: vi.fn() };
    const operations = createUpdateSetupOperations(client, () => authority);
    await expect(operations.inspectUpdateSetup({ computerAllowance: 16 })).rejects.toThrow("together");
    expect(get).not.toHaveBeenCalled();
    expect(() => parseUpdateSetup({ ...snapshot(), checked_owner_count: 0 })).toThrow();
    const row = snapshot().items[0]!;
    expect(() => parseUpdateSetup({ ...snapshot(), items: [{ ...row, unexpected: "hidden" }] })).toThrow();
  });
});
