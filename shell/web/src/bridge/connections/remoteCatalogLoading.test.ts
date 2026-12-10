// @vitest-environment node
import { afterEach, describe, expect, test, vi } from "vitest";
import { createRemoteCatalogLoading } from "./remoteCatalogLoading";
import { RemoteToolMutationError, type RemoteCatalogAccess, type RemoteCatalogOperation } from "../../contracts/connections/remoteTools";

const target = { sourceId: "source", connectionId: "connection" };
function operation(change: Partial<RemoteCatalogOperation> = {}): RemoteCatalogOperation {
  return { ...target, operationId: "catalog-1", status: "observed", dispatchStatus: "started",
    diagnosticCode: null, expiresAtEpochMs: Date.now() + 300_000, duplicate: false, catalogAvailable: true, ...change };
}
function fixture() {
  const review: RemoteCatalogAccess = { ...target, requirementId: "review", clientId: "gateway", endpoint: "https://example.test/mcp",
    authenticationClass: "oauth_bearer", selectionRevision: 1, grantRevision: 2, grantStatus: "active",
    callerPluginId: "caller", capabilityName: "mcp.catalog.read", riskClass: "high", authorityScopeDigest: "scope",
    providerId: "provider", providerPluginId: "plugin", networkPolicyClass: "public_only", dataEgressClass: "catalog_only", expiresInSeconds: 60 };
  const commands = {
    inspectLatestRemoteCatalog: vi.fn().mockResolvedValue({ ...target, operation: null }),
    reviewRemoteCatalogAccess: vi.fn().mockResolvedValue(review),
    discoverRemoteCatalog: vi.fn().mockResolvedValue(operation()),
  };
  return { commands, review, ...createRemoteCatalogLoading(commands) };
}
afterEach(() => vi.useRealTimers());

