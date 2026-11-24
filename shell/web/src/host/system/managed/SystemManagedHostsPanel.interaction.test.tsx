import { createSignal, type JSX } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { CoreStorageInfo, CoreStorageOperations } from "../../../contracts/onboarding/coreStorage";
import type { ManagedContextOperations } from "../../../contracts/onboarding/managedContexts";
import { SystemManagedHostsPanel } from "./SystemManagedHostsPanel";
import { SystemDatabasePanel } from "./SystemDatabasePanel";
import { SystemBraneIdPanel } from "./SystemBraneIdPanel";

const id = "10000000-0000-4000-8000-000000000001";
const info: CoreStorageInfo = {
  engine: "oracle", provider_id: "fixture.oracle", profile: "personal-core.v1", available: true,
  home: "/private/example core", store_id: id, history_id: id, selection_revision: 2,
  details: [{ label: "Database host", value: "localhost", help: "The database server." },
    { label: "Oracle SID", value: "FREE", help: "" }],
};
const disposers: (() => void)[] = [];
beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
});
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); Reflect.deleteProperty(navigator, "clipboard"); vi.restoreAllMocks(); vi.unstubAllGlobals(); });
function mount(component: () => JSX.Element) {
  const element = document.createElement("div"); document.body.append(element); disposers.push(render(component, element));
}
function button(label: string) {
  const result = [...document.querySelectorAll<HTMLButtonElement>("button")].find(el => el.textContent?.trim() === label || el.getAttribute("aria-label") === label);
  if (!result) throw new Error(`Missing button: ${label}`);
  return result;
}

function openManualCommands() {
  button("Storage updates").click();
  button("Manual maintenance commands").click();
}

