// @vitest-environment jsdom
import { createSignal, onCleanup } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";

import type { RunRequestControlsSource } from "../../../contracts/agents/runRequestControls";

const captured = vi.hoisted(() => ({ profiles: undefined as Record<string, unknown> | undefined, mounts: 0, disposals: 0 }));
vi.mock("../profiles/catalog/SystemProfilesPanel", () => ({ SystemProfilesPanel: (props: Record<string, unknown>) => {
  captured.profiles = props;
  captured.mounts += 1;
  onCleanup(() => { captured.disposals += 1; });
  return document.createElement("input");
} }));
vi.mock("../../../bridge/plugins/pluginSystemClient", () => ({
  fetchActivatedSettingsCatalog: vi.fn().mockRejectedValue(new Error("No catalog fixture")),
  fetchContractProfiles: vi.fn().mockRejectedValue(new Error("No catalog fixture")),
  fetchPluginInventory: vi.fn().mockRejectedValue(new Error("No catalog fixture")),
}));
import { SystemSurface } from "./SystemSurface";

vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} unobserve() {} });

let dispose: (() => void) | undefined;
afterEach(() => { dispose?.(); dispose = undefined; captured.profiles = undefined; captured.mounts = captured.disposals = 0; document.body.replaceChildren(); });

test("Profiles receives the exact shared defaults source and module-navigation callback", () => {
  const first = source(7);
  const next = source(11);
  const [defaults, setDefaults] = createSignal<RunRequestControlsSource | undefined>(first);
  const navigate = vi.fn();
  const host = document.createElement("div");
  document.body.append(host);
  dispose = render(() => <SystemSurface pluginSettings={undefined} pluginLifecycle={undefined}
    sectionRequest={{ id: 1, section: "profiles" }}
    runControls={defaults()} onOpenRunControls={navigate} />, host);
  expect(captured.profiles?.runControls).toBe(first);
  expect(captured.profiles?.onOpenRunControls).toBe(navigate);
  (captured.profiles?.onOpenRunControls as () => void)();
  expect(navigate).toHaveBeenCalledOnce();
  setDefaults(undefined);
  expect(captured.profiles?.runControls).toBeUndefined();
  setDefaults(next);
  expect(captured.profiles?.runControls).toBe(next);
  for (const current of [first, next]) {
    expect(current.getSnapshot).not.toHaveBeenCalled();
    expect(current.refresh).not.toHaveBeenCalled();
    expect(current.subscribe).not.toHaveBeenCalled();
  }
});

test("Profiles gets no substituted defaults or navigation when bindings are unavailable", () => {
  const host = document.createElement("div");
  document.body.append(host);
  dispose = render(() => <SystemSurface pluginSettings={undefined} pluginLifecycle={undefined}
    sectionRequest={{ id: 1, section: "profiles" }} />, host);
  expect(captured.profiles?.runControls).toBeUndefined();
  expect(captured.profiles?.onOpenRunControls).toBeUndefined();
});

test("first opening uses current bindings and later hiding preserves drafts and authority updates", () => {
  const [visible, setVisible] = createSignal(false);
  const [defaults, setDefaults] = createSignal<RunRequestControlsSource | undefined>(source(7));
  const [section, setSection] = createSignal<"profiles" | "health">("profiles");
  const host = document.createElement("div"); document.body.append(host);
  dispose = render(() => <SystemSurface pluginSettings={undefined} pluginLifecycle={undefined}
    visible={visible()} runControls={defaults()} sectionRequest={{ id: section() === "profiles" ? 1 : 2, section: section() }} />, host);
  expect(captured.mounts).toBe(0);
  const current = source(11);
  setDefaults(current);
  setVisible(true);
  expect(captured.profiles?.runControls).toBe(current);
  expect(captured.mounts).toBe(1);
  const draft = host.querySelector<HTMLInputElement>("#system-panel-profiles input")!;
  draft.value = "Unsaved Profile";
  setVisible(false);
  setDefaults(undefined);
  expect(captured.profiles?.runControls).toBeUndefined();
  setSection("health"); setVisible(true); setSection("profiles");
  expect(host.querySelector("#system-panel-profiles input")).toBe(draft);
  expect(draft.value).toBe("Unsaved Profile");
  expect(captured.mounts).toBe(1);
  expect(captured.disposals).toBe(0);
  dispose(); dispose = undefined;
  expect(captured.disposals).toBe(1);
});

function source(revision: number) {
  return {
    getSnapshot: vi.fn(() => ({ revision, policyRevision: revision, selectionRevision: revision, controls: {
      computerAllowance: revision, delegationLifetimeSeconds: 600, responseOperators: null,
    } })),
    refresh: vi.fn<RunRequestControlsSource["refresh"]>(),
    subscribe: vi.fn<RunRequestControlsSource["subscribe"]>(),
  } satisfies RunRequestControlsSource;
}
