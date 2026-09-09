import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { OAuthAuthorizationStatus, OAuthReview, OAuthSetupView } from "../contracts/oauthConnections";
import { OAuthConnectionSetup } from "./OAuthConnectionSetup";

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
    connectionId: CONNECTION, requestId: step === "idle" ? null : id, step,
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
  const found = Array.from(element.querySelectorAll("button")).find((item) => item.textContent === text);
  if (found === undefined) throw new Error("Missing action: " + text);
  return found;
}

describe("OAuth sign-in status", () => {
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
    const picker = element.querySelector('select[aria-label="OAuth client registration"]') as HTMLSelectElement;
    expect(picker.value).toBe("");
    picker.value = id; picker.dispatchEvent(new Event("change", { bubbles: true }));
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
    (element.querySelector("button") as HTMLButtonElement).click();
    await Promise.resolve();
    expect(inspect).toHaveBeenCalledTimes(2);
  });
});
