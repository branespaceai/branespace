// @vitest-environment jsdom
import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";

import type { RunRequestControlsSource } from "../../../contracts/agents/runRequestControls";

const captured = vi.hoisted(() => ({ profiles: undefined as Record<string, unknown> | undefined }));
vi.mock("../profiles/catalog/SystemProfilesPanel", () => ({ SystemProfilesPanel: (props: Record<string, unknown>) => {
  captured.profiles = props;
  return document.createElement("div");
} }));
vi.mock("../../../bridge/plugins/pluginSystemClient", () => ({
  fetchActivatedSettingsCatalog: vi.fn().mockRejectedValue(new Error("No catalog fixture")),
  fetchContractProfiles: vi.fn().mockRejectedValue(new Error("No catalog fixture")),
  fetchPluginInventory: vi.fn().mockRejectedValue(new Error("No catalog fixture")),
}));
import { SystemSurface } from "./SystemSurface";

vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} unobserve() {} });

let dispose: (() => void) | undefined;
afterEach(() => { dispose?.(); dispose = undefined; captured.profiles = undefined; document.body.replaceChildren(); });

test("Profiles receives the exact shared defaults source and module-navigation callback", () => {
  const first = source(7);
  const next = source(11);
  const [defaults, setDefaults] = createSignal<RunRequestControlsSource | undefined>(first);
  const navigate = vi.fn();
  const host = document.createElement("div");
  document.body.append(host);
  dispose = render(() => <SystemSurface pluginSettings={undefined} pluginLifecycle={undefined}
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
  dispose = render(() => <SystemSurface pluginSettings={undefined} pluginLifecycle={undefined} />, host);
  expect(captured.profiles?.runControls).toBeUndefined();
  expect(captured.profiles?.onOpenRunControls).toBeUndefined();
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
