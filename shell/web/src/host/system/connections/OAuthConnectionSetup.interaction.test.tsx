import { chooseConnectionOption, openConnectionDisclosure } from "./connectionTestControls";
import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { OAuthAuthorizationStatus, OAuthClientSetupView, OAuthConnectionOperations, OAuthReview, OAuthSetupView } from "../../../contracts/connections/oauthConnections";
import { OAuthConnectionSetup } from "./OAuthConnectionSetup";
import { OAuthApprovalContent } from "./OAuthApprovalContent";
import { createOAuthConnectionOperations } from "../../../bridge/connections/oauthConnectionClient";
import { postJson } from "../../../bridge/transport/apiClient";
import type { TrustedRouteClient } from "../../../bridge/transport/trustedRouteClient";
import type { WebShellPresenterSessionMetadata } from "../../../contracts/governance/authority/shellAuthority";

const CONNECTION = `conn_${"a".repeat(32)}`;
const OTHER = `conn_${"b".repeat(32)}`;
const dispose: (() => void)[] = [];
afterEach(() => { dispose.splice(0).forEach((finish) => finish()); document.body.replaceChildren(); vi.useRealTimers(); });

function status(connectionId = CONNECTION): OAuthAuthorizationStatus {
  return {
    connectionId, authorizationId: null, lifecycleState: "absent", authorizationRevision: 0,
    leaseGeneration: 0, operationId: null, operationStage: null, operationDeadlineEpochMs: null,
    outcome: null, disconnectPending: false, generation: null, credentialRevision: null,
    expiresAtEpochMs: null, refreshAvailable: false,
  };
}

function host() { const element = document.createElement("div"); document.body.append(element); return element; }

function view(step: OAuthSetupView["step"], phase: OAuthReview["phase"] = "metadata_discovery"): OAuthSetupView {
  const id = "11111111-1111-4111-8111-111111111111";
  return {
    connectionId: CONNECTION, requestId: step === "idle" || step === "registration_required" ? null : id, step,
    options: step === "options" ? { expiresAtEpochMs: Date.now() + 60_000,
      items: [{ optionId: id, adapterId: "standard.metadata" }] } : null,
    review: step === "review" ? {
      phase, approval_id: id, operation_id: id, authorization_id: id, challenge_id: id,
      approval_record_digest: "sha256:" + "a".repeat(64), trusted_rendering_digest: "sha256:" + "a".repeat(64),
      options_snapshot_id: id, options_snapshot_digest: "sha256:" + "b".repeat(64),
      presenter_session_id: id, nonce: "c".repeat(64), issued_at_epoch_ms: Date.now() - 100,
      expires_at_epoch_ms: Date.now() + 60_000, fingerprint: "a".repeat(16),
      rendering_schema_id: "connection.authorization.oauth.ceremony_terminal.v1",
      display_text: phase === "metadata_discovery" ? "Review exact metadata recipients." : "Review issuer, scopes and callback.",
    } : null,
  };
}

function button(element: HTMLElement, text: string): HTMLButtonElement {
  const found = Array.from(element.querySelectorAll("button")).find((item) => item.textContent === text &&
    item.closest(".br-accordion__content:not([data-expanded])") === null);
  if (found === undefined) throw new Error("Missing action: " + text);
  return found;
}

