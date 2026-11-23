import { webcrypto } from "node:crypto";
import { afterEach, expect, test, vi } from "vitest";
import { canonicalJsonV1Bytes, type CanonicalJsonValue } from "../../../presenter/canonicalJson";
import type { WorkspaceDocument } from "../../../contracts/plugins/workspaceDocument";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";
import { createWorkspaceDocumentConnection } from "./workspaceDocument";

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

test("cancelling sends no signed approval, then one review covers the same window and recipients", async () => {
  vi.stubGlobal("crypto", webcrypto);
  const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValue(true);
  const requests: string[] = [];
  const sign = vi.fn(async () => "test signature");
  const client = { async post(path: string, options: { body: Record<string, unknown>; signal?: AbortSignal }) {
    const action = path.split("/").at(-1)!;
    requests.push(action);
    if (action === "accept") return { grant: "test grant" };
    if (action === "close") return {};
    if (action === "poll") return new Promise((_, reject) => options.signal?.addEventListener("abort", () => reject()));
    const review = {
      review_id: "test review", conversation: "chat", profile: "agent", revision: "1",
      document: options.body.document, recipients: ["Hosted model"], new_recipients: ["Hosted model"],
    };
    const result = await crypto.subtle.digest("SHA-256", canonicalJsonV1Bytes(review as CanonicalJsonValue));
    return { review, fingerprint: Array.from(new Uint8Array(result), b => b.toString(16).padStart(2, "0")).join("") };
  }} as unknown as TrustedRouteClient;
  const host = createWorkspaceDocumentConnection(client, () => ({}), sign);
  const doc = {
    view: {
      title: "Board Studio", declaringPluginId: "example.app", pluginVersion: "1.0.0", viewTypeId: "example.view",
      manifestDigest: "manifest", declarationDigest: "declaration", activationLifecycleRevision: "activation",
      runtimeArtifactRevision: "runtime",
    }, epoch: 1, label: "Unsaved scene", signal: new AbortController().signal, detach: vi.fn(),
  } as unknown as WorkspaceDocument;
  const selection = { preset_id: "agent", expected_revision: "1", computer_allowance: 1, delegation_lifetime_seconds: 30 };
  expect(await host.prepare("ordinary", selection)).toBeUndefined();
  expect(requests).toEqual([]);
  host.select("chat", doc);
  expect(() => host.requireStandaloneChat("chat")).toThrow("Choose an Agent profile");
  await expect(host.prepare("chat", selection)).rejects.toThrow("cancelled");
  expect(requests).toEqual(["review"]);
  expect(sign).not.toHaveBeenCalled();
  expect(await host.prepare("chat", selection)).toBe("test grant");
  expect(confirm.mock.calls.at(-1)?.[0]).toContain("history with these new recipients?");
  expect(confirm.mock.calls.at(-1)?.[0]).toContain("Hosted model");
  expect(confirm.mock.calls.at(-1)?.[0]).toContain("“Unsaved scene” in Board Studio");
  expect(await host.prepare("chat", selection)).toBe("test grant");
  expect(sign).toHaveBeenCalledTimes(1);
  expect(requests).toEqual(["review", "review", "accept", "poll"]);
  host.close();
  expect(doc.detach).toHaveBeenCalledTimes(1);
  expect(requests.at(-1)).toBe("close");
  expect(() => host.requireStandaloneChat("chat")).not.toThrow();
});
