import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { OpenRoutingProfileDetails, RoutingProfileDetailsRequest } from "../../contracts/routing/profileNavigation";
import type { RoutingProfileOperations } from "../../contracts/routing/routingProfiles";
import { ProductSurfaceHost } from "./SurfaceHost";

const captured = vi.hoisted(() => ({ workspace: undefined as Record<string, unknown> | undefined, settings: undefined as Record<string, unknown> | undefined }));
vi.mock("../workspace/composition/ShellCompositionWorkspace", () => ({ ShellCompositionWorkspace: (props: Record<string, unknown>) => {
  captured.workspace = props; const node = document.createElement("textarea"); node.value = "Keep this draft"; node.dataset.workspace = ""; return node;
} }));
vi.mock("../system/composition/SystemSurface", () => ({ SystemSurface: (props: Record<string, unknown>) => {
  captured.settings = props; const node = document.createElement("button"); node.textContent = "Close settings"; node.onclick = () => (props.onClose as () => void)(); return node;
} }));
const disposers: (() => void)[] = [];
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); window.localStorage.clear(); captured.workspace = undefined; captured.settings = undefined; });
const target: RoutingProfileDetailsRequest = { profileId: "router-profile", expectedRevision: "router-r1" };
const empty = { agenticHost: undefined, onboarding: undefined, pluginLifecycle: undefined, pluginRegistries: undefined, pluginSettings: undefined };
function close() { [...document.body.querySelectorAll<HTMLButtonElement>("button")].find(item => item.textContent === "Close settings")!.click(); }
function mount(extra: Partial<Parameters<typeof ProductSurfaceHost>[0]> = {}) {
  const host = document.createElement("div"); document.body.append(host); disposers.push(render(() => ProductSurfaceHost({ ...empty, ...extra }), host));
  return { host, open: captured.workspace!.onOpenRoutingProfileDetails as OpenRoutingProfileDetails };
}
describe("composer navigation to routing access", () => {
  test("opens the exact router revision and retains the mounted composer draft", async () => {
    const { host, open } = mount(); const draft = host.querySelector<HTMLTextAreaElement>("[data-workspace]")!;
    const completion = open(target);
    const request = captured.settings?.sectionRequest as { routingDetails: RoutingProfileDetailsRequest };
    expect(request.routingDetails).toEqual(target); expect(request.routingDetails).not.toBe(target);
    close(); await expect(completion).resolves.toBe("closed");
    expect(host.querySelector("[data-workspace]")).toBe(draft); expect(draft.value).toBe("Keep this draft");
  });
  test("superseded navigation and replaced authority cannot confirm the old review", async () => {
    const firstOperations = {} as RoutingProfileOperations;
    const [operations, setOperations] = createSignal(firstOperations);
    const host = document.createElement("div"); document.body.append(host);
    disposers.push(render(() => ProductSurfaceHost({ ...empty, get routingProfiles() { return operations(); } }), host));
    const open = captured.workspace!.onOpenRoutingProfileDetails as OpenRoutingProfileDetails;
    const first = open(target); const second = open({ ...target, profileId: "router-two" });
    await expect(first).resolves.toBe("cancelled");
    setOperations({} as RoutingProfileOperations); close(); await expect(second).resolves.toBe("cancelled");
  });
});