describe("Managed Hosts settings", () => {
  test("standard tabs defer the database read until selected and preserve the host selector mount", async () => {
    const inspect = vi.fn<CoreStorageOperations["inspect"]>().mockResolvedValue(info);
    const selector = vi.fn();
    mount(() => <SystemManagedHostsPanel storage={{ inspect }} active onOpenRegistries={vi.fn()} onWorkspaceSelectorMount={selector} />);
    expect(button("Hosts").getAttribute("aria-selected")).toBe("true");
    expect(inspect).not.toHaveBeenCalled(); expect(selector).toHaveBeenCalledTimes(1);
    button("Database").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Connection verified"));
    expect(inspect).toHaveBeenCalledTimes(1);
    expect(document.querySelector('[aria-label="Database connection details"]')).toBeNull();
    const details = button("Connection details"), updates = button("Storage updates");
    expect(details.getAttribute("aria-expanded")).toBe("false");
    expect(updates.getAttribute("aria-expanded")).toBe("false");
    expect(document.getElementById(updates.getAttribute("aria-describedby")!)?.textContent).toContain("Review storage…");
    expect(document.body.textContent).not.toContain("storage-maintain");
    details.focus(); details.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    expect(document.querySelector('[aria-label="Database connection details"]')?.textContent).toContain("Oracle SIDFREE");
    expect(button("About Database host").getAttribute("aria-describedby")).toBeTruthy();
    updates.focus(); updates.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    expect(document.body.textContent).toContain("Review storage maintenance…");
    expect(document.body.textContent).toContain("Apply storage update");
    expect(document.body.textContent).toContain("--storage-setup");
    expect(document.body.textContent).not.toContain("storage-maintain");
    expect(document.querySelector('a[href*="/storage-setup"]')).toBeNull();
    expect([...document.querySelectorAll("button")].some(el => el.textContent === "Apply storage update")).toBe(false);
    updates.dispatchEvent(new KeyboardEvent("keydown", { key: " ", bubbles: true, cancelable: true }));
    expect(updates.getAttribute("aria-expanded")).toBe("false");
    expect(details.getAttribute("aria-expanded")).toBe("true");
    button("Hosts").click();
    expect(selector).toHaveBeenCalledTimes(1);
  });

  test("leaving Database aborts inspection and ignores late success", async () => {
    const [active, setActive] = createSignal(true);
    let finish!: (value: CoreStorageInfo) => void;
    const inspect = vi.fn<CoreStorageOperations["inspect"]>(() => new Promise(resolve => { finish = resolve; }));
    mount(() => <SystemDatabasePanel operations={{ inspect }} active={active()} />);
    expect(document.body.textContent).toContain("Checking this Core’s database");
    const signal = inspect.mock.calls[0]![0]!.signal!;
    setActive(false); expect(signal.aborted).toBe(true);
    finish(info); await Promise.resolve();
    expect(document.body.textContent).not.toContain("Connection verified");
    expect(document.body.textContent).not.toContain("Checked at");
  });

  test("the desktop update path stays available when the running database cannot be inspected", () => {
    mount(() => <SystemDatabasePanel active />);
    expect(button("Check database").disabled).toBe(true);
    expect(document.body.textContent).not.toContain("Connection verified");
    button("Storage updates").click();
    expect(document.body.textContent).toContain("Review storage maintenance…");
    expect(document.body.textContent).toContain("--storage-setup");
    expect(document.body.textContent).not.toContain("Manual maintenance commands");
  });

  test("maintenance commands preserve the selected home and the copied walkthrough includes stop, restart and verification", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    const inspect = vi.fn<CoreStorageOperations["inspect"]>().mockResolvedValue({ ...info, home: "/private/user's $(example) core" });
    mount(() => <SystemDatabasePanel operations={{ inspect }} active />);
    await vi.waitFor(() => expect(document.body.textContent).toContain("Connection verified"));
    openManualCommands();
    const quotedHome = "'/private/user'\\''s $(example) core'";
    button("Copy maintenance command").click();
    await vi.waitFor(() => expect(writeText).toHaveBeenLastCalledWith(`branespace storage-maintain --home ${quotedHome}`));
    button("Copy shutdown command").click();
    await vi.waitFor(() => expect(writeText).toHaveBeenLastCalledWith(`branespace shell shutdown --home ${quotedHome}`));
    button("Copy open command").click();
    await vi.waitFor(() => expect(writeText).toHaveBeenLastCalledWith(`branespace shell open --home ${quotedHome}`));
    document.querySelector<HTMLInputElement>('input[type="radio"][value="source"]')!.click();
    expect(document.body.textContent).not.toContain("Copy shutdown command");
    button("Copy maintenance command").click();
    await vi.waitFor(() => expect(writeText).toHaveBeenLastCalledWith(`.venv/bin/python -m branespace storage-maintain --home ${quotedHome}`));
    button("Copy walkthrough").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Walkthrough copied"));
    const guide = writeText.mock.lastCall![0] as string;
    expect(guide).toContain("Control + C");
    expect(guide).toContain(`.venv/bin/python -m branespace storage-maintain --home ${quotedHome}`);
    expect(guide).toContain("Core storage maintenance settled");
    expect(guide).toContain("same launcher and complete command you used before");
    expect(guide).toContain("original serve or shell launch command");
    expect(guide).toContain("Check database");
    expect(guide).toContain("If maintenance is interrupted");
    expect(guide).not.toContain("shell shutdown");
    expect(inspect).toHaveBeenCalledTimes(1);
  });

  test.each(["macos", "linux", "windows"])("installed %s instructions exclude development steps and retain the exact database selection", async platform => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    const inspect = vi.fn<CoreStorageOperations["inspect"]>().mockResolvedValue(info);
    mount(() => <SystemDatabasePanel operations={{ inspect }} active />);
    await vi.waitFor(() => expect(document.body.textContent).toContain("Connection verified"));
    openManualCommands();
    document.querySelector<HTMLInputElement>(`input[value="${platform}"]`)!.click();
    const developerLanguage = /\bIDE\b|\bdevelopment\b|\bSDK\b|R&D|source checkout|repository root|\bVite\b|\bnpm\b|\.venv|virtual environment|activate[^.]*Python environment/i;
    expect(document.body.textContent).not.toMatch(developerLanguage);
    expect(button("Copy walkthrough").dataset.variant).toBe("primary");
    expect(button("Copy maintenance command").dataset.variant).toBe("secondary");
    button("Copy walkthrough").click();
    await vi.waitFor(() => expect(writeText).toHaveBeenCalledOnce());
    const guide = writeText.mock.lastCall![0] as string;
    expect(guide).not.toMatch(developerLanguage);
    expect(guide).toContain(`Core home: ${info.home}`);
    expect(guide).toContain(`Database provider: ${info.provider_id}`);
    expect(guide).toContain("no simplified start command");
    expect(guide).toContain("leave Core running");
    expect(guide).toContain("Wait for the launcher to exit completely");
    expect(guide).toContain("branespace shell launch command again with the same release files and options");
    expect(guide).toContain(`branespace shell open --home '${info.home}'`);
    expect(guide).toContain(`branespace shell pair --home '${info.home}'`);
    expect(guide).toContain("Connection verified");
    expect(guide).not.toMatch(/branespace (?:start|restart|service)\b|brew services/i);
    expect(inspect).toHaveBeenCalledTimes(1);
    expect(button("Copy maintenance command").disabled).toBe(platform === "windows");
    expect(button("Copy shutdown command").disabled).toBe(platform === "windows");
    expect(button("Copy open command").disabled).toBe(platform === "windows");
    document.querySelector<HTMLInputElement>('input[value="source"]')!.click();
    expect(document.body.textContent).toContain("Python command");
    expect(document.body.textContent).toContain("same Python executable as your usual launch command");
    expect(document.body.textContent).not.toMatch(/\bIDE\b|\bVite\b|\bdevelopment\b|\bSDK\b|R&D/i);
    expect(document.body.textContent).not.toContain("Keep your launch instructions");
    document.querySelector<HTMLInputElement>('input[value="cli"]')!.click();
    expect(document.body.textContent).not.toMatch(developerLanguage);
    expect(document.body.textContent).not.toContain("Walkthrough copied");
  });

  test("a blocked clipboard keeps maintenance instructions available and permits retry", async () => {
    const writeText = vi.fn().mockRejectedValueOnce(new Error("private clipboard details")).mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    mount(() => <SystemDatabasePanel operations={{ inspect: async () => info }} active />);
    await vi.waitFor(() => expect(document.body.textContent).toContain("Connection verified"));
    openManualCommands(); button("Copy walkthrough").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("copy them manually"));
    expect(document.body.textContent).not.toContain("private clipboard details");
    expect(document.body.textContent).toContain("Start Core again");
    expect(button("Copy walkthrough").disabled).toBe(false);
    button("Copy walkthrough").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Walkthrough copied"));
    expect(document.body.textContent).not.toContain("copy them manually");
  });

  test("host OS changes terminal instructions and Windows remains an explicit PowerShell preview", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    const home = "C:\\Users\\O'Brien\\brane home";
    mount(() => <SystemDatabasePanel operations={{ inspect: async () => ({ ...info, home }) }} active />);
    await vi.waitFor(() => expect(document.body.textContent).toContain("Connection verified"));
    openManualCommands();
    document.querySelector<HTMLInputElement>('input[value="macos"]')!.click();
    expect(document.body.textContent).toContain("Command + Space");
    document.querySelector<HTMLInputElement>('input[value="linux"]')!.click();
    expect(document.body.textContent).toContain("On Linux, open Terminal");
    expect(document.body.textContent).not.toContain("Command + Space");
    document.querySelector<HTMLInputElement>('input[value="windows"]')!.click();
    document.querySelector<HTMLInputElement>('input[value="source"]')!.click();
    expect(document.body.textContent).toContain("PowerShell, not Command Prompt");
    expect(document.body.textContent).toContain("not available on Windows in this Core build yet");
    expect(document.body.textContent).toContain(".\\.venv\\Scripts\\python.exe -m branespace storage-maintain --home 'C:\\Users\\O''Brien\\brane home'");
    expect(button("Copy maintenance command").disabled).toBe(true);
    button("Copy walkthrough").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Walkthrough copied"));
    expect(writeText.mock.lastCall![0]).toContain("Host operating system: Windows");
    expect(writeText.mock.lastCall![0]).toContain("not available on Windows in this Core build yet");
    document.querySelector<HTMLInputElement>('input[value="linux"]')!.click();
    expect(button("Copy maintenance command").disabled).toBe(false);
    expect(document.body.textContent).not.toContain("Walkthrough copied");
  });

  test("a failed check clears previous health and offers a visible retry", async () => {
    const inspect = vi.fn<CoreStorageOperations["inspect"]>().mockResolvedValueOnce(info).mockRejectedValueOnce(new Error("raw sensitive failure"));
    mount(() => <SystemDatabasePanel operations={{ inspect }} active />);
    await vi.waitFor(() => expect(document.body.textContent).toContain("Connection verified"));
    button("Check database").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Database details could not be checked"));
    expect(document.body.textContent).not.toContain("Connection verified");
    expect(document.body.textContent).not.toContain("raw sensitive failure");
    expect(button("Check database").disabled).toBe(false);
    expect(button("Check database").dataset.variant).toBe("secondary");
  });

  test("unreachable storage shows its configuration without claiming a verified connection", async () => {
    mount(() => <SystemDatabasePanel operations={{ inspect: async () => ({ ...info, available: false }) }} active />);
    await vi.waitFor(() => expect(document.body.textContent).toContain("Connection unavailable"));
    button("Connection details").click();
    expect(document.body.textContent).toContain("Oracle SIDFREE");
    expect(document.body.textContent).not.toContain("Connection verified");
  });

  test("braneID distinguishes optional identity, managed sign-in and website links", async () => {
    const hosts = vi.fn(), registries = vi.fn();
    const operations = { list: vi.fn().mockResolvedValue([]) } as unknown as ManagedContextOperations;
    mount(() => <SystemBraneIdPanel operations={operations} active onOpenHosts={hosts} onOpenRegistries={registries} />);
    await vi.waitFor(() => expect(document.body.textContent).toContain("No workspaces connected to an identity service"));
    expect(document.body.textContent).toContain("Personal Branespace works without a braneID account");
    expect(document.body.textContent).not.toContain("Local development");
    expect(document.querySelector('a[href="http://127.0.0.1:5181/sign-in"]')).toBeNull();
    const link = document.querySelector<HTMLAnchorElement>('a[href="https://id.branespace.ai"]')!;
    expect(link.rel).toBe("noopener noreferrer"); expect(link.target).toBe("_blank");
    button("Manage workspaces").click(); expect(hosts).toHaveBeenCalledOnce();
    button("Plugin registries").click(); expect(registries).toHaveBeenCalledOnce();
  });

  test("untrusted issuer text never becomes a script or credential-bearing link", async () => {
    const operations = { list: vi.fn().mockResolvedValue([
      { state: "active", configuration: { service_origin: "https://host.example", issuer: "javascript:alert(1)" } },
      { state: "active", configuration: { service_origin: "https://host.example", issuer: "https://user:password@id.example" } },
      { state: "active", configuration: { service_origin: "https://host.example", issuer: "https://id.example/company" } },
    ]) } as unknown as ManagedContextOperations;
    mount(() => <SystemBraneIdPanel operations={operations} active onOpenHosts={vi.fn()} onOpenRegistries={vi.fn()} />);
    await vi.waitFor(() => expect(document.querySelectorAll('a[href="https://id.example/company"]').length).toBe(1));
    expect(document.querySelector('a[href^="javascript:"]')).toBeNull();
    expect(document.querySelector('a[href*="password"]')).toBeNull();
    expect(document.body.textContent).not.toContain("user:password");
  });
});
