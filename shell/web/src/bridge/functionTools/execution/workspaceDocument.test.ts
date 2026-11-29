import { webcrypto } from "node:crypto";
import { afterEach, expect, test, vi } from "vitest";
import { canonicalJsonV1Bytes, type CanonicalJsonValue } from "../../../presenter/canonicalJson";
import type { WorkspaceDocument } from "../../../contracts/plugins/workspaceDocument";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";
import { ApiClientError } from "../../transport/apiClient";
import { createWorkspaceDocumentConnection } from "./workspaceDocument";

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

test("a storage refusal starts a fresh sharing review only when the operator sends again", async () => {
  vi.stubGlobal("crypto", webcrypto);
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  const actions: string[] = [];
  let reviews = 0;
  const client = { async post(path: string, options: {body: {review_id?: string}}) {
    const action = path.split("/").at(-1)!;
    actions.push(action);
    if (action === "accept") {
      expect(options.body.review_id).toBe(String(reviews));
      if (reviews === 1) throw new ApiClientError("Unavailable", "http", 503, "workspace_review_storage_unavailable");
      return { grant: null };
    }
    const review = { review_id: String(++reviews), profile: "agent", conversation: "chat", revision: "1",
      document: null, recipients: ["Local model"], new_recipients: ["Local model"] };
    const hash = await crypto.subtle.digest("SHA-256", canonicalJsonV1Bytes(review));
    return { review, fingerprint: Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, "0")).join("") };
  }} as unknown as TrustedRouteClient;
  const host = createWorkspaceDocumentConnection(client, () => ({}), async () => "test signature");
  const selection = { preset_id: "agent", expected_revision: "1", computer_allowance: 1, delegation_lifetime_seconds: 30 };
  await expect(host.prepare("chat", selection, true)).rejects.toMatchObject({
    kind: "invalid_request", status: undefined, detailCode: "workspace_review_storage_unavailable",
  });
  expect(actions).toEqual(["review", "accept"]);
  expect(await host.prepare("chat", selection, true)).toBeUndefined();
  expect(actions).toEqual(["review", "accept", "review", "accept"]);
  expect(confirm).toHaveBeenCalledTimes(2);
});

test("cancelling sends no signed approval, then one review covers the same window and recipients", async () => {
  vi.stubGlobal("crypto", webcrypto);
  const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValue(true);
  const chat = "d8000000-0000-4000-8000-000000000007";
  const secondChat = "d8000000-0000-4000-8000-000000000008";
  const firstMount = crypto.randomUUID();
  const requests: string[] = [];
  const sign = vi.fn(async () => "test signature");
  const client = { async post(path: string, options: { body: Record<string, unknown>; signal?: AbortSignal }) {
    const action = path.split("/").at(-1)!;
    requests.push(action);
    if (action === "conversation") {
      const window = options.body.document as { mount: string };
      return { session_id: window.mount === firstMount ? chat : secondChat, title: "Board Studio · Unsaved scene" };
    }
    if (action === "retire") return {};
    const session = path.split("/")[4];
    if (action === "accept") return { grant: session === chat ? "first grant" : "second grant" };
    if (action === "close") return {};
    if (action === "poll") return new Promise((_, reject) => options.signal?.addEventListener("abort", () => reject()));
    const review = {
      review_id: "test review", conversation: session, profile: "agent", revision: "1",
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
    }, mountId: firstMount, epoch: 1, label: "Unsaved scene", signal: new AbortController().signal, detach: vi.fn(),
  } as unknown as WorkspaceDocument;
  const selection = { preset_id: "agent", expected_revision: "1", computer_allowance: 1, delegation_lifetime_seconds: 30 };
  expect(await host.prepare("ordinary", selection)).toBeUndefined();
  expect(requests).toEqual([]);
  const [first, same] = await Promise.all([host.open(doc), host.open(doc)]);
  expect(first).toEqual(same);
  expect(first.sessionId).toBe(chat);
  expect(() => host.requireStandaloneChat(chat)).toThrow("Choose an Agent profile");
  await expect(host.prepare(chat, selection)).rejects.toMatchObject({ detailCode: "workspace_review_cancelled" });
  expect(requests).toEqual(["conversation", "review"]);
  expect(sign).not.toHaveBeenCalled();
  const submissions = await Promise.all([host.prepare(chat, selection), host.prepare(chat, selection)]);
  expect(submissions).toEqual(["first grant", "first grant"]);
  expect(confirm.mock.calls.at(-1)?.[0]).toContain("history with these new recipients?");
  expect(confirm.mock.calls.at(-1)?.[0]).toContain("Hosted model");
  expect(confirm.mock.calls.at(-1)?.[0]).toContain("“Unsaved scene” in Board Studio");
  expect(await host.prepare(chat, selection)).toBe("first grant");
  expect(sign).toHaveBeenCalledTimes(1);
  expect(requests).toEqual(["conversation", "review", "review", "accept", "poll"]);
  const otherWindow = new AbortController();
  const other = { ...doc, mountId: crypto.randomUUID(), signal: otherWindow.signal, detach: vi.fn() };
  expect((await host.open(other)).sessionId).toBe(secondChat);
  expect(await host.prepare(secondChat, selection)).toBe("second grant");
  otherWindow.abort();
  expect(other.detach).toHaveBeenCalledOnce();
  const count = requests.length;
  expect((await host.open(doc)).sessionId).toBe(chat);
  expect(await host.prepare(chat, selection)).toBe("first grant");
  expect(await host.prepare("ordinary", selection)).toBeUndefined();
  expect(requests).toHaveLength(count);
  expect(sign).toHaveBeenCalledTimes(2);
  host.close();
  expect(doc.detach).toHaveBeenCalledTimes(1);
  expect(requests.at(-1)).toBe("retire");
  expect(() => host.requireStandaloneChat(chat)).not.toThrow();
});
