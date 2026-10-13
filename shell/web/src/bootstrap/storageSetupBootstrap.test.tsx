import { afterEach, describe, expect, test, vi } from "vitest";
const mocks = vi.hoisted(() => ({ redeem: vi.fn(), normal: vi.fn(), dispose: vi.fn(), operations: { marker: "setup-only" } }));
vi.mock("../bridge/onboarding/storageSetupAuthority", () => ({ redeemStorageSetupAuthority: mocks.redeem }));
vi.mock("../bridge/onboarding/storageSetupClient", () => ({ createStorageSetupOperations: () => mocks.operations }));
vi.mock("./trustedShellBootstrap", () => ({ bootstrapShellSession: mocks.normal }));
vi.mock("../host/system/storage/StorageSetup", () => ({ StorageSetup: (props: { operations?: unknown }) => <div data-setup>{props.operations ? "authorized" : "native-reopen"}</div> }));
import { startStorageSetup } from "./storageSetupBootstrap";
afterEach(() => { document.body.replaceChildren(); vi.clearAllMocks(); });
describe("separate storage setup entry", () => {
  test("renders setup after one exchange without normal Shell bootstrap", async () => {
    document.body.innerHTML = '<div id="root"><div data-shell-bootstrap-loading>Opening…</div></div>';
    mocks.redeem.mockResolvedValue({ dispose: mocks.dispose });
    await startStorageSetup({ state: "captured", consume: () => "synthetic" });
    expect(document.querySelector("[data-setup]")?.textContent).toBe("authorized");
    expect(mocks.redeem).toHaveBeenCalledOnce(); expect(mocks.normal).not.toHaveBeenCalled();
  });
  test("lost or absent authority shows native re-open without automatic exchange replay", async () => {
    document.body.innerHTML = '<div id="root"></div>';
    mocks.redeem.mockRejectedValue(new Error("synthetic missing authority"));
    await startStorageSetup({ state: "absent" });
    expect(document.querySelector("[data-setup]")?.textContent).toBe("native-reopen");
    expect(mocks.redeem).toHaveBeenCalledOnce(); expect(mocks.normal).not.toHaveBeenCalled();
  });
});
