import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import type { OAuthClientSetupView } from "../../../contracts/connections/oauthConnections";
import { OAuthClientConfiguration } from "./OAuthClientConfiguration";

let dispose: (() => void) | undefined;
afterEach(() => { dispose?.(); document.body.replaceChildren(); });
function mount(state: OAuthClientSetupView["state"] = "client_configuration") {
  const host = document.createElement("div"); document.body.append(host);
  const onContinue = vi.fn();
  const client: OAuthClientSetupView = {
    operation_id: "11111111-1111-4111-8111-111111111111", record_digest: "sha256:" + "a".repeat(64),
    state, display_text: "", rendering_digest: "sha256:" + "b".repeat(64),
    presenter_session_id: "11111111-1111-4111-8111-111111111111", host_generation_id: "11111111-1111-4111-8111-111111111111",
    nonce: "c".repeat(64), issued_at_epoch_ms: Date.now(), expires_at_epoch_ms: Date.now() + 120000, reason: null,
    configuration: { issuer: state === "issuer_selection" ? null : "https://issuer.example",
      issuers: ["https://issuer.example", "https://other.example"], methods: ["metadata_document", "dynamic", "manual"],
      metadata_uri: "https://branespace.ai/oauth/client-metadata.json", scopes: ["read"] },
  };
  dispose = render(() => <OAuthClientConfiguration client={client} locked={false} onContinue={onContinue} />, host);
  const button = (label: string) => Array.from(host.querySelectorAll("button")).find(item => item.textContent === label)!;
  return { host, button, onContinue };
}

test("prefers the advertised metadata document and explains local sign-in", () => {
  const { host, button, onContinue } = mount();
  expect((host.querySelector('[aria-label="Client setup method"]') as HTMLSelectElement).value).toBe("metadata_document");
  expect(host.textContent).toContain("Sign-in returns to Branespace on this computer");
  button("Review client setup").click();
  expect(onContinue).toHaveBeenCalledWith({ method: "metadata_document", client_id: null,
    metadata_uri: "https://branespace.ai/oauth/client-metadata.json", scopes: ["read"] });
});

test("requires an explicit issuer choice and allows cancellation before another read", () => {
  const { host, button, onContinue } = mount("issuer_selection");
  expect(button("Use this sign-in service").disabled).toBe(true);
  const select = host.querySelector('[aria-label="Authorization server"]') as HTMLSelectElement;
  select.value = "https://other.example"; select.dispatchEvent(new Event("change", { bubbles: true }));
  button("Use this sign-in service").click();
  expect(onContinue).toHaveBeenLastCalledWith({ issuer: "https://other.example" });
  button("Cancel setup").click(); expect(onContinue).toHaveBeenLastCalledWith({ cancel: true });
});

test("manual setup requires a public ID and carries the user-reviewed scopes", () => {
  const { host, button, onContinue } = mount();
  const select = host.querySelector('[aria-label="Client setup method"]') as HTMLSelectElement;
  select.value = "manual"; select.dispatchEvent(new Event("change", { bubbles: true }));
  expect(button("Review client setup").disabled).toBe(true);
  const input = host.querySelector('[aria-label="Public client ID"]') as HTMLInputElement;
  input.value = "supplied-public-client"; input.dispatchEvent(new Event("input", { bubbles: true }));
  const scopes = host.querySelector('[aria-label="Requested OAuth scopes"]') as HTMLInputElement;
  scopes.value = "read write"; scopes.dispatchEvent(new Event("input", { bubbles: true }));
  button("Review client setup").click();
  expect(onContinue).toHaveBeenCalledWith(expect.objectContaining({ method: "manual",
    client_id: "supplied-public-client", scopes: ["read", "write"] }));
});
