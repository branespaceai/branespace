import { webcrypto } from "node:crypto";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { ToolPresenterDescriptor } from "../../../presenter/functionToolProof";
import { createScheduledPresentationVault } from "./scheduledPresentation";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";
import { acceptedSubmission, descriptor, id, meta, GENERATION, NOW, SESSION, TURN, ROOT_BYTES } from "./functionToolRunClient.test.fixture";

beforeEach(() => { vi.stubGlobal("crypto", webcrypto); vi.useFakeTimers(); vi.setSystemTime(new Date(NOW)); });
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });
function response() {
  return { occurrence_id: id(50), presenter: { schema_id: "agent.run.web_shell_presenter_session.v1", schema_version: 1,
    presenter_session_id: id(51), presenter_session_key: ROOT_BYTES.toString("base64url"), shell_origin: meta.shellOrigin,
    actor_id: meta.actorId, authority_scope: meta.authorityScope, issued_at: meta.issuedAt, expires_at: "2026-09-08T18:00:00Z" },
    submission: acceptedSubmission(), limits: { computer_allowance: 1, delegation_lifetime_seconds: 600 } };
}
function fixture(value = response()) {
  let current = { metadata: meta, generation: GENERATION };
  const get = vi.fn(async () => value);
  const vault = createScheduledPresentationVault({ get } as unknown as TrustedRouteClient, () => current);
  return { get, vault, replace: () => { current = { ...current, generation: id(90) }; } };
}
test("claim uses the actual browser, but keeps the exact turn's separate approval key private", async () => {
  const f = fixture();
  const claim = await f.vault.claim(SESSION, TURN);
  expect(claim?.submitted.turn.turnId).toBe(TURN);
  expect(f.get.mock.calls[0]).toEqual([`/api/v1/scheduled-tasks/presentation/${SESSION}/${TURN}`, expect.objectContaining({ headers: { "Branespace-Presenter-Session-Id": meta.presenterSessionId } })]);
  expect(f.vault.metadata(TURN)?.presenterSessionId).toBe(id(51));
  const key = await f.vault.derive({ ...descriptor, parent_presenter_session_id: id(51) } as ToolPresenterDescriptor);
  expect(key.extractable).toBe(false);
  await expect(f.vault.claim(id(99), TURN)).rejects.toThrow("mismatch");
  f.replace();
  expect(f.vault.metadata(TURN)).toBeUndefined();
  await expect(f.vault.derive({ ...descriptor, parent_presenter_session_id: id(51) } as ToolPresenterDescriptor)).rejects.toThrow("unavailable");
});
test.each(["turn", "scope", "origin", "expired"])("rejects a foreign or stale %s credential before retaining custody", async kind => {
  const value = response();
  if (kind === "turn") value.submission.turn.turn_id = id(90);
  if (kind === "scope") value.presenter.authority_scope = "app_home:/other";
  if (kind === "origin") value.presenter.shell_origin = "http://127.0.0.1:1";
  if (kind === "expired") value.presenter.expires_at = "2026-09-08T10:00:01Z";
  const f = fixture(value);
  await expect(f.vault.claim(SESSION, TURN)).rejects.toThrow();
  expect(f.vault.metadata(TURN)).toBeUndefined();
});
test("a browser change while the response is in flight cannot acquire the key", async () => {
  const f = fixture();
  let deliver!: (value: ReturnType<typeof response>) => void;
  f.get.mockImplementation(() => new Promise(resolve => { deliver = resolve; }));
  const pending = f.vault.claim(SESSION, TURN);
  f.replace(); deliver(response());
  await expect(pending).rejects.toThrow("changed");
  expect(f.vault.metadata(TURN)).toBeUndefined();
});
