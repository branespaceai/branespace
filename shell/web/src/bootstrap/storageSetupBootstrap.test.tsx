import { afterEach, describe, expect, test, vi } from "vitest";
const mocks = vi.hoisted(() => {
  const dispose = vi.fn(); const operations = { marker: "setup-only", dispose };
  return { redeem: vi.fn(), normal: vi.fn(), dispose, operations, create: vi.fn(() => operations) };
});
vi.mock("../bridge/onboarding/storageSetupAuthority", () => ({ redeemStorageSetupAuthority: mocks.redeem }));
vi.mock("../bridge/onboarding/storageSetupClient", () => ({ createStorageSetupOperations: mocks.create }));
vi.mock("./trustedShellBootstrap", () => ({ bootstrapShellSession: mocks.normal }));
vi.mock("../host/system/storage/StorageSetup", () => ({ StorageSetup: (props: { operations?: unknown }) => <div data-setup>{props.operations ? "authorized" : "native-reopen"}</div> }));
import { startStorageSetup } from "./storageSetupBootstrap";
const roots: (() => void)[] = [];
afterEach(() => { roots.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); vi.clearAllMocks(); });
describe("separate storage setup entry", () => {
  test("renders setup after one exchange without normal Shell bootstrap", async () => {
    document.body.innerHTML = '<div id="root"><div data-shell-bootstrap-loading>Opening…</div></div>';
    mocks.redeem.mockResolvedValue({ dispose: mocks.dispose });
    roots.push(await startStorageSetup({ state: "captured", consume: () => "synthetic" }));
    expect(document.querySelector("[data-setup]")?.textContent).toBe("authorized");
    expect(mocks.redeem).toHaveBeenCalledOnce(); expect(mocks.normal).not.toHaveBeenCalled();
  });
  test("the stable setup root retires its session on real teardown", async () => {
    document.body.innerHTML = '<div id="root"></div>';
    mocks.redeem.mockResolvedValue({ dispose: mocks.dispose });
    const dispose = await startStorageSetup({ state: "captured", consume: () => "synthetic" });
    roots.push(dispose); expect(mocks.dispose).not.toHaveBeenCalled();
    dispose(); expect(mocks.dispose).toHaveBeenCalledOnce();
    window.dispatchEvent(new Event("pagehide")); expect(mocks.dispose).toHaveBeenCalledOnce();
  });
  test("pagehide retires authority and leaves no authorized view for browser history", async () => {
    document.body.innerHTML = '<div id="root"></div>';
    mocks.redeem.mockResolvedValue({ dispose: mocks.dispose });
    roots.push(await startStorageSetup({ state: "captured", consume: () => "synthetic" }));
    window.dispatchEvent(new Event("pagehide"));
    expect(mocks.dispose).toHaveBeenCalledOnce();
    expect(document.querySelector("[data-setup]")?.textContent).toBe("native-reopen");
    window.dispatchEvent(new Event("pageshow"));
    expect(document.querySelector("[data-setup]")?.textContent).toBe("native-reopen");
    expect(mocks.redeem).toHaveBeenCalledOnce();
  });
  test("pagehide before handoff settlement disposes late proof without rendering an authorized view", async () => {
    document.body.innerHTML = '<div id="root"></div>';
    let release!: (authority: { dispose: () => void }) => void;
    const lateDispose = vi.fn();
    mocks.redeem.mockReturnValue(new Promise(resolve => { release = resolve; }));
    const pending = startStorageSetup({ state: "captured", consume: () => "synthetic" });
    window.dispatchEvent(new Event("pagehide"));
    release({ dispose: lateDispose }); roots.push(await pending);
    expect(lateDispose).toHaveBeenCalledOnce(); expect(mocks.create).not.toHaveBeenCalled();
    expect(document.querySelector("[data-setup]")?.textContent).toBe("native-reopen");
    window.dispatchEvent(new Event("pageshow"));
    expect(document.querySelector("[data-setup]")?.textContent).toBe("native-reopen");
    expect(mocks.redeem).toHaveBeenCalledOnce();
  });
  test("lost or absent authority shows native re-open without automatic exchange replay", async () => {
    document.body.innerHTML = '<div id="root"></div>';
    mocks.redeem.mockRejectedValue(new Error("synthetic missing authority"));
    roots.push(await startStorageSetup({ state: "absent" }));
    expect(document.querySelector("[data-setup]")?.textContent).toBe("native-reopen");
    expect(mocks.redeem).toHaveBeenCalledOnce(); expect(mocks.normal).not.toHaveBeenCalled();
  });
});
