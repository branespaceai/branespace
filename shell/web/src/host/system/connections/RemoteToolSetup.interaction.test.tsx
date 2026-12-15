import { chooseConnectionOption, openConnectionDisclosure } from "../../../../test-support/connectionControls";
import { createRemoteCatalogLoading } from "../../../bridge/connections/remoteCatalogLoading";
import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import { type ConnectionRecord } from "../../../contracts/connections/connections";
import type { FunctionToolProfileOperations } from "../../../contracts/functionTools/functionTools";
import type { OAuthAuthorizationStatus } from "../../../contracts/connections/oauthConnections";
import {
  RemoteCatalogAccessReviewError, RemoteToolMutationError, type RemoteCatalogAccess, type RemoteCatalogLatest, type RemoteCatalogOperation,
  type RemoteClientSelection, type RemoteSource, type RemoteTarget, type RemoteToolOperations,
} from "../../../contracts/connections/remoteTools";
import { RemoteToolSetup } from "./RemoteToolSetup";

const CONNECTION = `conn_${"a".repeat(32)}`;
const OTHER_CONNECTION = `conn_${"b".repeat(32)}`;
const SOURCE = "22222222-2222-4222-8222-222222222222";
const OPTION = "33333333-3333-4333-8333-333333333333";
const SNAPSHOT = "44444444-4444-4444-8444-444444444444";
const REQUIREMENT = "55555555-5555-4555-8555-555555555555";
const OPERATION = "66666666-6666-4666-8666-666666666666";
const DISPOSERS: (() => void)[] = [];

afterEach(() => { DISPOSERS.splice(0).forEach((dispose) => dispose()); document.body.replaceChildren(); vi.useRealTimers(); vi.restoreAllMocks(); });

