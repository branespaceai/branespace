import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { StorageSetupChoice } from "../../../contracts/onboarding/storageSetup";
import { blank, button, deferred, disposers, input, localChoice, mount, operations, remoteChoice, type } from "./storageSetupFixtures";

const clipboardDescriptor = Object.getOwnPropertyDescriptor(navigator, "clipboard");
const choices = ["oracle", "postgresql", "mysql", "sqlserver"].map(engine => ({
  ...remoteChoice, engine, provider_id: `branespace.storage.${engine}.bundled`, label: `Test ${engine}`,
}));
let writeText: ReturnType<typeof vi.fn<(text: string) => Promise<void>>>;

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
  writeText = vi.fn<(text: string) => Promise<void>>().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
});
afterEach(() => {
  disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren();
  if (clipboardDescriptor) Object.defineProperty(navigator, "clipboard", clipboardDescriptor);
  else Reflect.deleteProperty(navigator, "clipboard");
  vi.restoreAllMocks(); vi.unstubAllGlobals();
});

async function connectionStep(choice: StorageSetupChoice = choices[0]) {
  const api = operations({ ...blank, profiles: [localChoice, choice] });
  mount(api);
  await vi.waitFor(() => expect(document.querySelector(`input[aria-label="${choice.label}"]`)).not.toBeNull());
  expect(() => button("Help & Setup")).toThrow();
  document.querySelector<HTMLInputElement>(`input[aria-label="${choice.label}"]`)!.click();
  button("Next: Connection").click();
  return api;
}

function scripts() { return Array.from(document.querySelectorAll<HTMLElement>(".storage-setup__script pre code")); }
function copyButtons() { return Array.from(document.querySelectorAll<HTMLButtonElement>('button[aria-label^="Copy SQL:"]')); }

describe("storage Help & Setup", () => {
  test.each(choices)("offers a collapsed, engine-specific accordion on the $engine connection step", async choice => {
    const api = await connectionStep(choice);
    const trigger = button("Help & Setup");
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    trigger.click();
    expect(trigger.getAttribute("aria-expanded")).toBe("true");
    expect(scripts().length).toBeGreaterThan(0);
    expect(copyButtons()).toHaveLength(scripts().length);
    expect(document.body.textContent).toContain("different strong passwords");
    trigger.click(); expect(trigger.getAttribute("aria-expanded")).toBe("false");
    expect(api.prepare).not.toHaveBeenCalled(); expect(api.testConnection).not.toHaveBeenCalled();
  });

  test("Oracle account and memory examples preserve the PDB and restart boundaries", async () => {
    await connectionStep(); button("Help & Setup").click();
    const [accounts, startup, afterRestart] = scripts().map(node => node.textContent!);
    expect(accounts.indexOf("ALTER SESSION SET CONTAINER = FREEPDB1")).toBeLessThan(accounts.indexOf("CREATE USER"));
    expect(accounts).toContain("GRANT SELECT ON SYS.V_$SYSTEM_PARAMETER TO BRANE_CORE;");
    expect(accounts).toContain("GRANT EXECUTE ON SYS.DBMS_CRYPTO TO BRANE_CORE;");
    expect(accounts).not.toMatch(/DBMS_CRYPTO TO BRANE_RUNTIME|V_\$SYSTEM_PARAMETER TO BRANE_RUNTIME|IDENTIFIED BY "admin"/);
    expect(startup).toContain("SCOPE=SPFILE SID='*'");
    expect(startup).toContain("STOP: restart the Oracle database");
    expect(startup).not.toContain("SCOPE=BOTH");
    expect(afterRestart).toContain("Run only after the database restart");
    expect(afterRestart.indexOf("ALTER SESSION SET CONTAINER = FREEPDB1")).toBeLessThan(afterRestart.indexOf("SCOPE=BOTH"));
    expect(document.body.textContent).toContain("Branespace migrations do not need to run first");
  });

  test("copies exactly the displayed SQL without submitting the form or copying entered passwords", async () => {
    const api = await connectionStep();
    type("Runtime account password", "synthetic-private-runtime"); type("Migration account password", "synthetic-private-operator");
    const store = vi.spyOn(Storage.prototype, "setItem");
    button("Help & Setup").click();
    const copy = copyButtons()[0]; expect(copy.type).toBe("button"); copy.click();
    await vi.waitFor(() => expect(document.querySelector('[role="status"]')?.textContent).toBe("Copied SQL to clipboard."));
    expect(writeText).toHaveBeenCalledExactlyOnceWith(scripts()[0].textContent);
    expect(writeText.mock.calls[0][0]).not.toContain("synthetic-private");
    expect(input("Runtime account password").value).toBe("synthetic-private-runtime");
    expect(api.prepare).not.toHaveBeenCalled(); expect(api.create).not.toHaveBeenCalled();
    expect(api.testConnection).not.toHaveBeenCalled(); expect(store).not.toHaveBeenCalled();
  });

  test.each(["denied", "unavailable"])("keeps SQL selectable and reports a %s clipboard without claiming success", async failure => {
    if (failure === "denied") writeText.mockRejectedValue(new Error("synthetic private browser failure"));
    else Object.defineProperty(navigator, "clipboard", { configurable: true, value: undefined });
    await connectionStep(); button("Help & Setup").click(); copyButtons()[0].click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Could not copy. Select the SQL and copy it manually."));
    expect(document.body.textContent).not.toContain("Copied SQL to clipboard.");
    expect(document.body.textContent).not.toContain("synthetic private browser failure");
    expect(scripts()[0].closest("pre")?.tabIndex).toBe(0);
    expect(copyButtons()[0].disabled).toBe(false);
  });

  test("does not show stale copy success after leaving the connection step", async () => {
    const pending = deferred<void>(); writeText.mockReturnValue(pending.promise);
    await connectionStep(); button("Help & Setup").click(); copyButtons()[0].click();
    expect(copyButtons()[0].disabled).toBe(true);
    button("Back").click(); pending.resolve(); await Promise.resolve();
    button("Next: Connection").click(); button("Help & Setup").click();
    expect(document.body.textContent).not.toContain("Copied SQL to clipboard.");
    expect(copyButtons()[0].disabled).toBe(false);
  });

  test("does not prescribe bundled Oracle SQL for an independently packaged adapter", async () => {
    await connectionStep({ ...choices[0], provider_id: "example.storage.oracle" });
    button("Help & Setup").click();
    expect(document.body.textContent).toContain("setup instructions supplied with this storage adapter");
    expect(scripts()).toHaveLength(0); expect(copyButtons()).toHaveLength(0);
  });

  test("SQLite gets local setup guidance on its second, review step", async () => {
    const api = operations(); mount(api);
    await vi.waitFor(() => expect(button("Next: Review")).toBeTruthy());
    button("Next: Review").click();
    await vi.waitFor(() => expect(button("Help & Setup")).toBeTruthy());
    button("Help & Setup").click();
    expect(document.body.textContent).toContain("Step 2 of 2");
    expect(document.body.textContent).toContain("SQLite needs no database server, accounts, passwords, or DBA script");
    expect(scripts()).toHaveLength(0); expect(api.create).not.toHaveBeenCalled();
  });
});