describe("OAuth sign-in status", () => {
  test("a scope mismatch offers explicit provider permission choice and then a fresh sign-in", async () => {
    const id = "11111111-1111-4111-8111-111111111111";
    const failed: OAuthAuthorizationStatus = { ...status(), lifecycleState: "action_required",
      authorizationId: id, operationId: id, operationStage: "settled", outcome: "action_required",
      diagnosticCode: "scope_changed" };
    let saved = view("idle");
    const client: OAuthClientSetupView = {
      operation_id: id, record_digest: "sha256:" + "a".repeat(64), rendering_digest: "sha256:" + "b".repeat(64),
      state: "client_configuration", display_text: "Review sign-in permissions.",
      presenter_session_id: id, host_generation_id: id, nonce: "c".repeat(64), reason: null,
      issued_at_epoch_ms: Date.now() - 100, expires_at_epoch_ms: Date.now() + 60_000,
      configuration: { issuer: "https://issuer.example", issuers: [], methods: ["metadata_document"],
        metadata_uri: "https://branespace.ai/oauth/client-metadata.json", scopes: ["account:read", "user:read"] },
    };
    const prepare = vi.fn().mockImplementation(async () => saved = { ...view("client_setup"), clientSetup: client });
    const select = vi.fn().mockImplementation(async () => saved = { ...view("client_setup"),
      clientSetup: { ...client, state: "registration_review", record_digest: "sha256:" + "d".repeat(64) } });
    const decide = vi.fn().mockImplementation(async () => saved = { ...view("client_setup"),
      clientSetup: { ...client, state: "ready", record_digest: "sha256:" + "e".repeat(64) } });
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture.source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(failed),
        inspectOAuthSetup: vi.fn().mockImplementation(async () => saved), prepareOAuthSetup: prepare,
        selectOAuthSetup: select, decideOAuthSetup: decide }} refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Change sign-in permissions").disabled).toBe(false));
    expect(element.textContent).toContain("Branespace has not accepted this sign-in");
    expect(prepare).not.toHaveBeenCalled();
    button(element, "Change sign-in permissions").click();
    await vi.waitFor(() => expect(button(element, "Review client setup").disabled).toBe(false));
    expect(prepare.mock.calls[0][0].configureClient).toBe(true);
    expect(element.querySelector<HTMLInputElement>('[aria-label="Requested OAuth scopes"]')?.value).toBe("account:read user:read");
    await chooseConnectionOption(element, "Sign-in permissions", "provider");
    expect(element.querySelector('[aria-label="Requested OAuth scopes"]')).toBeNull();
    expect(select).not.toHaveBeenCalled();
    button(element, "Review client setup").click();
    await vi.waitFor(() => expect(button(element, "Confirm client setup").disabled).toBe(false));
    expect(select.mock.calls[0][0].clientSetupInput.scopes).toEqual([]);
    expect(decide).not.toHaveBeenCalled();
    button(element, "Confirm client setup").click();
    await vi.waitFor(() => expect(button(element, "Continue to sign-in").disabled).toBe(false));
    expect(prepare).toHaveBeenCalledTimes(1);
    button(element, "Continue to sign-in").click();
    await vi.waitFor(() => expect(prepare).toHaveBeenCalledTimes(2));
    expect(prepare.mock.calls[1][0].configureClient).toBeUndefined();
  });

  test("a required reauthorization exposes explicit sign-in without changing the saved ready status", async () => {
    const ready: OAuthAuthorizationStatus = { ...status(), lifecycleState: "ready", generation: 1,
      authorizationId: "11111111-1111-4111-8111-111111111111", expiresAtEpochMs: Date.now() + 60_000 };
    const inspect = vi.fn().mockResolvedValue(ready);
    const prepare = vi.fn().mockResolvedValue(view("options"));
    const changed = vi.fn();
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture-source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: inspect, prepareOAuthSetup: prepare }}
      reauthorizationRequired refreshRevision={0} nowEpochMs={Date.now()} onStatusChange={changed} />, element));
    await vi.waitFor(() => expect(button(element, "Sign in again").disabled).toBe(false));
    expect(element.textContent).toContain("Sign-in needs review");
    expect(changed).toHaveBeenLastCalledWith(ready);
    expect(prepare).not.toHaveBeenCalled();
    button(element, "Sign in again").click();
    await vi.waitFor(() => expect(prepare).toHaveBeenCalledOnce());
    expect(prepare).toHaveBeenCalledWith(expect.objectContaining({ connectionId: CONNECTION,
      sourceId: "fixture-source", expectedSourceRevision: 1, replaceExisting: true }));
  });

  test("signing in again reviews current client metadata through the serialized bridge without automatic approval", async () => {
    const id = "11111111-1111-4111-8111-111111111111";
    const sourceId = "22222222-2222-4222-8222-222222222222";
    const now = Date.now();
    const ready: OAuthAuthorizationStatus = { ...status(), authorizationId: id, lifecycleState: "ready",
      authorizationRevision: 7, leaseGeneration: 3, generation: 1, credentialRevision: 1,
      expiresAtEpochMs: now + 60_000 };
    const metadataReview = {
      schema_version: 1, connection_id: CONNECTION, request_id: id, step: "client_setup",
      options: null, review: null, registrations: null,
      client_setup: {
        operation_id: id, record_digest: "sha256:" + "a".repeat(64), rendering_digest: "sha256:" + "b".repeat(64),
        state: "metadata_review", display_text: "Review the current server's public sign-in metadata.",
        configuration: { issuers: [], issuer: null, methods: [],
          metadata_uri: "https://branespace.ai/oauth/client-metadata.json", scopes: [] },
        presenter_session_id: id, host_generation_id: id, nonce: "c".repeat(64),
        issued_at_epoch_ms: now, expires_at_epoch_ms: now + 60_000, reason: null,
      },
    };
    const prefix = `http://127.0.0.1:8765/api/v1/connections/${CONNECTION}/oauth`;
    const fetchImpl = vi.fn<typeof fetch>().mockImplementation(async (url) => {
      if (url !== `${prefix}/inspect` && url !== `${prefix}/prepare`) throw new Error("Unexpected OAuth action.");
      return new Response(JSON.stringify(url === `${prefix}/prepare` ? metadataReview : {
        schema_version: 1, connection_id: CONNECTION, request_id: null, step: "idle",
        options: null, review: null, registrations: null, client_setup: null,
      }), { status: 200, headers: { "Content-Type": "application/json" } });
    });
    const sign = vi.fn();
    const bridge = createOAuthConnectionOperations({
      post: (path, options) => postJson(path, { ...options, apiBase: "http://127.0.0.1:8765", fetchImpl }),
    } as TrustedRouteClient, {
      current: () => ({ metadata: { presenterSessionId: id } as WebShellPresenterSessionMetadata, generation: id }), sign,
    });
    const inspect = vi.fn().mockResolvedValue(ready);
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId={sourceId} sourceRevision={4}
      operations={{ ...bridge, inspectOAuthAuthorization: inspect }} reauthorizationRequired
      refreshRevision={0} nowEpochMs={now} />, element));
    await vi.waitFor(() => expect(button(element, "Sign in again").disabled).toBe(false));
    expect(fetchImpl).toHaveBeenCalledOnce();
    button(element, "Sign in again").click();
    await vi.waitFor(() => expect(button(element, "Read sign-in settings").disabled).toBe(false));
    expect(element.textContent).toContain("Find this server’s sign-in settings");
    expect(element.textContent).toContain(metadataReview.client_setup.display_text);
    expect(element.textContent).toContain("Sign-in needs review");
    expect(element.textContent).not.toContain("This step could not be confirmed");
    expect(fetchImpl.mock.calls.map(([url]) => url)).toEqual([`${prefix}/inspect`, `${prefix}/prepare`]);
    expect(JSON.parse(String(fetchImpl.mock.calls[1][1]?.body))).toEqual({
      presenter: { presenter_session_id: id, host_generation_id: id }, source_id: sourceId,
      expected_source_revision: 4, consumer_class: "remote_mcp", replace_existing: true,
    });
    expect(inspect).toHaveBeenCalledTimes(2);
    expect(sign).not.toHaveBeenCalled();
    expect(() => button(element, "Open sign-in page")).toThrow();
  });

  test("a lost status read times out and can be inspected again without starting sign-in", async () => {
    vi.useFakeTimers();
    const inspect = vi.fn().mockReturnValueOnce(new Promise(() => {})).mockResolvedValue(status());
    const prepare = vi.fn();
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture-source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: inspect, prepareOAuthSetup: prepare }}
      refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.advanceTimersByTimeAsync(8_000);
    expect(inspect.mock.calls[0][0].signal.aborted).toBe(true);
    expect(element.textContent).toContain("Sign-in status is unavailable");
    expect(button(element, "Refresh sign-in status").disabled).toBe(false);
    button(element, "Refresh sign-in status").click();
    await vi.advanceTimersByTimeAsync(0);
    expect(button(element, "Connect").disabled).toBe(false);
    expect(prepare).not.toHaveBeenCalled();
  });

  test("a lost setup command becomes uncertain and ignores its late response without replay", async () => {
    vi.useFakeTimers();
    let finish!: (value: OAuthSetupView) => void;
    const prepare = vi.fn<OAuthConnectionOperations["prepareOAuthSetup"]>(() => new Promise<OAuthSetupView>(resolve => { finish = resolve; }));
    const inspect = vi.fn().mockResolvedValue(status());
    const inspectSetup = vi.fn().mockResolvedValue(view("idle"));
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture-source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: inspect, inspectOAuthSetup: inspectSetup, prepareOAuthSetup: prepare }}
      refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.advanceTimersByTimeAsync(0);
    button(element, "Connect").click();
    await vi.advanceTimersByTimeAsync(120_000);
    expect(prepare.mock.calls[0]![0].signal?.aborted).toBe(true);
    expect(element.textContent).toContain("This step could not be confirmed");
    expect(button(element, "Connect").disabled).toBe(true);
    expect(button(element, "Refresh sign-in status").disabled).toBe(false);
    finish(view("options"));
    await vi.advanceTimersByTimeAsync(0);
    expect(element.textContent).not.toContain("Review connection");
    expect(prepare).toHaveBeenCalledTimes(1);
    button(element, "Refresh sign-in status").click();
    await vi.advanceTimersByTimeAsync(0);
    expect(button(element, "Connect").disabled).toBe(false);
    expect(prepare).toHaveBeenCalledTimes(1);
  });

  test("a lost saved-review read retains canonical status and offers a current inspection", async () => {
    vi.useFakeTimers();
    const inspectSetup = vi.fn().mockReturnValue(new Promise(() => {}));
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture-source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(status()), inspectOAuthSetup: inspectSetup }}
      refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.advanceTimersByTimeAsync(8_000);
    expect(inspectSetup.mock.calls[0][0].signal.aborted).toBe(true);
    expect(element.textContent).toContain("Not signed in");
    expect(element.textContent).toContain("saved review is unavailable");
    expect(button(element, "Refresh sign-in status").disabled).toBe(false);
  });

  test("a lost disconnect response does not claim revocation or keep the recovery action busy", async () => {
    vi.useFakeTimers();
    const ready: OAuthAuthorizationStatus = { ...status(), authorizationId: "11111111-1111-4111-8111-111111111111",
      lifecycleState: "ready", expiresAtEpochMs: Date.now() + 300_000 };
    const disconnect = vi.fn<OAuthConnectionOperations["disconnectOAuth"]>(() => new Promise(() => {}));
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture-source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(ready), disconnectOAuth: disconnect }}
      refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.advanceTimersByTimeAsync(0);
    openConnectionDisclosure(element, "Sign-in options");
    button(element, "Disconnect").click();
    await vi.advanceTimersByTimeAsync(120_000);
    expect(disconnect.mock.calls[0]![0].signal?.aborted).toBe(true);
    expect(element.textContent).toContain("This action could not be confirmed");
    expect(element.textContent).not.toContain("Disconnected");
    expect(button(element, "Disconnect").disabled).toBe(true);
    expect(button(element, "Refresh sign-in status").disabled).toBe(false);
    expect(disconnect).toHaveBeenCalledTimes(1);
  });

  test("shows progress on the clicked action and clears it after success or failure", async () => {
    let finishPrepare!: (value: OAuthSetupView) => void;
    let failSelect!: (error: Error) => void;
    const prepare = vi.fn(() => new Promise<OAuthSetupView>(resolve => { finishPrepare = resolve; }));
    const select = vi.fn(() => new Promise<OAuthSetupView>((_, reject) => { failSelect = reject; }));
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture-source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(status()), prepareOAuthSetup: prepare, selectOAuthSetup: select }}
      refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Connect").disabled).toBe(false));
    const connect = button(element, "Connect");
    connect.click(); connect.click();
    expect(prepare).toHaveBeenCalledTimes(1);
    expect(connect.getAttribute("aria-busy")).toBe("true");
    expect(connect.querySelector<HTMLElement>(".ui-async-button__spinner")?.hidden).toBe(false);
    expect(element.querySelectorAll('button[aria-busy="true"]')).toHaveLength(1);
    finishPrepare(view("options"));
    await vi.waitFor(() => expect(button(element, "Review connection").disabled).toBe(false));
    expect(element.querySelectorAll('button[aria-busy="true"]')).toHaveLength(0);
    const checkbox = element.querySelector<HTMLInputElement>('input[type="checkbox"]')!;
    expect(checkbox.labels?.[0].textContent).toBe("Allow automatic credential refresh after sign-in");
    checkbox.click();
    const review = button(element, "Review connection");
    review.click();
    expect(select).toHaveBeenCalledWith(expect.objectContaining({ allowRefresh: true }));
    expect(review.getAttribute("aria-busy")).toBe("true");
    failSelect(new Error("Fixture request failed"));
    await vi.waitFor(() => expect(element.textContent).toContain("This step could not be confirmed"));
    await vi.waitFor(() => expect(review.getAttribute("aria-busy")).toBe("false"));
    expect(review.querySelector<HTMLElement>(".ui-async-button__spinner")?.hidden).toBe(true);
  });

  test("a background focus read does not swallow the user's sign-in action", async () => {
    let finishRead!: (value: OAuthAuthorizationStatus) => void;
    const inspect = vi.fn().mockResolvedValue(status());
    const prepare = vi.fn().mockResolvedValue(view("options"));
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture-source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: inspect, prepareOAuthSetup: prepare }}
      refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Connect").disabled).toBe(false));
    inspect.mockImplementationOnce(() => new Promise<OAuthAuthorizationStatus>((resolve) => { finishRead = resolve; }));
    window.dispatchEvent(new Event("focus"));
    const backgroundSignal = inspect.mock.calls[1][0].signal;
    expect(button(element, "Connect").disabled).toBe(false);
    button(element, "Connect").click();
    await vi.waitFor(() => expect(prepare).toHaveBeenCalledTimes(1));
    expect(backgroundSignal.aborted).toBe(true);
    finishRead({ ...status(), lifecycleState: "disconnected" });
    await vi.waitFor(() => expect(button(element, "Review connection").disabled).toBe(false));
    expect(element.textContent).not.toContain("Disconnected");
  });

  test("an unrecovered sign-in offers one explicit restart without replaying the old exchange", async () => {
    const unknown = { ...status(), lifecycleState: "outcome_unknown" as const,
      authorizationId: "11111111-1111-4111-8111-111111111111", operationId: "22222222-2222-4222-8222-222222222222" };
    const inspect = vi.fn().mockResolvedValue(unknown), recover = vi.fn().mockResolvedValue(unknown);
    const prepare = vi.fn().mockResolvedValue(view("options")), decide = vi.fn(), disconnect = vi.fn();
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture-source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: inspect, inspectOAuthSetup: vi.fn().mockResolvedValue(view("idle")),
        reconcileOAuth: recover, prepareOAuthSetup: prepare, decideOAuthSetup: decide, disconnectOAuth: disconnect }}
      refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Check sign-in result").disabled).toBe(false));
    expect(element.textContent).toContain("could not confirm the local sign-in");
    expect(() => button(element, "Sign in again")).toThrow();
    expect(() => button(element, "Disconnect")).toThrow();
    expect(() => button(element, "Refresh sign-in status")).toThrow();
    button(element, "Check sign-in result").click();
    await vi.waitFor(() => expect(button(element, "Sign in again").disabled).toBe(false));
    expect(element.textContent).toContain("No completed sign-in was recovered");
    expect(recover).toHaveBeenCalledWith(expect.objectContaining({ operationId: unknown.operationId }));
    expect(prepare).not.toHaveBeenCalled(); expect(decide).not.toHaveBeenCalled();
    window.dispatchEvent(new Event("focus"));
    await vi.waitFor(() => expect(inspect).toHaveBeenCalledTimes(3));
    await vi.waitFor(() => expect(button(element, "Sign in again").disabled).toBe(false));
    expect(recover).toHaveBeenCalledTimes(1);
    button(element, "Sign in again").click();
    await vi.waitFor(() => expect(prepare).toHaveBeenCalledTimes(1));
    expect(prepare.mock.calls[0][0].replaceExisting).toBe(true);
    expect(decide).not.toHaveBeenCalled(); expect(disconnect).not.toHaveBeenCalled();
    await vi.waitFor(() => expect(button(element, "Review connection").disabled).toBe(false));
    inspect.mockResolvedValue({ ...unknown, operationId: "33333333-3333-4333-8333-333333333333" });
    window.dispatchEvent(new Event("focus"));
    await vi.waitFor(() => expect(button(element, "Check sign-in result").disabled).toBe(false));
    expect(element.textContent).not.toContain("No completed sign-in was recovered");
    expect(() => button(element, "Sign in again")).toThrow();
  });

  test("expired sign-in offers the next action outside advanced options", async () => {
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture-source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue({ ...status(), lifecycleState: "ready", expiresAtEpochMs: Date.now() - 1 }),
        prepareOAuthSetup: vi.fn() }} refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Sign in again").disabled).toBe(false));
    expect(element.textContent).toContain("Sign-in expired");
  });

  test("shows readable service permissions while retaining the exact signed review in details", () => {
    const review = view("review", "browser_ceremony").review!;
    const document = { schema_id: review.rendering_schema_id, schema_version: 1,
      review: { approval_id: review.approval_id, operation_id: review.operation_id, phase: review.phase },
      connection_name: "My service", operation_kind: "reauthorize", requested_scopes: [], allow_refresh: false,
      registration_record: { issuer: "https://issuer.example", protected_resource: "https://resource.example/mcp",
        client_id: "registered-client", callback_uri: "http://127.0.0.1:8774/api/v1/oauth/callback" },
      network_binding: { endpoints: { authorization_endpoint: { uri: "https://issuer.example/authorize" }, token_endpoint: { uri: "https://issuer.example/token" } } },
    };
    const exact = { ...review, display_text: "Review this connection.\n\n" + JSON.stringify(document, null, 2) + "\n\nType CONNECT in the terminal." };
    const element = host();
    dispose.push(render(() => <OAuthApprovalContent review={exact} />, element));
    expect(element.querySelector("table")?.textContent).toContain("https://issuer.example/authorize");
    expect(element.querySelector("table")?.textContent).toContain("Choose permissions on the service’s sign-in page.");
    expect(element.querySelector("table")?.textContent).toContain("Automatic refreshOff");
    expect(element.querySelector(".br-accordion__trigger")?.getAttribute("aria-expanded")).toBe("false");
    expect(element.querySelector(".br-accordion__content pre")?.textContent).toBe(exact.display_text);
    expect(element.textContent).toContain("replaces the previous sign-in");
  });
  test("presents registration reviews and requires account sign-in after registering", async () => {
    const id = "11111111-1111-4111-8111-111111111111";
    const setup = (state: OAuthClientSetupView["state"]): OAuthSetupView => ({ ...view("client_setup"), clientSetup: {
      operation_id: id, state, record_digest: "sha256:" + "a".repeat(64), display_text: "Exact public registration recipient.",
      rendering_digest: "sha256:" + "b".repeat(64), presenter_session_id: id, host_generation_id: id, nonce: "c".repeat(64),
      issued_at_epoch_ms: Date.now() - 100, expires_at_epoch_ms: Date.now() + 60000, reason: null,
    } });
    let saved = view("idle");
    const prepare = vi.fn().mockImplementation(async () => saved = setup("metadata_review"));
    const decide = vi.fn().mockImplementation(async () => saved = setup(saved.clientSetup?.state === "metadata_review" ? "registration_review" : "ready"));
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture.source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(status()), inspectOAuthSetup: vi.fn().mockImplementation(async () => saved),
        prepareOAuthSetup: prepare, decideOAuthSetup: decide }} refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Connect").disabled).toBe(false));
    button(element, "Connect").click();
    await vi.waitFor(() => expect(button(element, "Read sign-in settings").disabled).toBe(false));
    expect(decide).not.toHaveBeenCalled();
    button(element, "Read sign-in settings").click();
    await vi.waitFor(() => expect(button(element, "Confirm client setup").disabled).toBe(false));
    expect(decide.mock.calls[0][0].review.state).toBe("metadata_review");
    button(element, "Confirm client setup").click();
    await vi.waitFor(() => expect(button(element, "Continue to sign-in").disabled).toBe(false));
    expect(decide.mock.calls[1][0].review.state).toBe("registration_review");
    expect(element.textContent).toContain("Not signed in");
    expect(prepare).toHaveBeenCalledTimes(1);
  });
  test("explains a missing client registration without offering an empty choice or implying sign-in succeeded", async () => {
    const prepare = vi.fn().mockResolvedValue(view("registration_required")), select = vi.fn();
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture.source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(status()), inspectOAuthSetup: vi.fn().mockResolvedValue(view("idle")), prepareOAuthSetup: prepare, selectOAuthSetup: select }}
      refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Connect").disabled).toBe(false));
    button(element, "Connect").click();
    await vi.waitFor(() => expect(element.textContent).toContain("Sign-in cannot start yet"));
    expect(element.querySelector('button[aria-label="OAuth client registration"]')).toBeNull();
    expect(prepare).toHaveBeenCalledTimes(1); expect(select).not.toHaveBeenCalled();
    expect(element.textContent).toContain("Not signed in");
    expect(button(element, "Check registration again").disabled).toBe(false);
  });

  test("requires an explicit client choice for a plugin source before presenting adapter options", async () => {
    const id = "22222222-2222-4222-8222-222222222222";
    let saved = view("idle");
    const registration: OAuthSetupView = {
      ...view("registration"), registrationOptions: {
        expiresAtEpochMs: Date.now() + 60_000, items: [{
          optionId: id, registrationId: id, clientId: "public-plugin-client",
          issuer: "https://issuer.example", protectedResource: "https://resource.example",
        }],
      },
    };
    const prepare = vi.fn().mockImplementation(async () => { saved = registration; return saved; });
    const select = vi.fn().mockImplementation(async () => { saved = view("options"); return saved; });
    const operations = {
      inspectOAuthAuthorization: vi.fn().mockResolvedValue(status()),
      inspectOAuthSetup: vi.fn().mockImplementation(async () => saved),
      prepareOAuthSetup: prepare, selectOAuthSetup: select,
    };
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION}
      sourceId="fixture.plugin.source" sourceRevision={null} operations={operations}
      refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Connect").disabled).toBe(false));
    button(element, "Connect").click();
    await vi.waitFor(() => expect(button(element, "Use this client").disabled).toBe(true));
    expect(prepare.mock.calls[0][0].expectedSourceRevision).toBeNull();
    expect(select).not.toHaveBeenCalled();
    expect(element.querySelector('[aria-label="OAuth client registration"]')?.textContent).toContain("Choose a client");
    await chooseConnectionOption(element, "OAuth client registration", id);
    button(element, "Use this client").click();
    await vi.waitFor(() => expect(button(element, "Review connection").disabled).toBe(false));
    expect(select).toHaveBeenCalledTimes(1);
    expect(select.mock.calls[0][0]).toMatchObject({ optionId: id, allowRefresh: false });
    expect(element.querySelector("iframe")).toBeNull();
  });

  test("requires both separate human decisions and never repeats a decision after an uncertain reply", async () => {
    let saved = view("idle");
    const prepare = vi.fn().mockImplementation(async () => { saved = view("options"); return saved; });
    const select = vi.fn().mockImplementation(async () => { saved = view("review"); return saved; });
    const decide = vi.fn().mockImplementation(async () => {
      saved = view("review", "browser_ceremony");
      throw new Error("Lost response after the first approved step");
    });
    const element = host();
    const operations = {
      inspectOAuthAuthorization: vi.fn().mockResolvedValue(status()),
      inspectOAuthSetup: vi.fn().mockImplementation(async () => saved),
      prepareOAuthSetup: prepare, selectOAuthSetup: select, decideOAuthSetup: decide,
    };
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture-source" sourceRevision={1}
      operations={operations} refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Connect").disabled).toBe(false));
    expect(prepare).not.toHaveBeenCalled();
    button(element, "Connect").click();
    await vi.waitFor(() => expect(button(element, "Review connection").disabled).toBe(false));
    expect(select).not.toHaveBeenCalled(); expect(decide).not.toHaveBeenCalled();
    button(element, "Review connection").click();
    await vi.waitFor(() => expect(button(element, "Allow metadata lookup").disabled).toBe(false));
    expect(element.querySelector("pre")?.textContent).toBe("Review exact metadata recipients.");
    expect(decide).not.toHaveBeenCalled();
    button(element, "Allow metadata lookup").click();
    await vi.waitFor(() => expect(element.textContent).toContain("could not be confirmed"));
    expect(decide).toHaveBeenCalledTimes(1);
    expect(button(element, "Allow metadata lookup").disabled).toBe(true);
    button(element, "Refresh sign-in status").click();
    await vi.waitFor(() => expect(button(element, "Open sign-in page").disabled).toBe(false));
    expect(decide).toHaveBeenCalledTimes(1);
    decide.mockImplementation(async () => { saved = view("idle"); return saved; });
    button(element, "Open sign-in page").click();
    await vi.waitFor(() => expect(decide).toHaveBeenCalledTimes(2));
    expect(decide.mock.calls[0][0].review.phase).toBe("metadata_discovery");
    expect(decide.mock.calls[1][0].review.phase).toBe("browser_ceremony");
    expect(element.querySelector("iframe")).toBeNull();
  });

  test("disconnects only the displayed authorization revision and lease", async () => {
    const id = "11111111-1111-4111-8111-111111111111";
    const current = { ...status(), authorizationId: id, lifecycleState: "ready" as const,
      authorizationRevision: 8, leaseGeneration: 4, generation: 1, credentialRevision: 1,
      expiresAtEpochMs: Date.now() + 60_000 };
    const disconnect = vi.fn().mockResolvedValue({ ...current, lifecycleState: "disconnected" });
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION}
      operations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(current), disconnectOAuth: disconnect }}
      refreshRevision={0} nowEpochMs={Date.now()} />, element));
    openConnectionDisclosure(element, "Sign-in options");
    await vi.waitFor(() => expect(button(element, "Disconnect").disabled).toBe(false));
    expect(disconnect).not.toHaveBeenCalled();
    button(element, "Disconnect").click();
    await vi.waitFor(() => expect(disconnect).toHaveBeenCalledTimes(1));
    expect(disconnect.mock.calls[0][0]).toMatchObject({
      connectionId: CONNECTION, authorizationId: id, expectedAuthorizationRevision: 8, expectedLeaseGeneration: 4,
    });
  });
  test("reconstructs a pending sign-in from a status read without starting another action", async () => {
    const inspect = vi.fn().mockResolvedValue({ ...status(), lifecycleState: "authorizing",
      operationStage: "pending_callback", operationDeadlineEpochMs: Date.now() + 60000 });
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION}
      operations={{ inspectOAuthAuthorization: inspect }} refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(element.textContent).toContain("Finish signing in in the browser"));
    expect(inspect).toHaveBeenCalledTimes(1);
    expect(element.querySelector("iframe")).toBeNull();
  });

  test("keeps canonical status visible when the previous presenter review is unavailable", async () => {
    const inspectSetup = vi.fn().mockRejectedValue(new Error("Presenter changed"));
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture-source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(status()), inspectOAuthSetup: inspectSetup }}
      refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(element.textContent).toContain("saved review is unavailable"));
    expect(element.textContent).toContain("Not signed in");
    expect(element.textContent).not.toContain("Sign-in status unavailable");
    inspectSetup.mockResolvedValue(view("idle"));
    button(element, "Refresh sign-in status").click();
    await vi.waitFor(() => expect(element.textContent).not.toContain("saved review is unavailable"));
  });

  test("an unavailable review never blocks explicit recovery of the saved operation", async () => {
    const current = { ...status(), lifecycleState: "outcome_unknown" as const,
      operationId: "11111111-1111-4111-8111-111111111111", operationStage: "settled" as const,
      operationDeadlineEpochMs: Date.now() - 1_000 };
    const reconcile = vi.fn().mockResolvedValue(current);
    const prepare = vi.fn();
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture-source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(current),
        inspectOAuthSetup: vi.fn().mockRejectedValue(new Error("Presenter unavailable")),
        reconcileOAuth: reconcile, prepareOAuthSetup: prepare }}
      refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(element.textContent).toContain("saved review is unavailable"));
    expect(button(element, "Check sign-in result").disabled).toBe(false);
    button(element, "Check sign-in result").click();
    await vi.waitFor(() => expect(element.textContent).toContain("No completed sign-in was recovered"));
    expect(reconcile).toHaveBeenCalledTimes(1);
    expect(reconcile).toHaveBeenCalledWith(expect.objectContaining({
      connectionId: CONNECTION, operationId: current.operationId,
    }));
    await vi.waitFor(() => expect(button(element, "Sign in again").disabled).toBe(false));
    expect(prepare).not.toHaveBeenCalled();
  });

  test("ignores a late response from a previously selected connection", async () => {
    let complete!: (value: OAuthAuthorizationStatus) => void;
    const inspect = vi.fn().mockImplementation(({ connectionId }) => connectionId === CONNECTION
      ? new Promise<OAuthAuthorizationStatus>((resolve) => { complete = resolve; })
      : Promise.resolve({ ...status(OTHER), lifecycleState: "disconnected" }));
    const [connection, select] = createSignal(CONNECTION);
    const changed = vi.fn();
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={connection()}
      operations={{ inspectOAuthAuthorization: inspect }} refreshRevision={0} nowEpochMs={Date.now()} onStatusChange={changed} />, element));
    await vi.waitFor(() => expect(inspect).toHaveBeenCalledTimes(1));
    select(OTHER);
    await vi.waitFor(() => expect(element.textContent).toContain("Disconnected"));
    complete(status());
    await Promise.resolve();
    expect(element.textContent).not.toContain("Not signed in");
    expect(changed.mock.calls.at(-1)?.[0].connectionId).toBe(OTHER);
  });

  test("stops automatic reads at the saved deadline and offers an explicit refresh", async () => {
    vi.useFakeTimers();
    const inspect = vi.fn().mockResolvedValue({ ...status(), lifecycleState: "authorizing",
      operationStage: "pending_callback", operationDeadlineEpochMs: Date.now() - 1 });
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION}
      operations={{ inspectOAuthAuthorization: inspect }} refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.advanceTimersByTimeAsync(10000);
    expect(inspect).toHaveBeenCalledTimes(1);
    expect(element.textContent).toContain("Sign-in needs recovery");
    openConnectionDisclosure(element, "Sign-in options");
    button(element, "Refresh sign-in status").click();
    await Promise.resolve();
    expect(inspect).toHaveBeenCalledTimes(2);
  });
});