describe("explicit connection tool loading with existing access", () => {
  test("reuses live contents without reviewing or dispatching", async () => {
    const { commands, loadRemoteCatalog } = fixture();
    commands.inspectLatestRemoteCatalog.mockResolvedValue({ ...target, operation: operation() });
    await expect(loadRemoteCatalog(target)).resolves.toMatchObject({ operationId: "catalog-1", catalogAvailable: true });
    expect(commands.reviewRemoteCatalogAccess).not.toHaveBeenCalled();
    expect(commands.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test.each([null, operation({ expiresAtEpochMs: 1 }), operation({ catalogAvailable: false })])(
    "loads missing, expired or process-lost contents through one existing grant", async latest => {
      const { commands, loadRemoteCatalog } = fixture();
      commands.inspectLatestRemoteCatalog.mockResolvedValue({ ...target, operation: latest });
      await expect(loadRemoteCatalog(target)).resolves.toMatchObject({ catalogAvailable: true });
      expect(commands.discoverRemoteCatalog).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
        ...target, requirementId: "review", expectedSelectionRevision: 1, expectedGrantRevision: 2,
      }));
    },
  );

  test.each(["missing", "revoked"])("requests setup for %s access without granting anything", async grantStatus => {
    const { commands, review, loadRemoteCatalog } = fixture();
    commands.reviewRemoteCatalogAccess.mockResolvedValue({ ...review, grantStatus });
    await expect(loadRemoteCatalog(target)).rejects.toMatchObject({ state: "permission_required" });
    expect(commands.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test.each([{ grantRevision: 3 }, { authorityScopeDigest: "replacement" }, { endpoint: "https://changed.example.test/mcp" }])(
    "a bulk review must still match before its first catalog request: %j", async change => {
      const { commands, review, loadRemoteCatalog } = fixture();
      commands.reviewRemoteCatalogAccess.mockResolvedValue({ ...review, ...change });
      await expect(loadRemoteCatalog({ ...target, expectedAccess: review })).rejects.toMatchObject({ state: "conflict" });
      expect(commands.discoverRemoteCatalog).not.toHaveBeenCalled();
    },
  );

  test("a failed read cannot trigger discovery or expose private error details", async () => {
    const { commands, loadRemoteCatalog } = fixture();
    commands.inspectLatestRemoteCatalog.mockRejectedValue(new Error("private credentials"));
    await expect(loadRemoteCatalog(target)).rejects.toMatchObject({ state: "unavailable" });
    await expect(loadRemoteCatalog(target)).rejects.not.toThrow("private credentials");
    expect(commands.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("a confirmed discovery rejection carries its saved diagnostic into the setup dialog", async () => {
    const { commands, loadRemoteCatalog } = fixture();
    const refused = operation({ status: "rejected", catalogAvailable: false, diagnosticCode: "authorization_required" });
    commands.discoverRemoteCatalog.mockResolvedValue(refused);
    await expect(loadRemoteCatalog(target)).rejects.toMatchObject({ state: "permission_required", rejectedOperation: refused });
    expect(commands.discoverRemoteCatalog).toHaveBeenCalledOnce();
  });

  test.each(["reserved", "dispatch_started", "unavailable"] as const)("never repeats a %s operation", async status => {
    const { commands, loadRemoteCatalog } = fixture();
    commands.inspectLatestRemoteCatalog.mockResolvedValue({ ...target, operation: operation({ status, catalogAvailable: false }) });
    await expect(loadRemoteCatalog(target)).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(commands.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("one proved pre-dispatch expiry after OAuth renewal obtains a fresh unchanged review", async () => {
    const { commands, loadRemoteCatalog } = fixture();
    commands.discoverRemoteCatalog.mockRejectedValueOnce(new RemoteToolMutationError("conflict", "review_expired_after_refresh"));
    await loadRemoteCatalog(target);
    expect(commands.reviewRemoteCatalogAccess).toHaveBeenCalledTimes(2);
    expect(commands.discoverRemoteCatalog).toHaveBeenCalledTimes(2);
    expect(commands.discoverRemoteCatalog.mock.calls[0]![0].idempotencyKey)
      .not.toBe(commands.discoverRemoteCatalog.mock.calls[1]![0].idempotencyKey);
  });

  test.each([{ grantRevision: 3 }, { selectionRevision: 2 }, { authorityScopeDigest: "different" }])(
    "refuses changed authority after OAuth renewal: %j", async change => {
      const { commands, review, loadRemoteCatalog } = fixture();
      commands.reviewRemoteCatalogAccess.mockResolvedValueOnce(review).mockResolvedValue({ ...review, ...change });
      commands.discoverRemoteCatalog.mockRejectedValueOnce(new RemoteToolMutationError("conflict", "review_expired_after_refresh"));
      await expect(loadRemoteCatalog(target)).rejects.toMatchObject({ state: "conflict" });
      expect(commands.discoverRemoteCatalog).toHaveBeenCalledOnce();
    },
  );

  test("another pending operation blocks even the permitted fresh review", async () => {
    const { commands, loadRemoteCatalog } = fixture();
    commands.discoverRemoteCatalog.mockImplementationOnce(async () => {
      commands.inspectLatestRemoteCatalog.mockResolvedValue({ ...target, operation: operation({ status: "dispatch_started", catalogAvailable: false }) });
      throw new RemoteToolMutationError("conflict", "review_expired_after_refresh");
    });
    await expect(loadRemoteCatalog(target)).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(commands.discoverRemoteCatalog).toHaveBeenCalledOnce();
  });

  test("lost refresh responses cannot use the preceding fresh list to permit another dispatch", async () => {
    const { commands, loadRemoteCatalog } = fixture();
    commands.inspectLatestRemoteCatalog.mockResolvedValue({ ...target, operation: operation() });
    commands.discoverRemoteCatalog.mockRejectedValueOnce(new RemoteToolMutationError("outcome_unknown"));
    await expect(loadRemoteCatalog({ ...target, refresh: true })).rejects.toMatchObject({ state: "outcome_unknown" });
    await expect(loadRemoteCatalog(target)).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(commands.discoverRemoteCatalog).toHaveBeenCalledOnce();
    commands.inspectLatestRemoteCatalog.mockResolvedValue({ ...target, operation: operation({ operationId: "independently-observed" }) });
    await expect(loadRemoteCatalog(target)).resolves.toMatchObject({ operationId: "independently-observed" });
    expect(commands.discoverRemoteCatalog).toHaveBeenCalledOnce();
  });

  test("sign-in uncertainty remains with OAuth and does not latch an invented catalog dispatch", async () => {
    const { commands, loadRemoteCatalog } = fixture();
    commands.discoverRemoteCatalog.mockRejectedValueOnce(new RemoteToolMutationError("outcome_unknown", "oauth_recovery_required"));
    await expect(loadRemoteCatalog(target)).rejects.toMatchObject({ state: "oauth_recovery_required" });
    await expect(loadRemoteCatalog(target)).resolves.toMatchObject({ catalogAvailable: true });
    expect(commands.discoverRemoteCatalog).toHaveBeenCalledTimes(2);
  });

  test("overlapping sources on one connection cannot race credential refresh", async () => {
    const { commands, loadRemoteCatalog } = fixture();
    let finish!: (value: RemoteCatalogOperation) => void;
    commands.discoverRemoteCatalog.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    const first = loadRemoteCatalog(target);
    await vi.waitFor(() => expect(commands.discoverRemoteCatalog).toHaveBeenCalledOnce());
    await expect(loadRemoteCatalog({ ...target, sourceId: "other-source" })).rejects.toMatchObject({ state: "busy" });
    finish(operation());
    await first;
    expect(commands.discoverRemoteCatalog).toHaveBeenCalledOnce();
  });

  test("cancelling before reads has no effect; cancelling dispatch retains uncertainty", async () => {
    const { commands, loadRemoteCatalog } = fixture();
    const stopped = new AbortController(); stopped.abort();
    await expect(loadRemoteCatalog({ ...target, signal: stopped.signal })).rejects.toMatchObject({ name: "AbortError" });
    expect(commands.inspectLatestRemoteCatalog).not.toHaveBeenCalled();
    const active = new AbortController();
    commands.discoverRemoteCatalog.mockImplementationOnce(() => new Promise(() => undefined));
    const pending = loadRemoteCatalog({ ...target, signal: active.signal });
    await vi.waitFor(() => expect(commands.discoverRemoteCatalog).toHaveBeenCalledOnce());
    active.abort();
    await expect(pending).rejects.toMatchObject({ state: "outcome_unknown" });
    await expect(loadRemoteCatalog(target)).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(commands.discoverRemoteCatalog).toHaveBeenCalledOnce();
  });
});
