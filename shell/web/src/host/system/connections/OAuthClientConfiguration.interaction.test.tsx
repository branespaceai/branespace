import { chooseConnectionOption } from "../../../../test-support/connectionControls";
import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import type { OAuthClientSetupView } from "../../../contracts/connections/oauthConnections";
import { OAuthClientConfiguration } from "./OAuthClientConfiguration";

let dispose: (() => void) | undefined;
afterEach(() => { dispose?.(); document.body.replaceChildren(); });
function mount(state: OAuthClientSetupView["state"] = "client_configuration", scopes: readonly string[] = ["read"]) {
  const host = document.createElement("div"); document.body.append(host);
  const onContinue = vi.fn();
  const client: OAuthClientSetupView = {
    operation_id: "11111111-1111-4111-8111-111111111111", record_digest: "sha256:" + "a".repeat(64),
    state, display_text: "", rendering_digest: "sha256:" + "b".repeat(64),
    presenter_session_id: "11111111-1111-4111-8111-111111111111", host_generation_id: "11111111-1111-4111-8111-111111111111",
    nonce: "c".repeat(64), issued_at_epoch_ms: Date.now(), expires_at_epoch_ms: Date.now() + 120000, reason: null,
    configuration: { issuer: state === "issuer_selection" ? null : "https://issuer.example",
      issuers: ["https://issuer.example", "https://other.example"], methods: ["metadata_document", "dynamic", "manual"],
      metadata_uri: "https://branespace.ai/oauth/client-metadata.json", scopes },
  };
  const [current, setCurrent] = createSignal(client);
  dispose = render(() => <OAuthClientConfiguration client={current()} locked={false} onContinue={onContinue} />, host);
  const button = (label: string) => Array.from(host.querySelectorAll("button")).find(item => item.textContent === label)!;
  return { host, button, onContinue, client, setCurrent };
}

test("prefers the advertised metadata document and explains local sign-in", async () => {
  const { host, button, onContinue } = mount();
  expect(host.querySelector('[aria-label="Client setup method"]')?.textContent).toContain("Public client metadata (recommended)");
  expect(host.textContent).toContain("Sign-in returns to Branespace on this computer");
  await chooseConnectionOption(host, "Sign-in permissions", "provider");
  button("Review client setup").click();
  expect(onContinue).toHaveBeenCalledWith({ method: "metadata_document", client_id: null,
    metadata_uri: "https://branespace.ai/oauth/client-metadata.json", scopes: [] });
});

test.each([["account:read", "user:read"], []])("requires a permission-mode choice instead of treating advertised scopes as consent: %j", async (...scopes) => {
  const { host, button, onContinue } = mount("client_configuration", scopes);
  expect(host.querySelector('[aria-label="Sign-in permissions"]')?.textContent).toContain("Choose how to authorize permissions");
  expect(host.querySelector('[aria-label="Requested OAuth scopes"]')).toBeNull();
  expect(button("Review client setup").disabled).toBe(true);
  button("Review client setup").click();
  expect(onContinue).not.toHaveBeenCalled();
  await chooseConnectionOption(host, "Sign-in permissions", "provider");
  expect(button("Review client setup").disabled).toBe(false);
  expect(host.textContent).toContain("Branespace will use the permissions you authorize there");
  button("Review client setup").click();
  expect(onContinue).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ scopes: [] }));
});

test("requires an explicit issuer choice and allows cancellation before another read", async () => {
  const { host, button, onContinue } = mount("issuer_selection");
  expect(button("Use this sign-in service").disabled).toBe(true);
  await chooseConnectionOption(host, "Authorization server", "https://other.example");
  button("Use this sign-in service").click();
  expect(onContinue).toHaveBeenLastCalledWith({ issuer: "https://other.example" });
  button("Cancel setup").click(); expect(onContinue).toHaveBeenLastCalledWith({ cancel: true });
});

test("manual setup requires a public ID and carries the user-reviewed scopes", async () => {
  const { host, button, onContinue } = mount();
  await chooseConnectionOption(host, "Client setup method", "manual");
  expect(button("Review client setup").disabled).toBe(true);
  const input = host.querySelector('[aria-label="Public client ID"]') as HTMLInputElement;
  input.value = "supplied-public-client"; input.dispatchEvent(new Event("input", { bubbles: true }));
  expect(button("Review client setup").disabled).toBe(true);
  await chooseConnectionOption(host, "Sign-in permissions", "named");
  const scopes = host.querySelector('[aria-label="Requested OAuth scopes"]') as HTMLInputElement;
  expect(scopes.value).toBe("read");
  expect(host.textContent).toContain("reject sign-in if the service grants permissions beyond this limit");
  scopes.value = "read write"; scopes.dispatchEvent(new Event("input", { bubbles: true }));
  button("Review client setup").click();
  expect(onContinue).toHaveBeenCalledWith(expect.objectContaining({ method: "manual",
    client_id: "supplied-public-client", scopes: ["read", "write"] }));
});

test("a fresh client review does not inherit a previous permission-mode choice", async () => {
  const { host, button, onContinue, client, setCurrent } = mount();
  await chooseConnectionOption(host, "Sign-in permissions", "named");
  expect(button("Review client setup").disabled).toBe(false);
  setCurrent({ ...client, record_digest: "sha256:" + "d".repeat(64),
    configuration: { ...client.configuration!, scopes: ["account:read", "user:read"] } });
  expect(button("Review client setup").disabled).toBe(true);
  expect(host.querySelector('[aria-label="Requested OAuth scopes"]')).toBeNull();
  expect(onContinue).not.toHaveBeenCalled();
  await chooseConnectionOption(host, "Sign-in permissions", "named");
  expect((host.querySelector('[aria-label="Requested OAuth scopes"]') as HTMLInputElement).value).toBe("account:read user:read");
});

test("requires a particular metadata adapter for dynamic registration with several installed", async () => {
  const { host, button, onContinue, client, setCurrent } = mount();
  const generic = { adapter_id: "mcp.generic", release_digest: "sha256:" + "a".repeat(64) };
  const vendor = { adapter_id: "mcp.vendor", release_digest: "sha256:" + "b".repeat(64) };
  setCurrent({ ...client, record_digest: "sha256:" + "d".repeat(64),
    configuration: { ...client.configuration!, methods: ["dynamic", "manual"], adapters: [generic, vendor] } });
  await chooseConnectionOption(host, "Sign-in permissions", "provider");
  expect(button("Review client setup").disabled).toBe(true);
  await chooseConnectionOption(host, "Metadata adapter", vendor.release_digest);
  button("Review client setup").click();
  expect(onContinue).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
    method: "dynamic", adapter_release: vendor.release_digest,
  }));
  setCurrent({ ...client, record_digest: "sha256:" + "e".repeat(64),
    configuration: { ...client.configuration!, methods: ["dynamic"], adapters: [generic] } });
  expect(host.querySelector('[aria-label="Metadata adapter"]')).toBeNull();
  await chooseConnectionOption(host, "Sign-in permissions", "provider");
  button("Review client setup").click();
  expect(onContinue).toHaveBeenLastCalledWith(expect.objectContaining({
    method: "dynamic", adapter_release: generic.release_digest,
  }));
});
