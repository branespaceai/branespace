import { chooseConnectionOption } from "../../../../test-support/connectionControls";
import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { OAuthAuthorizationStatus, OAuthClientSetupView, OAuthConnectionOperations, OAuthReview, OAuthSetupView } from "../../../contracts/connections/oauthConnections";
import { OAuthConnectionSetup } from "./OAuthConnectionSetup";
import { OAuthApprovalContent, OAuthClientReviewContent } from "./OAuthApprovalContent";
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
  const found = Array.from(element.querySelectorAll("button")).find((item) => (item.getAttribute("aria-label") ?? item.textContent) === text &&
    item.closest(".br-accordion__content:not([data-expanded])") === null);
  if (found === undefined) throw new Error("Missing action: " + text);
  return found;
}

describe("OAuth sign-in status", () => {
  test("reloading after opening sign-in allows a new review and an explicit refresh choice", async () => {
    const current: OAuthAuthorizationStatus = { ...status(), lifecycleState: "outcome_unknown",
      operationId: "11111111-1111-4111-8111-111111111111", operationStage: "settled" };
    let saved = view("idle");
    const prepare = vi.fn().mockImplementation(async () => saved = view("options"));
    const select = vi.fn().mockImplementation(async () => saved = view("review"));
    const decide = vi.fn();
    const recover = vi.fn().mockResolvedValue(current);
    const operations: Partial<OAuthConnectionOperations> = {
      inspectOAuthAuthorization: vi.fn().mockResolvedValue(current),
      inspectOAuthSetup: vi.fn().mockImplementation(async () => saved),
      prepareOAuthSetup: prepare, selectOAuthSetup: select, decideOAuthSetup: decide,
      reconcileOAuth: recover,
    };
    const element = host();
    const mount = () => render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture-source" sourceRevision={1}
      operations={operations} refreshRevision={0} nowEpochMs={Date.now()} />, element);
    let unmount = mount();
    dispose.push(() => unmount());
    await vi.waitFor(() => expect(button(element, "Check sign-in result").disabled).toBe(false));
    button(element, "Check sign-in result").click();
    await vi.waitFor(() => expect(button(element, "Sign in again").disabled).toBe(false));
    button(element, "Sign in again").click();
    await vi.waitFor(() => expect(button(element, "Review connection").disabled).toBe(false));
    expect(element.querySelector<HTMLInputElement>('input[type="checkbox"]')!.checked).toBe(true);
    // A new page has no inherited review, options or consent from its predecessor.
    unmount();
    saved = view("idle");
    unmount = mount();
    await vi.waitFor(() => expect(button(element, "Check sign-in result").disabled).toBe(false));
    expect(prepare).toHaveBeenCalledTimes(1);
    expect(select).not.toHaveBeenCalled();
    button(element, "Check sign-in result").click();
    await vi.waitFor(() => expect(button(element, "Sign in again").disabled).toBe(false));
    button(element, "Sign in again").click();
    await vi.waitFor(() => expect(button(element, "Review connection").disabled).toBe(false));
    const checkbox = element.querySelector<HTMLInputElement>('input[type="checkbox"]')!;
    expect(checkbox.checked).toBe(true);
    button(element, "Review connection").click();
    await vi.waitFor(() => expect(select).toHaveBeenCalledOnce());
    expect(prepare).toHaveBeenCalledTimes(2);
    expect(recover).toHaveBeenCalledTimes(2);
    expect(select).toHaveBeenCalledWith(expect.objectContaining({ allowRefresh: true }));
    expect(decide).not.toHaveBeenCalled();
  });

  test("a failed local review preparation can be opened again and permits a refresh opt-out", async () => {
    const current: OAuthAuthorizationStatus = { ...status(), lifecycleState: "outcome_unknown",
      operationId: "11111111-1111-4111-8111-111111111111", operationStage: "settled" };
    const prepare = vi.fn().mockRejectedValueOnce(new Error("Previous page review unavailable"))
      .mockResolvedValue(view("options"));
    const select = vi.fn().mockResolvedValue(view("review"));
    const decide = vi.fn();
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture-source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(current),
        inspectOAuthSetup: vi.fn().mockRejectedValue(new Error("Previous page review unavailable")),
        reconcileOAuth: vi.fn().mockResolvedValue(current), prepareOAuthSetup: prepare,
        selectOAuthSetup: select, decideOAuthSetup: decide }}
      refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Check sign-in result").disabled).toBe(false));
    button(element, "Check sign-in result").click();
    await vi.waitFor(() => expect(button(element, "Sign in again").disabled).toBe(false));
    button(element, "Sign in again").click();
    await vi.waitFor(() => expect(element.textContent).toContain("The sign-in review could not be opened"));
    expect(button(element, "Sign in again").disabled).toBe(false);
    expect(prepare).toHaveBeenCalledTimes(1);
    expect(select).not.toHaveBeenCalled();
    expect(decide).not.toHaveBeenCalled();
    button(element, "Sign in again").click();
    await vi.waitFor(() => expect(button(element, "Review connection").disabled).toBe(false));
    const checkbox = element.querySelector<HTMLInputElement>('input[type="checkbox"]')!;
    expect(checkbox.checked).toBe(true);
    checkbox.click();
    button(element, "Review connection").click();
    await vi.waitFor(() => expect(select).toHaveBeenCalledOnce());
    expect(select).toHaveBeenCalledWith(expect.objectContaining({ allowRefresh: false }));
    expect(decide).not.toHaveBeenCalled();
  });

  test.each(["discovery_approval", "ceremony_approval"] as const)(
    "reload offers a fresh review for %s without inheriting consent", async operationStage => {
      const current: OAuthAuthorizationStatus = { ...status(), lifecycleState: "authorizing",
        operationId: "11111111-1111-4111-8111-111111111111", operationStage,
        operationDeadlineEpochMs: Date.now() + 60_000 };
      const prepare = vi.fn().mockResolvedValue(view("options"));
      const decide = vi.fn();
      const element = host();
      dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture-source" sourceRevision={1}
        operations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(current),
          inspectOAuthSetup: vi.fn().mockResolvedValue(view("idle")), prepareOAuthSetup: prepare,
          decideOAuthSetup: decide }} refreshRevision={0} nowEpochMs={Date.now()} />, element));
      await vi.waitFor(() => expect(button(element, "Sign in again").disabled).toBe(false));
      expect(prepare).not.toHaveBeenCalled();
      expect(decide).not.toHaveBeenCalled();
      button(element, "Sign in again").click();
      await vi.waitFor(() => expect(button(element, "Review connection").disabled).toBe(false));
      expect(prepare).toHaveBeenCalledWith(expect.objectContaining({ replaceExisting: true }));
      expect(element.querySelector<HTMLInputElement>('input[type="checkbox"]')!.checked).toBe(true);
      expect(decide).not.toHaveBeenCalled();
    },
  );

  test.each(["discovering", "pending_callback", "exchanging"] as const)(
    "a missing review does not offer another sign-in during %s", async operationStage => {
      const current: OAuthAuthorizationStatus = { ...status(), lifecycleState: "authorizing",
        operationId: "11111111-1111-4111-8111-111111111111", operationStage,
        operationDeadlineEpochMs: Date.now() + 60_000 };
      const prepare = vi.fn();
      const element = host();
      dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture-source" sourceRevision={1}
        operations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(current),
          inspectOAuthSetup: vi.fn().mockResolvedValue(view("idle")), prepareOAuthSetup: prepare }}
        refreshRevision={0} nowEpochMs={Date.now()} />, element));
      await vi.waitFor(() => expect(element.textContent).toContain("Sign-in in progress"));
      expect(element.textContent).not.toContain("Sign in again");
      expect(prepare).not.toHaveBeenCalled();
    },
  );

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
    const select = vi.fn().mockImplementation(async (input: { clientSetupInput: { scopes: readonly string[] } }) => saved = { ...view("client_setup"),
      clientSetup: { ...client, state: "registration_review", record_digest: "sha256:" + "d".repeat(64),
        configuration: { ...client.configuration!, scopes: input.clientSetupInput.scopes } } });
    const decide = vi.fn().mockImplementation(async () => saved = { ...view("client_setup"),
      clientSetup: { ...saved.clientSetup!, state: "ready", record_digest: "sha256:" + "e".repeat(64) } });
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture.source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(failed),
        inspectOAuthSetup: vi.fn().mockImplementation(async () => saved), prepareOAuthSetup: prepare,
        selectOAuthSetup: select, decideOAuthSetup: decide }} refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Change sign-in permissions").disabled).toBe(false));
    expect(element.textContent).toContain("Previous sign-in was not accepted");
    expect(prepare).not.toHaveBeenCalled();
    button(element, "Change sign-in permissions").click();
    await vi.waitFor(() => expect(element.textContent).toContain("Choose how to authorize permissions"));
    expect(prepare.mock.calls[0][0].configureClient).toBe(true);
    expect(button(element, "Review client setup").disabled).toBe(true);
    expect(element.querySelector('[aria-label="Requested OAuth scopes"]')).toBeNull();
    await chooseConnectionOption(element, "Sign-in permissions", "provider");
    expect(element.querySelector('[aria-label="Requested OAuth scopes"]')).toBeNull();
    expect(select).not.toHaveBeenCalled();
    button(element, "Review client setup").click();
    await vi.waitFor(() => expect(button(element, "Confirm client setup").disabled).toBe(false));
    expect(select.mock.calls[0][0].clientSetupInput.scopes).toEqual([]);
    expect(decide).not.toHaveBeenCalled();
    button(element, "Confirm client setup").click();
    await vi.waitFor(() => expect(button(element, "Continue to sign-in").disabled).toBe(false));
    expect(element.textContent).toContain("Client setup saved · sign-in required");
    expect(element.textContent).toContain("no new sign-in has completed yet");
    expect(element.textContent).toContain("Saved sign-in permissions: Choose permissions on the service’s sign-in page");
    expect(element.textContent).not.toContain("Saved permission limit still applies");
    expect(() => button(element, "Change sign-in permissions")).toThrow();
    expect(element.textContent).not.toContain("Previous sign-in was not accepted");
    expect(element.textContent).not.toContain("Sign-in needs attention");
    expect(prepare).toHaveBeenCalledTimes(1);
    button(element, "Continue to sign-in").click();
    await vi.waitFor(() => expect(prepare).toHaveBeenCalledTimes(2));
    expect(prepare.mock.calls[1][0].configureClient).toBeUndefined();
  });

  test.each(["Continue to sign-in", "Change sign-in permissions"])("saved named permissions remain explicit before %s", async (action) => {
    const id = "11111111-1111-4111-8111-111111111111";
    const failed: OAuthAuthorizationStatus = { ...status(), lifecycleState: "action_required",
      authorizationId: id, operationId: id, operationStage: "settled", outcome: "action_required",
      diagnosticCode: "scope_changed" };
    const client: OAuthClientSetupView = {
      operation_id: id, record_digest: "sha256:" + "a".repeat(64), rendering_digest: "sha256:" + "b".repeat(64),
      state: "ready", display_text: "Client setup saved.", presenter_session_id: id, host_generation_id: id,
      nonce: "c".repeat(64), reason: null, issued_at_epoch_ms: Date.now() - 300_000,
      expires_at_epoch_ms: Date.now() - 180_000,
      configuration: { issuer: "https://issuer.example", issuers: [], methods: ["metadata_document"],
        metadata_uri: "https://branespace.ai/oauth/client-metadata.json", scopes: ["account:read", "user:read"] },
    };
    const prepare = vi.fn().mockResolvedValue(view("options"));
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture.source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(failed),
        inspectOAuthSetup: vi.fn().mockResolvedValue({ ...view("client_setup"), clientSetup: client }),
        prepareOAuthSetup: prepare }} refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Continue to sign-in").disabled).toBe(false));
    expect(element.textContent).toContain("Saved permission limit still applies");
    expect(element.textContent).toContain("Continuing keeps this limit and may lead to the same rejection");
    expect(element.textContent).toContain("Saved sign-in permissions: Request specific permissions — account:read user:read");
    expect(element.textContent).not.toContain("no new sign-in has completed yet");
    expect(button(element, "Change sign-in permissions").dataset.variant).toBe("secondary");
    expect(button(element, "Change sign-in permissions").disabled).toBe(false);
    expect(prepare).not.toHaveBeenCalled();
    button(element, action).click();
    await vi.waitFor(() => expect(prepare).toHaveBeenCalledOnce());
    expect(prepare.mock.calls[0][0].replaceExisting).toBe(true);
    expect(prepare.mock.calls[0][0].configureClient).toBe(action === "Change sign-in permissions" ? true : undefined);
  });

  test("reopening saved client setup distinguishes it from a later rejected sign-in", async () => {
    const id = "11111111-1111-4111-8111-111111111111";
    let current: OAuthAuthorizationStatus = { ...status(), lifecycleState: "action_required",
      authorizationId: id, operationId: id, operationStage: "settled", outcome: "action_required",
      diagnosticCode: "scope_changed" };
    const client: OAuthClientSetupView = {
      operation_id: id, record_digest: "sha256:" + "a".repeat(64), rendering_digest: "sha256:" + "b".repeat(64),
      state: "ready", display_text: "Client setup saved.", presenter_session_id: id, host_generation_id: id,
      nonce: "c".repeat(64), reason: null, issued_at_epoch_ms: Date.now() - 300_000,
      expires_at_epoch_ms: Date.now() - 180_000, configuration: null,
    };
    let saved: OAuthSetupView = { ...view("client_setup"), clientSetup: client };
    const prepare = vi.fn(), disconnect = vi.fn();
    const [revision, setRevision] = createSignal(0);
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture.source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: vi.fn().mockImplementation(async () => current),
        inspectOAuthSetup: vi.fn().mockImplementation(async () => saved), prepareOAuthSetup: prepare,
        disconnectOAuth: disconnect }} refreshRevision={revision()} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Continue to sign-in").disabled).toBe(false));
    expect(element.textContent).toContain("Client setup saved · sign-in required");
    expect(element.textContent).not.toContain("Previous sign-in was not accepted");
    expect(element.textContent).not.toContain("This review expired");
    expect(element.textContent).not.toContain("Signed in");
    expect(element.textContent).toContain("Permission details are unavailable. Review client setup to check them.");
    expect(element.textContent).not.toContain("Request specific permissions");
    expect(element.textContent).not.toContain("Choose permissions on the service’s sign-in page");
    expect(element.textContent).not.toContain("Saved permission limit still applies");
    expect(button(element, "Refresh sign-in status").dataset.variant).toBe("quiet");
    button(element, "Manage sign-in").click();
    expect(button(element, "Edit client settings").dataset.variant).toBe("secondary");
    expect(button(element, "Disconnect").dataset.variant).toBe("danger-quiet");
    expect(prepare).not.toHaveBeenCalled();
    expect(disconnect).not.toHaveBeenCalled();

    current = { ...current, operationId: "22222222-2222-4222-8222-222222222222", authorizationRevision: 4 };
    saved = view("idle");
    setRevision(1);
    await vi.waitFor(() => expect(button(element, "Change sign-in permissions").disabled).toBe(false));
    expect(element.textContent).toContain("Previous sign-in was not accepted");
    expect(element.textContent).not.toContain("Client setup saved · sign-in required");
    expect(prepare).not.toHaveBeenCalled();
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
    button(element, "Manage sign-in").click();
    expect(Array.from(element.querySelectorAll("button")).filter(item => item.textContent === "Sign in again")).toHaveLength(1);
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
    expect(button(element, "Sign in").disabled).toBe(false);
    expect(prepare).not.toHaveBeenCalled();
  });

  test("a lost local preparation ignores its late response and permits an explicit fresh review", async () => {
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
    button(element, "Sign in").click();
    await vi.advanceTimersByTimeAsync(120_000);
    expect(prepare.mock.calls[0]![0].signal?.aborted).toBe(true);
    expect(element.textContent).toContain("The sign-in review could not be opened");
    expect(button(element, "Sign in").disabled).toBe(false);
    expect(button(element, "Refresh sign-in status").disabled).toBe(false);
    finish(view("options"));
    await vi.advanceTimersByTimeAsync(0);
    expect(element.textContent).not.toContain("Review connection");
    expect(prepare).toHaveBeenCalledTimes(1);
    button(element, "Refresh sign-in status").click();
    await vi.advanceTimersByTimeAsync(0);
    expect(button(element, "Sign in").disabled).toBe(false);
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
    await vi.waitFor(() => expect(button(element, "Manage sign-in").getAttribute("aria-expanded")).toBe("false"));
    button(element, "Manage sign-in").click();
    button(element, "Disconnect").click();
    await vi.advanceTimersByTimeAsync(120_000);
    expect(disconnect.mock.calls[0]![0].signal?.aborted).toBe(true);
    expect(element.textContent).toContain("This action could not be confirmed");
    expect(element.textContent).not.toContain("Disconnected");
    expect(element.querySelector('[role="status"]')?.textContent).toBe("Sign-in change unconfirmed");
    expect(element.querySelector('[role="status"]')?.getAttribute("data-tone")).toBe("warning");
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
    await vi.waitFor(() => expect(button(element, "Sign in").disabled).toBe(false));
    const connect = button(element, "Sign in");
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
    expect(checkbox.checked).toBe(true);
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
    await vi.waitFor(() => expect(button(element, "Sign in").disabled).toBe(false));
    inspect.mockImplementationOnce(() => new Promise<OAuthAuthorizationStatus>((resolve) => { finishRead = resolve; }));
    window.dispatchEvent(new Event("focus"));
    const backgroundSignal = inspect.mock.calls[1][0].signal;
    expect(button(element, "Sign in").disabled).toBe(false);
    button(element, "Sign in").click();
    await vi.waitFor(() => expect(prepare).toHaveBeenCalledTimes(1));
    expect(backgroundSignal.aborted).toBe(true);
    finishRead({ ...status(), lifecycleState: "disconnected" });
    await vi.waitFor(() => expect(button(element, "Review connection").disabled).toBe(false));
    expect(element.textContent).not.toContain("Disconnected");
  });

  test.each([undefined, "refresh_outcome_unknown"])("an unrecovered sign-in offers one explicit restart without replaying the old exchange (%s)", async (diagnosticCode) => {
    const unknown = { ...status(), lifecycleState: "outcome_unknown" as const,
      diagnosticCode, authorizationId: "11111111-1111-4111-8111-111111111111", operationId: "22222222-2222-4222-8222-222222222222" };
    const recoveredMessage = diagnosticCode === "refresh_outcome_unknown"
      ? "The sign-in refresh could not be recovered" : "No completed sign-in was recovered";
    const inspect = vi.fn().mockResolvedValue(unknown), recover = vi.fn().mockResolvedValue(unknown);
    const prepare = vi.fn().mockResolvedValue(view("options")), decide = vi.fn(), disconnect = vi.fn();
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture-source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: inspect, inspectOAuthSetup: vi.fn().mockResolvedValue(view("idle")),
        reconcileOAuth: recover, prepareOAuthSetup: prepare, decideOAuthSetup: decide, disconnectOAuth: disconnect }}
      refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Check sign-in result").disabled).toBe(false));
    expect(element.textContent).toContain(diagnosticCode === "refresh_outcome_unknown"
      ? "The sign-in refresh result could not be confirmed" : "could not confirm the local sign-in");
    expect(() => button(element, "Sign in again")).toThrow();
    expect(() => button(element, "Disconnect")).toThrow();
    expect(button(element, "Refresh sign-in status").dataset.variant).toBe("quiet");
    button(element, "Check sign-in result").click();
    await vi.waitFor(() => expect(button(element, "Sign in again").disabled).toBe(false));
    expect(element.textContent).toContain(recoveredMessage);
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
    expect(element.textContent).not.toContain(recoveredMessage);
    expect(() => button(element, "Sign in again")).toThrow();
  });

  test("distinguishes a stopped latest attempt from earlier unconfirmed sign-in", async () => {
    const current: OAuthAuthorizationStatus = { ...status(), lifecycleState: "outcome_unknown", outcome: "no_effect",
      authorizationId: "11111111-1111-4111-8111-111111111111", operationId: "22222222-2222-4222-8222-222222222222",
      operationStage: "settled" };
    const prepare = vi.fn(), recover = vi.fn().mockResolvedValue(current);
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture-source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(current),
        inspectOAuthSetup: vi.fn().mockResolvedValue(view("idle")), reconcileOAuth: recover, prepareOAuthSetup: prepare }}
      refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Check sign-in result").disabled).toBe(false));
    expect(element.textContent).toContain("The latest setup attempt stopped. An earlier sign-in result is still unconfirmed.");
    expect(element.textContent).not.toContain("The service may have authorized your account");
    expect(() => button(element, "Sign in again")).toThrow();
    expect(recover).not.toHaveBeenCalled(); expect(prepare).not.toHaveBeenCalled();
    button(element, "Check sign-in result").click();
    await vi.waitFor(() => expect(button(element, "Sign in again").disabled).toBe(false));
    expect(element.textContent).toContain("No completed sign-in was recovered");
    expect(element.textContent).not.toContain("The latest setup attempt stopped");
    expect(prepare).not.toHaveBeenCalled();
  });

  test.each([true, false])("recovery of an unconfirmed metadata step waits for its saved review (%s)", async (readSucceeds) => {
    const unknown: OAuthAuthorizationStatus = { ...status(), lifecycleState: "outcome_unknown",
      authorizationId: "11111111-1111-4111-8111-111111111111", operationId: "22222222-2222-4222-8222-222222222222" };
    let finishRead!: (value: OAuthSetupView) => void, failRead!: (reason: Error) => void;
    const savedRead = new Promise<OAuthSetupView>((resolve, reject) => { finishRead = resolve; failRead = reject; });
    const inspectSetup = vi.fn().mockResolvedValueOnce(view("review")).mockReturnValue(savedRead);
    const recover = vi.fn().mockResolvedValue(unknown);
    const decide = vi.fn().mockRejectedValue(new Error("Fixture response lost")), prepare = vi.fn();
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture-source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(unknown), inspectOAuthSetup: inspectSetup,
        reconcileOAuth: recover, decideOAuthSetup: decide, prepareOAuthSetup: prepare }} refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Allow metadata lookup").disabled).toBe(false));
    button(element, "Allow metadata lookup").click();
    await vi.waitFor(() => expect(element.textContent).toContain("This step could not be confirmed"));
    expect(button(element, "Allow metadata lookup").disabled).toBe(true);
    expect(element.querySelectorAll(".ui-alert")).toHaveLength(1);
    const review = element.querySelector('[aria-label="OAuth approval review"]')!;
    const recoveryPlacement = ["Refresh sign-in status", "Check sign-in result"].map(label => {
      const recovery = button(element, label);
      return !!recovery.closest(".ui-alert__actions") && !!(recovery.compareDocumentPosition(review) & Node.DOCUMENT_POSITION_FOLLOWING);
    });
    button(element, "Check sign-in result").click();
    await vi.waitFor(() => expect(inspectSetup).toHaveBeenCalledTimes(2));
    expect(recoveryPlacement).toEqual([true, true]);
    expect(element.textContent).toContain("Saving this step");
    expect(prepare).not.toHaveBeenCalled();
    if (readSucceeds) {
      finishRead(view("idle"));
      await vi.waitFor(() => expect(button(element, "Sign in again").disabled).toBe(false));
      expect(element.textContent).toContain("No completed sign-in was recovered");
      expect(element.textContent).not.toContain("This step could not be confirmed");
    } else {
      failRead(new Error("Fixture saved review unavailable"));
      await vi.waitFor(() => expect(element.textContent).toContain("saved review is unavailable"));
      expect(button(element, "Sign in again").disabled).toBe(true);
      expect(button(element, "Refresh sign-in status").disabled).toBe(false);
    }
    expect(element.textContent).not.toContain("Signed in");
    expect(recover).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ operationId: unknown.operationId }));
    expect(decide).toHaveBeenCalledTimes(1);
    expect(prepare).not.toHaveBeenCalled();
  });

  test("changing connection cancels the recovered-review read and ignores its late result", async () => {
    const unknown: OAuthAuthorizationStatus = { ...status(), lifecycleState: "outcome_unknown",
      authorizationId: "11111111-1111-4111-8111-111111111111", operationId: "22222222-2222-4222-8222-222222222222" };
    let finishRead!: (value: OAuthSetupView) => void;
    const inspectSetup = vi.fn().mockResolvedValueOnce(view("idle"))
      .mockImplementationOnce(() => new Promise<OAuthSetupView>(resolve => { finishRead = resolve; }))
      .mockResolvedValue({ ...view("idle"), connectionId: OTHER });
    const recover = vi.fn().mockResolvedValue(unknown), prepare = vi.fn(), changed = vi.fn();
    const [connection, setConnection] = createSignal(CONNECTION);
    const operations = { inspectOAuthAuthorization: vi.fn().mockImplementation(async ({ connectionId }: { connectionId: string }) =>
      connectionId === CONNECTION ? unknown : status(OTHER)), inspectOAuthSetup: inspectSetup,
      reconcileOAuth: recover, prepareOAuthSetup: prepare };
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={connection()} sourceId="fixture-source" sourceRevision={1}
      operations={operations} refreshRevision={0} nowEpochMs={Date.now()} onStatusChange={changed} />, element));
    await vi.waitFor(() => expect(button(element, "Check sign-in result").disabled).toBe(false));
    button(element, "Check sign-in result").click();
    await vi.waitFor(() => expect(inspectSetup).toHaveBeenCalledTimes(2));
    const signal = inspectSetup.mock.calls[1][0].signal;
    setConnection(OTHER);
    await vi.waitFor(() => expect(button(element, "Sign in").disabled).toBe(false));
    expect(signal.aborted).toBe(true);
    finishRead(view("review"));
    await Promise.resolve();
    expect(element.querySelector('[aria-label="OAuth approval review"]')).toBeNull();
    expect(element.textContent).not.toContain("No completed sign-in was recovered");
    expect(changed.mock.calls.at(-1)?.[0].connectionId).toBe(OTHER);
    expect(recover).toHaveBeenCalledTimes(1); expect(prepare).not.toHaveBeenCalled();
  });

  test.each([
    { expiresAtEpochMs: 1, label: "Sign-in expired" },
    { expiresAtEpochMs: null, label: "Sign-in expiry unavailable" },
  ])("$label offers a new sign-in outside account settings", async ({ expiresAtEpochMs, label }) => {
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture-source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue({ ...status(), lifecycleState: "ready", expiresAtEpochMs }),
        prepareOAuthSetup: vi.fn() }} refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Sign in again").disabled).toBe(false));
    expect(element.querySelector('[role="status"]')?.textContent).toBe(label);
    expect(element.querySelector('[role="status"]')?.getAttribute("data-tone")).toBe("warning");
  });

  test.each([{ scopes: [] }, { scopes: ["account:read", "user:read"] }])("shows readable service permissions $scopes while retaining the exact signed review", ({ scopes }) => {
    const review = view("review", "browser_ceremony").review!;
    const document = { schema_id: review.rendering_schema_id, schema_version: 1,
      review: { approval_id: review.approval_id, operation_id: review.operation_id, phase: review.phase },
      connection_name: "My service", operation_kind: "reauthorize", requested_scopes: scopes, allow_refresh: false,
      registration_record: { issuer: "https://issuer.example", protected_resource: "https://resource.example/mcp",
        client_id: "registered-client", callback_uri: "http://127.0.0.1:8774/api/v1/oauth/callback" },
      network_binding: { endpoints: { authorization_endpoint: { uri: "https://issuer.example/authorize" }, token_endpoint: { uri: "https://issuer.example/token" } } },
    };
    const exact = { ...review, display_text: "Review this connection.\n\n" + JSON.stringify(document, null, 2) + "\n\nType CONNECT in the terminal." };
    const element = host();
    dispose.push(render(() => <OAuthApprovalContent review={exact} />, element));
    expect(element.querySelector("table")?.textContent).toContain("https://issuer.example/authorize");
    if (scopes.length) {
      expect(element.querySelector("table")?.textContent).toContain("Fixed permission limitaccount:read, user:read");
      expect(element.textContent).toContain("If the service grants additional permissions, sign-in will be rejected.");
      expect(element.textContent).not.toContain("Choose permissions on the service’s sign-in page.");
    } else {
      expect(element.querySelector("table")?.textContent).toContain("Permission selectionChoose permissions on the service’s sign-in page.");
      expect(element.textContent).not.toContain("Only the listed permissions will be accepted.");
      expect(element.textContent).not.toContain("Fixed permission limit");
    }
    expect(element.querySelector("table")?.textContent).toContain("Automatic refreshOff");
    expect(element.querySelector(".br-accordion__trigger")?.getAttribute("aria-expanded")).toBe("false");
    expect(element.querySelector(".br-accordion__content pre")?.textContent).toBe(exact.display_text);
    expect(element.textContent).toContain("replaces the previous sign-in");
  });
  test("client review shows the destinations and provider-chosen permissions with the exact text available", () => {
    const display_text = ["Register Branespace as a public native OAuth client at https://issuer.example/register.",
      "Issuer: https://issuer.example", "Resource: https://resource.example/mcp", "Callback: http://127.0.0.1/callback",
      "Authentication: none (public client); PKCE S256. Application type: native.",
      "Requested scopes: (none named; review permissions at the provider).", "Account sign-in and tool permissions remain separate."].join("\n");
    const element = host();
    dispose.push(render(() => <OAuthClientReviewContent review={{ display_text } as OAuthClientSetupView} />, element));
    expect(element.querySelector("table")?.textContent).toBe("Sign-in servicehttps://issuer.exampleMCP serverhttps://resource.example/mcpAccount permissionsChoose at sign-in");
    expect(element.querySelector(".br-accordion__content pre")?.textContent).toBe(display_text);
  });

  test.each(["recommended", "dynamic", "customize", "several adapters", "client changed", "adapter choice"])("new URL setup follows the reviewed client choice (%s)", async mode => {
    const id = view("client_setup").requestId!, clientOption = mode === "adapter choice" ? id : "22222222-2222-4222-8222-222222222222";
    const dynamic = mode === "dynamic" || mode === "several adapters";
    const setup = (state: OAuthClientSetupView["state"]): OAuthSetupView => ({ ...view("client_setup"), clientSetup: {
      operation_id: id, state, record_digest: "sha256:" + "a".repeat(64), display_text: dynamic ? "Register Branespace as a public native OAuth client at https://issuer.example/register." : "Use the public client.",
      rendering_digest: "sha256:" + "b".repeat(64), presenter_session_id: id, host_generation_id: id, nonce: "c".repeat(64),
      issued_at_epoch_ms: Date.now() - 100, expires_at_epoch_ms: Date.now() + 60000, reason: null,
    } });
    let saved = view("idle");
    const adapter = { adapter_id: "one", release_digest: "sha256:" + "d".repeat(64) };
    const metadataUri = "https://client.example/metadata.json";
    const configured: OAuthSetupView = { ...view("client_setup"), clientSetup: { ...setup("client_configuration").clientSetup!, configuration: {
      issuers: ["https://issuer.example"], issuer: "https://issuer.example", methods: dynamic ? ["dynamic", "manual"] : ["metadata_document", "dynamic"],
      adapters: mode === "several adapters" ? [adapter, { adapter_id: "two", release_digest: "sha256:" + "e".repeat(64) }] : [adapter],
      metadata_uri: metadataUri, scopes: ["read"],
    } } };
    const registration: OAuthSetupView = { ...view("registration"), registrationOptions: {
      expiresAtEpochMs: Date.now() + 60_000, items: [{ optionId: clientOption, registrationId: id,
        clientId: metadataUri, issuer: "https://issuer.example", protectedResource: "https://resource.example" }],
    } };
    const prepare = vi.fn().mockImplementation(async () => saved = saved.clientSetup?.state === "ready" ? registration : setup("metadata_review"));
    const decide = vi.fn().mockImplementation(async () => saved = saved.clientSetup?.state === "metadata_review" ? configured : setup("ready"));
    const select = vi.fn().mockImplementation(async input => {
      if (input.clientSetupInput) return saved = setup("registration_review");
      if (mode === "client changed" && input.expectedClientSetupId) return saved = registration;
      if (saved.step === "options") return saved = view("review");
      const options = view("options");
      if (mode === "adapter choice") return saved = { ...options, options: { ...options.options!, items: [
        ...options.options!.items, { optionId: "other", adapterId: "other.metadata" }] } };
      return saved = options;
    });
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture.source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(status()), inspectOAuthSetup: vi.fn().mockImplementation(async () => saved),
        prepareOAuthSetup: prepare, selectOAuthSetup: select, decideOAuthSetup: decide }} takeSignInRequest={() => true} refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Read sign-in settings").disabled).toBe(false));
    expect(decide).not.toHaveBeenCalled();
    const checkbox = () => element.querySelector<HTMLInputElement>('input[type="checkbox"]')!;
    if (mode === "customize") checkbox().click();
    button(element, "Read sign-in settings").click();
    if (mode === "customize" || mode === "several adapters") {
      await vi.waitFor(() => expect(element.querySelector('[aria-label="Sign-in permissions"]')).not.toBeNull());
      expect(select).not.toHaveBeenCalled();
      expect(decide).toHaveBeenCalledTimes(1);
      return;
    }
    const confirm = dynamic ? "Register and use this client" : "Save and use this client";
    await vi.waitFor(() => expect(button(element, confirm).disabled).toBe(false));
    expect(select).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ clientSetupInput: {
      ...(dynamic ? { method: "dynamic", adapter_release: adapter.release_digest } : { method: "metadata_document" }),
      metadata_uri: metadataUri, client_id: null, scopes: [],
    } }));
    expect(decide).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ review: expect.objectContaining({ state: "metadata_review" }) }));
    expect(checkbox().labels?.[0].textContent).toBe("Allow automatic credential refresh after sign-in");
    if (dynamic) checkbox().click();
    button(element, confirm).click();
    if (mode === "client changed") {
      await vi.waitFor(() => expect(element.textContent).toContain("Confirm the current client below"));
      expect(select).toHaveBeenCalledTimes(2);
      expect(decide).toHaveBeenCalledTimes(2);
      button(element, "Use this client").click();
      await vi.waitFor(() => expect(button(element, "Review connection").disabled).toBe(false));
      expect(select.mock.calls[2][0]).not.toHaveProperty("expectedClientSetupId");
      return;
    }
    const multiple = mode === "adapter choice";
    await vi.waitFor(() => expect(button(element, multiple ? "Review connection" : "Allow metadata lookup").disabled).toBe(multiple));
    expect(decide.mock.calls[1][0].review.state).toBe("registration_review");
    expect(element.textContent).toContain("Not signed in");
    expect(prepare).toHaveBeenCalledTimes(2);
    expect(select).toHaveBeenCalledTimes(multiple ? 2 : 3);
    if (!multiple) expect(select.mock.calls[2][0]).toMatchObject({ optionId: id, allowRefresh: !dynamic });
    expect(select.mock.calls[1][0]).toMatchObject({ requestId: id, optionId: clientOption, expectedClientSetupId: id, allowRefresh: false });
    expect(decide).toHaveBeenCalledTimes(2);
  });
  test("explains a missing client registration without offering an empty choice or implying sign-in succeeded", async () => {
    const prepare = vi.fn().mockResolvedValue(view("registration_required")), select = vi.fn();
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION} sourceId="fixture.source" sourceRevision={1}
      operations={{ inspectOAuthAuthorization: vi.fn().mockResolvedValue(status()), inspectOAuthSetup: vi.fn().mockResolvedValue(view("idle")), prepareOAuthSetup: prepare, selectOAuthSetup: select }}
      refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Sign in").disabled).toBe(false));
    button(element, "Sign in").click();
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
    await vi.waitFor(() => expect(button(element, "Sign in").disabled).toBe(false));
    button(element, "Sign in").click();
    await vi.waitFor(() => expect(button(element, "Use this client").disabled).toBe(false));
    expect(prepare.mock.calls[0][0].expectedSourceRevision).toBeNull();
    expect(select).not.toHaveBeenCalled();
    expect(element.textContent).toContain("public-plugin-client");
    expect(element.textContent).toContain("https://issuer.example");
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
    await vi.waitFor(() => expect(button(element, "Sign in").disabled).toBe(false));
    expect(prepare).not.toHaveBeenCalled();
    button(element, "Sign in").click();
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
    const inspect = vi.fn().mockResolvedValue(current);
    const disconnect = vi.fn().mockResolvedValue({ ...current, lifecycleState: "disconnected" });
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION}
      operations={{ inspectOAuthAuthorization: inspect, disconnectOAuth: disconnect }}
      refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Manage sign-in").getAttribute("aria-expanded")).toBe("false"));
    expect(element.querySelector('[role="status"]')?.getAttribute("data-tone")).toBe("success");
    const trigger = button(element, "Manage sign-in");
    expect(trigger.closest(".br-accordion__heading")).not.toBeNull();
    expect(() => button(element, "Disconnect")).toThrow();
    button(element, "Refresh sign-in status").click();
    await vi.waitFor(() => expect(inspect).toHaveBeenCalledTimes(2));
    trigger.click();
    await vi.waitFor(() => expect(button(element, "Disconnect").disabled).toBe(false));
    expect(trigger.getAttribute("aria-expanded")).toBe("true");
    const description = button(element, "Disconnect").getAttribute("aria-describedby")!;
    expect(document.getElementById(description)?.textContent).toContain("Remove credentials from this device");
    expect(disconnect).not.toHaveBeenCalled();
    button(element, "Disconnect").click();
    await vi.waitFor(() => expect(disconnect).toHaveBeenCalledTimes(1));
    expect(disconnect.mock.calls[0][0]).toMatchObject({
      connectionId: CONNECTION, authorizationId: id, expectedAuthorizationRevision: 8, expectedLeaseGeneration: 4,
    });
  });

  test("pending local cleanup shows its recovery action without opening account settings", async () => {
    const current = { ...status(), authorizationId: "fixture-authorization", lifecycleState: "ready" as const,
      disconnectPending: true, expiresAtEpochMs: Date.now() + 60_000 };
    const disconnect = vi.fn();
    const element = host();
    dispose.push(render(() => <OAuthConnectionSetup connectionId={CONNECTION}
      operations={{ inspectOAuthAuthorization: async () => current, disconnectOAuth: disconnect }}
      refreshRevision={0} nowEpochMs={Date.now()} />, element));
    await vi.waitFor(() => expect(button(element, "Finish disconnecting").disabled).toBe(false));
    expect(element.querySelector('[role="status"]')?.getAttribute("data-tone")).toBe("warning");
    expect(() => button(element, "Manage sign-in")).toThrow();
    expect(disconnect).not.toHaveBeenCalled();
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
    button(element, "Refresh sign-in status").click();
    await Promise.resolve();
    expect(inspect).toHaveBeenCalledTimes(2);
  });
});