describe("MCP Settings interactions", () => {
  test("confirming the same gateway keeps access but retires the previous catalog", async () => {
    const operations = remoteOperations(true), changed = vi.fn();
    const target = { sourceId: SOURCE, connectionId: CONNECTION };
    const previous = catalog(target, { acceptedCount: 2 });
    operations.inspectLatestRemoteCatalog.mockResolvedValueOnce({ ...target, operation: previous });
    operations.saveRemoteClientSelection.mockResolvedValue({ selection: { ...chosen(target, true), revision: 2 }, duplicate: false });
    const review = operations.reviewRemoteCatalogAccess.getMockImplementation()!;
    operations.reviewRemoteCatalogAccess.mockImplementation(async scope => ({ ...await review(scope), selectionRevision: 2 }));
    const host = mount(() => <RemoteToolSetup source={customSource()} operations={operations} connections={[connection()]}
      refreshRevision={0} onCatalogChange={changed} />);
    await vi.waitFor(() => expect(changed).toHaveBeenLastCalledWith(previous));
    openDetails(host, "Connection options");
    button(host, "Confirm gateway choice").click();
    await vi.waitFor(() => expect(button(host, "Discover tools").disabled).toBe(false));
    expect(changed).toHaveBeenLastCalledWith(undefined);
    expect(host.textContent).not.toContain("2 tools available");
    expect(operations.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test.each([false, true])("gateway drift requires a reload before continuing (profile setup: %s)", async preferToolsStep => {
    const operations = remoteOperations(preferToolsStep);
    const options = clientOptions({ sourceId: SOURCE, connectionId: CONNECTION }, true);
    operations.listRemoteClientOptions.mockResolvedValueOnce({ ...options, selectionRevision: 2 });
    const host = mount(() => <RemoteToolSetup source={customSource()} operations={operations} connections={[connection()]}
      refreshRevision={0} preferToolsStep={preferToolsStep} />);
    await vi.waitFor(() => expect(host.querySelector('[role="alert"]')?.textContent).toContain("The gateway choice changed"));
    expect(isStepVisible(host, "Connection method")).toBe(true);
    expect(button(host, "Next").disabled).toBe(true);
    expect(operations.reviewRemoteCatalogAccess).not.toHaveBeenCalled();
    button(host, "Reload connection methods").click();
    if (preferToolsStep) await vi.waitFor(() => expect(isStepVisible(host, "Tools")).toBe(true));
    else await vi.waitFor(() => expect(button(host, "Next").disabled).toBe(false));
    expect(operations.saveRemoteClientSelection).not.toHaveBeenCalled();
    expect(operations.authorizeRemoteCatalog).not.toHaveBeenCalled();
  });

  test("a stale catalog choice returns to the connection method and requires explicit reconfirmation", async () => {
    const operations = remoteOperations(true);
    operations.reviewRemoteCatalogAccess.mockRejectedValueOnce(new RemoteCatalogAccessReviewError("client_selection_required"));
    const host = mountSetup(operations);
    await vi.waitFor(() => expect(button(host, "Next").disabled).toBe(false));
    button(host, "Next").click();
    await vi.waitFor(() => expect(host.textContent).toContain("The connection changed"));
    expect(operations.saveRemoteClientSelection).not.toHaveBeenCalled();
    button(host, "Review connection method").click();
    await vi.waitFor(() => expect(button(host, "Confirm gateway choice").disabled).toBe(false));
    expect(isStepVisible(host, "Connection method")).toBe(true);
    expect(operations.listRemoteClientOptions).toHaveBeenCalledTimes(2);
    expect(operations.saveRemoteClientSelection).not.toHaveBeenCalled();
    button(host, "Confirm gateway choice").click();
    await vi.waitFor(() => expect(host.querySelector('[aria-label="Catalog access review"]')).not.toBeNull());
    expect(operations.saveRemoteClientSelection).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      snapshotId: SNAPSHOT, optionId: OPTION, expectedRevision: 1,
    }));
    expect(isStepVisible(host, "Tools")).toBe(true);
    expect(operations.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("an unclassified review failure stays generic and never exposes private details", async () => {
    const operations = remoteOperations(true);
    operations.reviewRemoteCatalogAccess.mockRejectedValueOnce(new Error("private provider detail"));
    const host = mountSetup(operations);
    await vi.waitFor(() => expect(button(host, "Next").disabled).toBe(false));
    button(host, "Next").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Catalog access cannot be reviewed"));
    expect(host.textContent).not.toContain("private provider detail");
    expect(host.textContent).not.toContain("Review connection method");
    expect(operations.saveRemoteClientSelection).not.toHaveBeenCalled();
  });

  test("an unavailable catalog caller offers plugin recovery and a fresh review clears it without granting access", async () => {
    const operations = remoteOperations(true);
    operations.reviewRemoteCatalogAccess.mockRejectedValueOnce(new RemoteCatalogAccessReviewError("catalog_caller_unavailable"));
    const onOpenPlugins = vi.fn();
    const host = mount(() => <RemoteToolSetup source={customSource()} connections={[connection()]}
      operations={operations} refreshRevision={0} onOpenPlugins={onOpenPlugins} />);
    await vi.waitFor(() => expect(button(host, "Next").disabled).toBe(false));
    button(host, "Next").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Core Remote Tool Catalog Caller"));
    expect(host.textContent).toContain("System → Settings → Plugins");
    expect(host.textContent).not.toContain("Review sign-in");
    expect(host.textContent).not.toContain("Review connection method");
    const repair = button(host, "Open plugins");
    expect(repair.closest('[role="alert"]')).not.toBeNull();
    expect(onOpenPlugins).not.toHaveBeenCalled();
    repair.click();
    expect(onOpenPlugins).toHaveBeenCalledTimes(1);
    expect(operations.reviewRemoteCatalogAccess).toHaveBeenCalledTimes(1);
    button(host, "Review catalog access").click();
    await vi.waitFor(() => expect(host.querySelector('[aria-label="Catalog access review"]')).not.toBeNull());
    expect(host.textContent).not.toContain("Core Remote Tool Catalog Caller");
    expect(host.textContent).not.toContain("Open plugins");
    expect(operations.reviewRemoteCatalogAccess).toHaveBeenCalledTimes(2);
    expect(operations.saveRemoteClientSelection).not.toHaveBeenCalled();
    expect(operations.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("stale OAuth binding offers explicit sign-in and stays latched until a new authorization generation", async () => {
    const operations = remoteOperations(true);
    operations.reviewRemoteCatalogAccess.mockRejectedValueOnce(new RemoteCatalogAccessReviewError("oauth_reauthorization_required"));
    const inspect = vi.fn().mockResolvedValue(oauthStatus("ready"));
    const prepare = vi.fn();
    const [revision, setRevision] = createSignal(0);
    const host = mount(() => <RemoteToolSetup source={customSource({ authenticationClass: "oauth_bearer" })}
      connections={[connection()]} operations={operations} refreshRevision={revision()}
      oauthOperations={{ inspectOAuthAuthorization: inspect, prepareOAuthSetup: prepare }} />);
    await vi.waitFor(() => expect(host.textContent).toContain("The connection changed since this account was authorized"));
    button(host, "Review sign-in").click();
    expect(isStepVisible(host, "Sign-in")).toBe(true);
    expect(button(host, "Sign in again").disabled).toBe(false);
    expect(host.textContent).toContain("Sign-in needs review");
    expect(prepare).not.toHaveBeenCalled();
    inspect.mockResolvedValue({ ...oauthStatus("ready"), credentialRevision: 2, leaseGeneration: 3 });
    window.dispatchEvent(new Event("focus"));
    await vi.waitFor(() => expect(inspect).toHaveBeenCalledTimes(2));
    expect(button(host, "Sign in again").disabled).toBe(false);
    expect(() => button(host, "Continue to tools")).toThrow();
    setRevision(1);
    await vi.waitFor(() => expect(inspect).toHaveBeenCalledTimes(3));
    await vi.waitFor(() => expect(button(host, "Sign in again").disabled).toBe(false));
    expect(() => button(host, "Continue to tools")).toThrow();
    inspect.mockResolvedValue({ ...oauthStatus("ready"), generation: 2, credentialRevision: 3, leaseGeneration: 4 });
    window.dispatchEvent(new Event("focus"));
    await vi.waitFor(() => expect(button(host, "Continue to tools").disabled).toBe(false));
    expect(host.textContent).not.toContain("Sign-in needs review");
    button(host, "Continue to tools").click();
    await vi.waitFor(() => expect(isStepVisible(host, "Tools")).toBe(true));
    await vi.waitFor(() => expect(host.querySelector('[aria-label="Catalog access review"]')).not.toBeNull());
    expect(prepare).not.toHaveBeenCalled();
    expect(operations.saveRemoteClientSelection).not.toHaveBeenCalled();
    expect(operations.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test.each(["client_selection_required", "catalog_caller_unavailable"] as const)("a superseded %s review cannot move the user out of Tools", async (reason) => {
    const operations = remoteOperations(true);
    let reject!: (error: Error) => void;
    operations.reviewRemoteCatalogAccess.mockImplementationOnce(() => new Promise((_resolve, fail) => { reject = fail; }));
    const [revision, setRevision] = createSignal(0);
    const host = mount(() => <RemoteToolSetup source={customSource()} connections={[connection()]}
      operations={operations} refreshRevision={revision()} />);
    await vi.waitFor(() => expect(button(host, "Next").disabled).toBe(false));
    button(host, "Next").click();
    await vi.waitFor(() => expect(operations.reviewRemoteCatalogAccess).toHaveBeenCalledOnce());
    setRevision(1);
    reject(new RemoteCatalogAccessReviewError(reason));
    await vi.waitFor(() => expect(button(host, "Discover tools").disabled).toBe(false));
    expect(isStepVisible(host, "Tools")).toBe(true);
    expect(host.textContent).not.toContain("The connection changed");
    expect(host.textContent).not.toContain("Review connection method");
    expect(host.textContent).not.toContain("Core Remote Tool Catalog Caller");
    expect(operations.saveRemoteClientSelection).not.toHaveBeenCalled();
  });

  test("OAuth readiness reuses the pending saved-state load when reopening setup", async () => {
    const operations = remoteOperations(true);
    let finish!: (value: RemoteCatalogLatest) => void;
    const pending = new Promise<RemoteCatalogLatest>(resolve => { finish = resolve; });
    operations.inspectLatestRemoteCatalog.mockImplementation(() => pending);
    const host = mount(() => <RemoteToolSetup source={customSource({ authenticationClass: "oauth_bearer" })}
      connections={[connection()]} operations={operations} refreshRevision={0}
      oauthOperations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(oauthStatus("ready")) }} />);
    await vi.waitFor(() => expect(operations.inspectLatestRemoteCatalog).toHaveBeenCalledTimes(1));
    expect(operations.inspectLatestRemoteCatalog.mock.calls[0]![0].signal?.aborted).toBe(false);
    finish({ sourceId: SOURCE, connectionId: CONNECTION, operation: catalog({ sourceId: SOURCE, connectionId: CONNECTION }) });
    await vi.waitFor(() => expect(isStepVisible(host, "Tools")).toBe(true));
    await vi.waitFor(() => expect(host.textContent).toContain("Tools available"));
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(operations.authorizeRemoteCatalog).not.toHaveBeenCalled();
  });

  test("waits for admission plus the discovery budget without sending a second request", async () => {
    const operations = remoteOperations(true);
    let finish!: (value: RemoteCatalogOperation) => void;
    operations.discoverRemoteCatalog.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    const host = mountSetup(operations);
    await reviewActive(host);
    vi.useFakeTimers();
    button(host, "Discover tools").click();
    await vi.advanceTimersByTimeAsync(70_000);
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledTimes(1);
    expect(operations.discoverRemoteCatalog.mock.calls[0]![0].signal?.aborted).toBe(false);
    expect(host.textContent).not.toContain("Request result unknown");
    finish(catalog({ sourceId: SOURCE, connectionId: CONNECTION }));
    await vi.waitFor(() => expect(host.textContent).toContain("Tools available"));
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledTimes(1);
  });

  test("can reconfirm an updated gateway with the same client identity", async () => {
    const operations = remoteOperations(true);
    const host = mountSetup(operations);
    await vi.waitFor(() => expect(button(host, "Next").disabled).toBe(false));
    openDetails(host, "Connection options");
    button(host, "Confirm gateway choice").click();
    await vi.waitFor(() => expect(operations.saveRemoteClientSelection).toHaveBeenCalledTimes(1));
    expect(operations.saveRemoteClientSelection).toHaveBeenCalledWith(expect.objectContaining({
      snapshotId: SNAPSHOT, optionId: OPTION, expectedRevision: 1,
    }));
    await vi.waitFor(() => expect(isStepVisible(host, "Tools")).toBe(true));
    expect(operations.clearRemoteClientSelection).not.toHaveBeenCalled();
    expect(operations.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("keeps discovery progress inside its button without repeating the remote request", async () => {
    const operations = remoteOperations(true);
    let finish!: (value: RemoteCatalogOperation) => void;
    operations.discoverRemoteCatalog.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    const host = mountSetup(operations);
    await reviewActive(host);
    const discover = button(host, "Discover tools");
    discover.click(); discover.click();
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledTimes(1);
    expect(discover.disabled).toBe(true);
    expect(discover.getAttribute("aria-busy")).toBe("true");
    expect(discover.querySelector<HTMLElement>(".ui-async-button__spinner")?.hidden).toBe(false);
    expect(host.querySelectorAll('button[aria-busy="true"]')).toHaveLength(1);
    finish(catalog({ sourceId: SOURCE, connectionId: CONNECTION }));
    await vi.waitFor(() => expect(host.textContent).toContain("Tools available"));
    expect(host.querySelectorAll('button[aria-busy="true"]')).toHaveLength(0);
  });

  test("returning from browser sign-in advances the wizard using status reads only", async () => {
    const operations = remoteOperations();
    let signedIn = false;
    const inspect = vi.fn().mockImplementation(async () => oauthStatus(signedIn ? "ready" : "authorizing"));
    const prepare = vi.fn(), decide = vi.fn();
    const host = mount(() => <RemoteToolSetup source={customSource({ authenticationClass: "oauth_bearer" })}
      connections={[connection()]} operations={operations} refreshRevision={0}
      oauthOperations={{ inspectOAuthAuthorization: inspect, prepareOAuthSetup: prepare, decideOAuthSetup: decide }} />);
    await vi.waitFor(() => expect(host.textContent).toContain("Sign-in in progress"));
    expect(isStepVisible(host, "Sign-in")).toBe(true);
    expect(isStepVisible(host, "Connection method")).toBe(false);
    expect(isStepVisible(host, "Tools")).toBe(false);
    expect(operations.saveRemoteClientSelection).not.toHaveBeenCalled();
    signedIn = true;
    window.dispatchEvent(new Event("focus"));
    await vi.waitFor(() => expect(isStepVisible(host, "Connection method")).toBe(true));
    expect(inspect).toHaveBeenCalledTimes(2);
    expect(prepare).not.toHaveBeenCalled(); expect(decide).not.toHaveBeenCalled();
    expect(operations.saveRemoteClientSelection).not.toHaveBeenCalled();
    await vi.waitFor(() => expect(button(host, "Review tool access").disabled).toBe(false));
    expect(host.querySelector('[aria-label="MCP gateway"]')).toBeNull();
    expect(host.textContent).toContain("will read this server’s tool list");
    button(host, "Review tool access").click();
    await vi.waitFor(() => expect(isStepVisible(host, "Tools")).toBe(true));
    expect(operations.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
    openDetails(host, "Tool access options");
    button(host, "Change gateway").click();
    expect(isStepVisible(host, "Connection method")).toBe(true);
  });

  test("successful local recovery advances only after the recovery action finishes", async () => {
    let current = oauthStatus("outcome_unknown");
    const recover = vi.fn().mockImplementation(async () => current = oauthStatus("ready"));
    const host = mount(() => <RemoteToolSetup source={customSource({ authenticationClass: "oauth_bearer" })}
      connections={[connection()]} operations={remoteOperations()} refreshRevision={0}
      oauthOperations={{ inspectOAuthAuthorization: vi.fn().mockImplementation(async () => current), reconcileOAuth: recover }} />);
    await vi.waitFor(() => expect(button(host, "Check sign-in result").disabled).toBe(false));
    button(host, "Check sign-in result").click();
    await vi.waitFor(() => expect(isStepVisible(host, "Connection method")).toBe(true));
    expect(recover).toHaveBeenCalledTimes(1);
  });

  test.each([false, true])("an uncertain refresh returns to OAuth recovery without trapping an undispatched catalog request (prior unknown: %s)", async (priorUnknown) => {
    let current = oauthStatus("ready");
    const operations = remoteOperations(true);
    if (priorUnknown) operations.discoverRemoteCatalog.mockRejectedValueOnce(new RemoteToolMutationError("outcome_unknown"));
    operations.discoverRemoteCatalog.mockImplementationOnce(async () => {
      current = oauthStatus("outcome_unknown");
      throw new RemoteToolMutationError("outcome_unknown", "oauth_recovery_required");
    });
    const inspect = vi.fn().mockImplementation(async () => current);
    const recover = vi.fn().mockImplementation(async () => current);
    const prepare = vi.fn(), decide = vi.fn();
    const host = mount(() => <RemoteToolSetup source={customSource({ authenticationClass: "oauth_bearer" })}
      connections={[connection()]} operations={operations} refreshRevision={0} preferToolsStep
      oauthOperations={{ inspectOAuthAuthorization: inspect, reconcileOAuth: recover,
        prepareOAuthSetup: prepare, decideOAuthSetup: decide }} />);
    await vi.waitFor(() => expect(button(host, "Discover tools").disabled).toBe(false));
    button(host, "Discover tools").click();
    if (priorUnknown) {
      await vi.waitFor(() => expect(host.textContent).toContain("Request result unknown"));
      const signIn = Array.from(host.querySelectorAll(".remote-tools__steps button"))
        .find(element => element.textContent?.includes("Sign in")) as HTMLButtonElement;
      signIn.click();
      expect(isStepVisible(host, "Sign-in")).toBe(true);
      button(host, "Inspect saved state").click();
      await vi.waitFor(() => expect(operations.inspectLatestRemoteCatalog).toHaveBeenCalledTimes(2));
      expect(operations.discoverRemoteCatalog).toHaveBeenCalledTimes(1);
      await vi.waitFor(() => expect(button(host, "Retry same request").disabled).toBe(false));
      button(host, "Retry same request").click();
    }
    await vi.waitFor(() => expect(host.textContent).toContain("Tool discovery did not start"));
    await vi.waitFor(() => expect(button(host, "Check sign-in result").disabled).toBe(false));
    expect(isStepVisible(host, "Sign-in")).toBe(true);
    expect([...host.querySelectorAll(".ui-alert")].filter(panel => !panel.closest("[hidden]"))).toHaveLength(1);
    expect(host.textContent).not.toContain("Request result unknown");
    expect(host.textContent).not.toContain("Retry same request");
    expect(inspect.mock.calls.length).toBeGreaterThanOrEqual(2);
    expect(recover).not.toHaveBeenCalled(); expect(prepare).not.toHaveBeenCalled(); expect(decide).not.toHaveBeenCalled();
    const attempts = priorUnknown ? 2 : 1;
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledTimes(attempts);
    if (priorUnknown) expect(operations.discoverRemoteCatalog.mock.calls[0]![0].idempotencyKey)
      .toBe(operations.discoverRemoteCatalog.mock.calls[1]![0].idempotencyKey);
    button(host, "Check sign-in result").click();
    await vi.waitFor(() => expect(button(host, "Sign in again").disabled).toBe(false));
    expect(host.textContent).toContain("No completed sign-in was recovered");
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledTimes(attempts);
    current = { ...oauthStatus("ready"), generation: 2 };
    window.dispatchEvent(new Event("focus"));
    await vi.waitFor(() => expect(button(host, "Discover tools").disabled).toBe(false));
    expect(host.textContent).not.toContain("Tool discovery did not start");
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledTimes(attempts);
    button(host, "Discover tools").click();
    await vi.waitFor(() => expect(operations.discoverRemoteCatalog).toHaveBeenCalledTimes(attempts + 1));
    expect(operations.discoverRemoteCatalog.mock.calls[0]![0].idempotencyKey)
      .not.toBe(operations.discoverRemoteCatalog.mock.calls[attempts]![0].idempotencyKey);
    expect(operations.authorizeRemoteCatalog).not.toHaveBeenCalled();
  });

  test("expired sign-in without approved refresh stays on the sign-in step", async () => {
    const operations = remoteOperations();
    const expired = { ...oauthStatus("ready"), expiresAtEpochMs: Date.now() - 1_000, refreshAvailable: false };
    const host = mount(() => <RemoteToolSetup source={customSource({ authenticationClass: "oauth_bearer" })}
      connections={[connection()]} operations={operations} refreshRevision={0}
      oauthOperations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(expired), prepareOAuthSetup: vi.fn() }} />);
    await vi.waitFor(() => expect(host.textContent).toContain("Sign-in expired"));
    expect(isStepVisible(host, "Sign-in")).toBe(true);
    expect(host.querySelector<HTMLButtonElement>(".remote-tools__steps li:nth-child(2) button")?.disabled).toBe(true);
    expect(button(host, "Sign in again").closest(".br-accordion__content")).toBeNull();
    expect(operations.reviewRemoteCatalogAccess).not.toHaveBeenCalled();
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test.each<[Partial<RemoteCatalogOperation>, string | null]>([
    [{ acceptedCount: 3 }, "3 tools in the current catalog"],
    [{ acceptedCount: 1 }, "1 tool in the current catalog"],
    [{ acceptedCount: 0 }, "0 tools in the current catalog"],
    [{}, null],
    [{ acceptedCount: 3, expiresAtEpochMs: 1 }, null],
    [{ acceptedCount: 3, dispatchStatus: "unknown" }, null],
    [{ acceptedCount: 3, status: "rejected" }, null],
  ])("the sign-in summary uses the inspected catalog count for %j", async (recorded, expected) => {
    const operations = remoteOperations(true);
    operations.inspectLatestRemoteCatalog.mockImplementation(async scope => ({ ...scope, operation: catalog(scope, recorded) }));
    const host = mount(() => <RemoteToolSetup source={customSource({ authenticationClass: "oauth_bearer" })}
      connections={[connection()]} operations={operations} refreshRevision={0}
      oauthOperations={{ inspectOAuthAuthorization: async () => oauthStatus("ready") }} />);
    await vi.waitFor(() => expect(isStepVisible(host, "Tools")).toBe(true));
    host.querySelector<HTMLButtonElement>(".remote-tools__steps button")!.click();
    const summary = host.querySelector<HTMLElement>('[aria-label="Sign-in step"] header')!;
    expect(summary.querySelector('[role="status"]')?.textContent).toBe("Signed in");
    expect(button(summary, "Continue to tools").dataset.variant).toBe("primary");
    expect(summary.querySelector("small")?.textContent ?? null).toBe(expected);
    button(summary, "Continue to tools").click();
    expect(isStepVisible(host, "Tools")).toBe(true);
    expect(document.activeElement).toBe(host.querySelector('[aria-label="Tools step"] h3'));
    expect(operations.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("displays the credential-recipient disclosure and passes only the displayed review on explicit acceptance", async () => {
    const operations = remoteOperations(true);
    const recipient = {
      schema_id: "agent.tool.static_mcp_recipient_review.v1" as const, schema_version: 1 as const,
      authority_requirement_id: REQUIREMENT, acceptance_digest: `sha256:${"a".repeat(64)}`,
      canonical_request_digest: `sha256:${"b".repeat(64)}`, trusted_rendering_digest: `sha256:${"c".repeat(64)}`,
      fingerprint: "c".repeat(16), issued_at: new Date(Date.now() - 1000).toISOString(),
      expires_at: new Date(Date.now() + 59000).toISOString(), rendering: '{"endpoint": "https://tools.example.test/mcp", "disclosure": "Synthetic exact review"}',
    };
    operations.reviewRemoteCatalogAccess.mockImplementation(async (scope) => ({
      ...scope, requirementId: REQUIREMENT, clientId: "fixture.gateway", endpoint: "https://tools.example.test/mcp",
      authenticationClass: "static_bearer", recipientReview: recipient, selectionRevision: 1, grantRevision: null,
      grantStatus: "missing", callerPluginId: "ai.branespace.core.remote_tool_catalog_caller", capabilityName: "mcp.catalog.read",
      riskClass: "high", authorityScopeDigest: `sha256:${"d".repeat(64)}`, providerId: "fixture.catalog",
      providerPluginId: "fixture.provider", networkPolicyClass: "strict", dataEgressClass: "remote", expiresInSeconds: 60,
    }));
    const host = mountSetup(operations, customSource({ authenticationClass: "static_bearer" }));
    await reviewActive(host);
    expect(host.textContent).toContain("Response scans cannot guarantee confidentiality");
    expect(host.querySelector("pre")?.textContent).toBe(recipient.rendering);
    expect(operations.authorizeRemoteCatalog).not.toHaveBeenCalled();
    button(host, "Trust recipient and discover tools").click();
    await vi.waitFor(() => expect(operations.authorizeRemoteCatalog).toHaveBeenCalledTimes(1));
    expect(operations.authorizeRemoteCatalog.mock.calls[0]?.[0].recipientReview).toBe(recipient);
    await vi.waitFor(() => expect(host.textContent).toContain("Tool access changed during setup"));
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("one explicit grant discovers tools after confirming the saved access for this gateway", async () => {
    const operations = remoteOperations();
    const host = mountSetup(operations, pluginSource());
    expect(select(host, "MCP connection").textContent).toContain("Choose a connection");
    expect(operations.listRemoteClientOptions).not.toHaveBeenCalled();
    await chooseConnectionOption(host, "MCP connection", CONNECTION);
    await vi.waitFor(() => expect(select(host, "MCP gateway").disabled).toBe(false));
    expect(select(host, "MCP gateway").textContent).toContain("Fixture gateway");
    expect(button(host, "Next").disabled).toBe(false);
    expect(operations.saveRemoteClientSelection).not.toHaveBeenCalled();
    expect(isStepVisible(host, "Connection method")).toBe(true);
    expect(isStepVisible(host, "Tools")).toBe(false);
    button(host, "Next").click();
    await vi.waitFor(() => expect(button(host, "Allow access and discover tools").disabled).toBe(false));
    expect(isStepVisible(host, "Tools")).toBe(true);
    expect(isStepVisible(host, "Connection method")).toBe(false);
    expect(operations.saveRemoteClientSelection).toHaveBeenCalledWith(expect.objectContaining({
      sourceId: "fixture.tools", connectionId: CONNECTION, snapshotId: SNAPSHOT, optionId: OPTION, expectedRevision: 0,
    }));
    expect(operations.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(host.textContent).toContain("https://tools.example.test/mcp");
    expect(host.textContent).toContain("high");
    button(host, "Allow access and discover tools").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Tools available"));
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledTimes(1);
    expect(operations.reviewRemoteCatalogAccess).toHaveBeenCalledTimes(2);
    expect(operations.authorizeRemoteCatalog).toHaveBeenCalledTimes(1);
    expect(operations.discoverRemoteCatalog.mock.calls[0][0].idempotencyKey).not.toBe(
      operations.authorizeRemoteCatalog.mock.calls[0][0].idempotencyKey);
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledWith(expect.objectContaining({ requirementId: REQUIREMENT, expectedGrantRevision: 1, expectedSelectionRevision: 1 }));
    openDetails(host, "Tool access options");
    button(host, "Refresh saved state").click();
    await vi.waitFor(() => expect(operations.inspectLatestRemoteCatalog).toHaveBeenCalledTimes(2));
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledTimes(1);
  });

  test("one status refresh reads the saved gateway and access, then a profile opens directly without granting or loading tools", async () => {
    const operations = remoteOperations(true), open = vi.fn();
    const target = { sourceId: SOURCE, connectionId: CONNECTION };
    operations.inspectLatestRemoteCatalog.mockResolvedValue({ ...target, operation: catalog(target, { acceptedCount: 4 }) });
    const presets = ["Main", "Retired", "Research"].map(name => ({ presetId: name, displayName: name, status: name === "Retired" ? "deleted" : "active" }));
    const profiles = { listFunctionToolProfiles: vi.fn().mockResolvedValue({ presets, nextAfterPresetId: null }) } as unknown as FunctionToolProfileOperations;
    const host = mount(() => <RemoteToolSetup source={customSource({ authenticationClass: "oauth_bearer" })}
      connections={[connection()]} operations={operations} refreshRevision={0} profileOperations={profiles} onOpenProfiles={open}
      oauthOperations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(oauthStatus("ready")) }} />);
    await vi.waitFor(() => expect(host.textContent).toContain("4 tools available"));
    openDetails(host, "Tool access options");
    await vi.waitFor(() => expect(button(host, "Revoke catalog access").disabled).toBe(false));
    button(host, "Refresh saved state").click();
    await vi.waitFor(() => expect(operations.reviewRemoteCatalogAccess).toHaveBeenCalledTimes(2));
    expect(operations.inspectLatestRemoteCatalog).toHaveBeenCalledTimes(2);
    expect(button(host, "Revoke catalog access").disabled).toBe(false);
    operations.listRemoteClientOptions.mockRejectedValueOnce(new Error("gateway list unavailable"));
    button(host, "Refresh saved state").click();
    await vi.waitFor(() => expect(button(host, "Review catalog access").disabled).toBe(false));
    button(host, "Review catalog access").click();
    await vi.waitFor(() => expect(button(host, "Revoke catalog access").disabled).toBe(false));
    expect(host.textContent).not.toContain("Retired");
    expect(open).not.toHaveBeenCalled();
    host.querySelector<HTMLButtonElement>('[aria-label="Choose tools for Research"]')!.click();
    expect(open).toHaveBeenCalledExactlyOnceWith({ profile: presets[2], target });
    expect(operations.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(operations.revokeRemoteCatalog).not.toHaveBeenCalled();
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("a grant with an unconfirmed reply never starts discovery", async () => {
    const operations = remoteOperations();
    operations.authorizeRemoteCatalog.mockRejectedValueOnce(new RemoteToolMutationError("outcome_unknown"));
    const host = mountSetup(operations);
    await reviewActive(host);
    button(host, "Allow access and discover tools").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Request result unknown"));
    expect(operations.authorizeRemoteCatalog).toHaveBeenCalledTimes(1);
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("a different permission scope after a confirmed grant needs a new discovery decision", async () => {
    const operations = remoteOperations();
    const inspect = operations.reviewRemoteCatalogAccess.getMockImplementation()!;
    operations.reviewRemoteCatalogAccess.mockImplementationOnce(inspect).mockImplementationOnce(async scope => ({
      ...await inspect(scope), authorityScopeDigest: `sha256:${"f".repeat(64)}`,
    }));
    const host = mountSetup(operations);
    await reviewActive(host);
    button(host, "Allow access and discover tools").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Tool access changed during setup"));
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test.each(["authorization_required", "catalog_invalid"] as const)("keeps an earlier rejection in discovery history (%s)", async diagnosticCode => {
    const operations = remoteOperations(true);
    operations.inspectLatestRemoteCatalog.mockImplementation(async target => ({ ...target,
      operation: catalog(target, { status: "rejected", catalogAvailable: false, diagnosticCode }),
    }));
    const host = mountSetup(operations);
    await reviewActive(host);
    expect(host.querySelector('[role="alert"]')).toBeNull();
    openDetails(host, "Previous discovery");
    expect(host.textContent).toContain(diagnosticCode === "authorization_required" ? "server refused access" : "could not validate the tool list");
    expect(host.querySelector("code")?.textContent).toBe(diagnosticCode);
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("one pending discovery replaces the old error and survives a settings refresh", async () => {
    const operations = remoteOperations(true);
    const scope = { sourceId: SOURCE, connectionId: CONNECTION };
    operations.inspectLatestRemoteCatalog.mockResolvedValue({ ...scope, operation: catalog(scope, {
      status: "rejected", catalogAvailable: false, diagnosticCode: "catalog_invalid",
    }) });
    let finish!: (value: RemoteCatalogOperation) => void;
    operations.discoverRemoteCatalog.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    const [revision, setRevision] = createSignal(0);
    const host = mount(() => <RemoteToolSetup source={customSource()} connections={[connection()]}
      operations={operations} refreshRevision={revision()} />);
    await reviewActive(host);
    button(host, "Discover tools").click();
    setRevision(1);
    expect(operations.discoverRemoteCatalog.mock.calls[0]![0].signal?.aborted).toBe(false);
    expect(host.querySelector('[role="alert"]')).toBeNull();
    expect(host.textContent).toContain("Discovering tools");
    expect(host.textContent).not.toContain("catalog_invalid");
    finish(catalog(scope, { acceptedCount: 4 }));
    await vi.waitFor(() => expect(host.textContent).toContain("4 tools available"));
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledOnce();
  });

  test("a rejection from the current request stays visible with one reason", async () => {
    const operations = remoteOperations(true);
    operations.discoverRemoteCatalog.mockImplementationOnce(async scope => catalog(scope, {
      status: "rejected", catalogAvailable: false, diagnosticCode: "provider_unavailable",
    }));
    const host = mountSetup(operations);
    await reviewActive(host);
    button(host, "Discover tools").click();
    await vi.waitFor(() => expect(host.querySelector('[role="alert"] code')?.textContent).toBe("provider_unavailable"));
    expect(host.querySelectorAll('[role="alert"]')).toHaveLength(1);
    expect(button(host, "Discover tools").disabled).toBe(false);
  });

  test("an unknown discovery stops new actions and an explicit retry keeps its key", async () => {
    const operations = remoteOperations(true);
    operations.discoverRemoteCatalog.mockRejectedValueOnce(new RemoteToolMutationError("outcome_unknown"))
      .mockResolvedValueOnce(catalog({ sourceId: SOURCE, connectionId: CONNECTION }, { status: "dispatch_started", duplicate: true, catalogAvailable: false, expiresAtEpochMs: null }));
    const host = mountSetup(operations);
    await reviewActive(host);
    button(host, "Discover tools").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Request result unknown"));
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledTimes(1);
    openDetails(host, "Tool access options");
    button(host, "Refresh saved state").click();
    await vi.waitFor(() => expect(operations.inspectLatestRemoteCatalog).toHaveBeenCalledTimes(2));
    await vi.waitFor(() => expect(button(host, "Review catalog access").disabled).toBe(true));
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledTimes(1);
    await vi.waitFor(() => expect(button(host, "Retry same request").disabled).toBe(false));
    button(host, "Retry same request").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Discovery is unresolved"));
    const first = operations.discoverRemoteCatalog.mock.calls[0]?.[0];
    const second = operations.discoverRemoteCatalog.mock.calls[1]?.[0];
    expect(second).toMatchObject({ idempotencyKey: first?.idempotencyKey, requirementId: first?.requirementId, expectedGrantRevision: first?.expectedGrantRevision });
    await reviewActive(host);
    expect(button(host, "Discover tools").disabled).toBe(true);
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledTimes(2);
  });

  test("a refusal after an unknown request does not settle its earlier outcome", async () => {
    const operations = remoteOperations(true);
    operations.discoverRemoteCatalog.mockRejectedValueOnce(new RemoteToolMutationError("outcome_unknown"))
      .mockRejectedValueOnce(new RemoteToolMutationError("conflict"));
    const host = mountSetup(operations);
    await reviewActive(host);
    button(host, "Discover tools").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Request result unknown"));
    button(host, "Inspect saved state").click();
    await vi.waitFor(() => expect(operations.inspectLatestRemoteCatalog).toHaveBeenCalledTimes(2));
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledTimes(1);
    await vi.waitFor(() => expect(button(host, "Retry same request").disabled).toBe(false));
    button(host, "Retry same request").click();
    await vi.waitFor(() => expect(operations.discoverRemoteCatalog).toHaveBeenCalledTimes(2));
    await vi.waitFor(() => expect(button(host, "Retry same request").disabled).toBe(false));
    expect(host.textContent).toContain("Request result unknown");
    expect(button(host, "Review catalog access").disabled).toBe(true);
    expect(operations.discoverRemoteCatalog.mock.calls[1]![0].idempotencyKey)
      .toBe(operations.discoverRemoteCatalog.mock.calls[0]![0].idempotencyKey);
  });

  test("page recovery shows durable completion without claiming live catalog availability", async () => {
    const operations = remoteOperations(true);
    operations.inspectLatestRemoteCatalog.mockResolvedValue({ sourceId: SOURCE, connectionId: CONNECTION,
      operation: catalog({ sourceId: SOURCE, connectionId: CONNECTION }, { catalogAvailable: false, acceptedCount: 3, rejectedCount: 0 }) });
    const host = mountSetup(operations);
    await reviewActive(host);
    expect(host.textContent).toContain("The previous tool discovery succeeded");
    expect(host.textContent).toContain("live contents are unavailable");
    expect(host.textContent).toContain("Signing in does not add tools to a profile");
    expect(host.textContent).toContain("3 tools discovered");
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(operations.authorizeRemoteCatalog).not.toHaveBeenCalled();
  });

  test("a confirmed empty catalog offers explicit rediscovery without claiming tools are ready", async () => {
    const operations = remoteOperations(true);
    operations.inspectLatestRemoteCatalog.mockResolvedValue({ sourceId: SOURCE, connectionId: CONNECTION,
      operation: catalog({ sourceId: SOURCE, connectionId: CONNECTION }, { acceptedCount: 0, rejectedCount: 0 }) });
    const host = mountSetup(operations);
    await reviewActive(host);
    expect(host.textContent).toContain("No usable tools were found");
    expect(host.textContent).toContain("0 tools discovered");
    expect(host.textContent).not.toContain("Tools available");
    expect(button(host, "Discover tools").disabled).toBe(false);
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("ignores a previous connection's late options and mutation response", async () => {
    const operations = remoteOperations();
    let finish: ((value: Awaited<ReturnType<RemoteToolOperations["saveRemoteClientSelection"]>>) => void) | undefined;
    operations.saveRemoteClientSelection.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const [records, setRecords] = createSignal([connection()]);
    const host = mount(() => <RemoteToolSetup source={customSource()} connections={records()} operations={operations} refreshRevision={0} />);
    await vi.waitFor(() => expect(select(host, "MCP gateway").disabled).toBe(false));
    await chooseConnectionOption(host, "MCP gateway", OPTION);
    button(host, "Next").click();
    await vi.waitFor(() => expect(operations.saveRemoteClientSelection).toHaveBeenCalledTimes(1));
    setRecords([connection({ status: "disabled", updatedAt: "2026-09-07T10:01:00Z" })]);
    finish?.({ selection: chosen({ sourceId: SOURCE, connectionId: CONNECTION }, true), duplicate: false });
    await vi.waitFor(() => expect(host.textContent).toContain("Saved connection unavailable"));
    expect(host.textContent).not.toContain("Gateway choice saved");
    expect(button(host, "Next").disabled).toBe(true);

    let resolveOptions!: (value: Awaited<ReturnType<RemoteToolOperations["listRemoteClientOptions"]>>) => void;
    const deferred = new Promise<Awaited<ReturnType<RemoteToolOperations["listRemoteClientOptions"]>>>((resolve) => { resolveOptions = resolve; });
    operations.listRemoteClientOptions.mockReturnValueOnce(deferred);
    const otherHost = mountSetup(operations, pluginSource(), [connection(), connection({ connectionId: OTHER_CONNECTION, displayName: "Second account" })]);
    await chooseConnectionOption(otherHost, "MCP connection", CONNECTION);
    await chooseConnectionOption(otherHost, "MCP connection", OTHER_CONNECTION);
    await vi.waitFor(() => expect(select(otherHost, "MCP gateway").disabled).toBe(false));
    resolveOptions({ ...clientOptions({ sourceId: "fixture.tools", connectionId: CONNECTION }), options: [{ optionId: OPTION, clientId: "old.gateway", publicName: "Old gateway", providerPluginId: "fixture.provider" }] });
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(otherHost.textContent).not.toContain("Old gateway");
  });

  test("expired allowed reviews renew only on the next explicit discovery click", async () => {
    vi.useFakeTimers();
    const operations = remoteOperations(true);
    const host = mountSetup(operations);
    await vi.advanceTimersByTimeAsync(0);
    button(host, "Next").click();
    await vi.advanceTimersByTimeAsync(0);
    expect(button(host, "Discover tools").disabled).toBe(false);
    await vi.advanceTimersByTimeAsync(61_000);
    expect(button(host, "Discover tools").disabled).toBe(false);
    expect(host.textContent).not.toContain("This review expired");
    expect(operations.reviewRemoteCatalogAccess).toHaveBeenCalledTimes(1);
    expect(operations.discoverRemoteCatalog).not.toHaveBeenCalled();
    button(host, "Discover tools").click();
    await vi.advanceTimersByTimeAsync(0);
    expect(operations.reviewRemoteCatalogAccess).toHaveBeenCalledTimes(2);
    expect(operations.discoverRemoteCatalog).toHaveBeenCalledOnce();
    expect(operations.authorizeRemoteCatalog).not.toHaveBeenCalled();
  });

});

function mount(children: () => ReturnType<typeof RemoteToolSetup>) {
  const host = document.createElement("div"); document.body.append(host);
  DISPOSERS.push(render(children, host)); return host;
}
function mountSetup(operations: RemoteToolOperations, source = customSource(), connections = [connection()]) {
  return mount(() => <RemoteToolSetup source={source} operations={operations} connections={connections} refreshRevision={0} />);
}
function button(host: HTMLElement, label: string): HTMLButtonElement {
  const found = Array.from(host.querySelectorAll("button")).find((item) => item.textContent?.trim() === label &&
    item.closest("[hidden]") === null && item.closest(".br-accordion__content:not([data-expanded])") === null);
  if (found === undefined) throw new Error(`Button not found: ${label}`); return found;
}
function select(host: HTMLElement, label: string): HTMLButtonElement {
  const found = host.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`);
  if (found === null) throw new Error(`Select not found: ${label}`); return found;
}
async function reviewActive(host: HTMLElement) {
  if (isStepVisible(host, "Connection method")) {
    await vi.waitFor(() => expect(button(host, "Next").disabled).toBe(false));
    button(host, "Next").click();
  } else {
    await vi.waitFor(() => expect(button(host, "Review catalog access").disabled).toBe(false));
    button(host, "Review catalog access").click();
  }
  await vi.waitFor(() => expect(host.querySelector('[aria-label="Catalog access review"]')).not.toBeNull());
}
function isStepVisible(host: HTMLElement, name: string) {
  return host.querySelector<HTMLElement>(`[aria-label="${name} step"]`)?.hidden === false;
}
const openDetails = openConnectionDisclosure;
function customSource(overrides: Partial<RemoteSource> = {}): RemoteSource {
  return { sourceId: SOURCE, originClass: "custom_brane", publicName: "Fixture tools", state: "active", revision: 1,
    connectionTypeId: "fixture.mcp", endpointSettingField: "endpoint", authenticationClass: "none", connectionId: CONNECTION, ownerPluginId: null, ...overrides };
}
function pluginSource(overrides: Partial<RemoteSource> = {}): RemoteSource {
  return customSource({ sourceId: "fixture.tools", originClass: "plugin_facet", revision: null, connectionId: null, ownerPluginId: "fixture.connection", state: "declared", ...overrides });
}
function connection(overrides: Partial<ConnectionRecord> = {}): ConnectionRecord {
  return { connectionId: CONNECTION, displayName: "Fixture account", connectionTypeId: "fixture.mcp", declaringPluginId: "fixture.connection",
    connectionTypeDigest: `sha256:${"a".repeat(64)}`, status: "active", settings: { endpoint: "https://tools.example.test/mcp" }, secretRefs: {},
    createdAt: "2026-09-07T10:00:00Z", updatedAt: "2026-09-07T10:00:00Z", disabledAt: null, deletedAt: null, ...overrides };
}
function oauthStatus(lifecycleState: OAuthAuthorizationStatus["lifecycleState"]): OAuthAuthorizationStatus {
  return { connectionId: CONNECTION, authorizationId: OPERATION, lifecycleState, authorizationRevision: 1,
    leaseGeneration: 1, operationId: OPERATION, operationStage: lifecycleState === "authorizing" ? "pending_callback" : "settled",
    operationDeadlineEpochMs: Date.now() + 60_000, outcome: null, disconnectPending: false, generation: 1,
    credentialRevision: 1, expiresAtEpochMs: Date.now() + 60_000, refreshAvailable: false };
}
function chosen(scope: RemoteTarget, selected: boolean): RemoteClientSelection {
  return { ...scope, selectionId: selected ? OPTION : null, revision: selected ? 1 : 0, state: selected ? "selected" : "unselected",
    clientId: selected ? "fixture.gateway" : null, providerPluginId: selected ? "fixture.provider" : null };
}
function clientOptions(scope: RemoteTarget, selected = false) {
  return { ...scope, snapshotId: SNAPSHOT, sourcePublicName: "Fixture tools", authenticationClass: "none" as const, selectionRevision: selected ? 1 : 0,
    expiresInSeconds: 60, options: [{ optionId: OPTION, clientId: "fixture.gateway", publicName: "Fixture gateway", providerPluginId: "fixture.provider" }] };
}
function catalog(scope: RemoteTarget, overrides: Partial<RemoteCatalogOperation> = {}): RemoteCatalogOperation {
  return { ...scope, operationId: OPERATION, status: "observed", dispatchStatus: "started", diagnosticCode: null,
    expiresAtEpochMs: Date.now() + 300_000, duplicate: false, catalogAvailable: true, ...overrides };
}
function remoteOperations(initiallySelected = false) {
  let selected = initiallySelected;
  let grant = initiallySelected;
  let latest: RemoteCatalogOperation | null = null;
  const operations = {
    listRemoteSources: vi.fn<RemoteToolOperations["listRemoteSources"]>().mockResolvedValue({ sources: [customSource()], limit: 50, returnedCount: 1, nextAfterSourceId: null }),
    inspectRemoteSource: vi.fn<RemoteToolOperations["inspectRemoteSource"]>().mockResolvedValue(customSource()),
    createRemoteSource: vi.fn<RemoteToolOperations["createRemoteSource"]>().mockResolvedValue({ source: customSource(), duplicate: false }),
    updateRemoteSource: vi.fn<RemoteToolOperations["updateRemoteSource"]>().mockResolvedValue({ source: customSource(), duplicate: false }),
    disableRemoteSource: vi.fn<RemoteToolOperations["disableRemoteSource"]>().mockResolvedValue({ source: customSource({ state: "disabled", revision: 2 }), duplicate: false }),
    deleteRemoteSource: vi.fn<RemoteToolOperations["deleteRemoteSource"]>().mockResolvedValue({ source: customSource({ state: "deleted", revision: 2 }), duplicate: false }),
    listRemoteClientOptions: vi.fn<RemoteToolOperations["listRemoteClientOptions"]>().mockImplementation(async (scope) => clientOptions(scope, selected)),
    inspectRemoteClientSelection: vi.fn<RemoteToolOperations["inspectRemoteClientSelection"]>().mockImplementation(async (scope) => chosen(scope, selected)),
    saveRemoteClientSelection: vi.fn<RemoteToolOperations["saveRemoteClientSelection"]>().mockImplementation(async (scope) => { selected = true; return { selection: chosen(scope, true), duplicate: false }; }),
    clearRemoteClientSelection: vi.fn<RemoteToolOperations["clearRemoteClientSelection"]>(),
    reviewRemoteCatalogAccess: vi.fn<RemoteToolOperations["reviewRemoteCatalogAccess"]>().mockImplementation(async (scope): Promise<RemoteCatalogAccess> => ({
      ...scope, requirementId: REQUIREMENT, clientId: "fixture.gateway", endpoint: "https://tools.example.test/mcp", authenticationClass: "none", selectionRevision: 1,
      grantRevision: grant ? 1 : null, grantStatus: grant ? "active" : "missing", callerPluginId: "ai.branespace.core.remote_tool_catalog_caller",
      capabilityName: "mcp.catalog.read", riskClass: "high", authorityScopeDigest: `sha256:${"a".repeat(64)}`, providerId: "fixture.catalog", providerPluginId: "fixture.provider",
      networkPolicyClass: "public_only", dataEgressClass: "catalog_only", expiresInSeconds: 60,
    })),
    authorizeRemoteCatalog: vi.fn<RemoteToolOperations["authorizeRemoteCatalog"]>().mockImplementation(async (scope) => { grant = true; return { ...scope, action: "authorize", duplicate: false }; }),
    revokeRemoteCatalog: vi.fn<RemoteToolOperations["revokeRemoteCatalog"]>(),
    discoverRemoteCatalog: vi.fn<RemoteToolOperations["discoverRemoteCatalog"]>().mockImplementation(async (scope) => { latest = catalog(scope); return latest; }),
    inspectLatestRemoteCatalog: vi.fn<RemoteToolOperations["inspectLatestRemoteCatalog"]>().mockImplementation(async (scope) => ({ ...scope, operation: latest })),
    inspectRemoteCatalogOperation: vi.fn<RemoteToolOperations["inspectRemoteCatalogOperation"]>(),
  };
  return { ...operations, ...createRemoteCatalogLoading(operations) };
}
