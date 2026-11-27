import { afterEach, expect, test, vi } from "vitest";
import { captureAndScrubUpdateRecoveryFragment } from "../../../../bootstrap/launchFragment";
import { startUpdateRecovery } from "./UpdateRecovery";

const requestId = "0efdef73-278a-47b3-8ad6-1a72b9d556aa";
const claim = "A".repeat(43);
const token = "B".repeat(42) + "A";
const disposers: Array<() => void> = [];

function fragment(raw: string) {
  const history = { state: null, replaceState: vi.fn() };
  const captured = captureAndScrubUpdateRecoveryFragment({
    pathname: "/plugin-update-recovery", search: "", hash: raw,
  }, history, "Branespace");
  expect(history.replaceState).toHaveBeenCalledWith(null, "Branespace", "/plugin-update-recovery");
  return captured;
}

function response(value: unknown) {
  return new Response(JSON.stringify(value), { headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } });
}

afterEach(() => {
  for (const dispose of disposers.splice(0)) dispose();
  document.body.replaceChildren();
  vi.unstubAllGlobals();
});

test("a fresh browser can open the exact update without starting or resuming work", async () => {
  document.body.innerHTML = '<div id="root"></div>';
  const urls: string[] = [];
  const stopId = "51caa7bc-ed09-479d-9983-140d84db84d9";
  const fetcher = vi.fn<typeof fetch>(async (path, init) => {
    urls.push(String(path));
    expect(init?.credentials).toBe("omit");
    expect(init?.redirect).toBe("error");
    const header = new Headers(init?.headers).get("Authorization");
    if (String(path).endsWith("/claim")) {
      expect(header).toBe("Bearer " + claim);
      return response({ request_id: requestId, monitor_token: token, plugin_id: "ai.test.cutroom", version: "0.8.0" });
    }
    expect(String(path)).toContain("/record-preparation/status");
    expect(header).toBe("Bearer " + token);
    return response({ request_id: requestId, phase: "stopped", completed: null, total: null,
      attempt_id: null, resume_id: stopId, stop_requested: false });
  });
  vi.stubGlobal("fetch", fetcher);
  disposers.push(startUpdateRecovery(fragment("#branespace_update_recovery=" + claim)));
  await vi.waitFor(() => expect(document.body.textContent).toContain("Resume update"));
  expect(document.body.textContent).toContain("ai.test.cutroom");
  expect(urls.length).toBe(2);
  expect(urls.every(url => !url.includes(claim) && !url.includes(token))).toBe(true);
  window.dispatchEvent(new Event("pagehide"));
  expect(document.body.textContent).not.toContain("Resume update");
});

test("invalid or expired native links offer desktop recovery without retrying a claim", async () => {
  document.body.innerHTML = '<div id="root"></div>';
  const fetcher = vi.fn<typeof fetch>(async () => new Response(null, { status: 401 }));
  vi.stubGlobal("fetch", fetcher);
  let dispose = startUpdateRecovery(fragment("#branespace_handoff=" + claim));
  expect(document.body.textContent).toContain("new recovery link");
  expect(fetcher).not.toHaveBeenCalled();
  dispose();
  dispose = startUpdateRecovery(fragment("#branespace_update_recovery=" + claim));
  disposers.push(dispose);
  await vi.waitFor(() => expect(document.body.textContent).toContain("new recovery link"));
  expect(fetcher).toHaveBeenCalledTimes(1);
});
