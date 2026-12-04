import { Tabs } from "@brane-uikit";
import type { JSX } from "solid-js";
import { Show, createEffect, createSignal, on } from "solid-js";

export type SystemSection =
  | "overview"
  | "health"
  | "registries"
  | "plugins"
  | "connections"
  | "browsers"
  | "data-authority"
  | "permissions"
  | "profiles"
  | "managed-hosts";

export const SYSTEM_SECTIONS: readonly {
  id: SystemSection;
  label: string;
}[] = [
  { id: "overview", label: "Overview" },
  { id: "health", label: "Health" },
  { id: "registries", label: "Registries" },
  { id: "plugins", label: "Plugins" },
  { id: "connections", label: "Connections" },
  { id: "browsers", label: "Browsers" },
  { id: "data-authority", label: "Data Authority" },
  { id: "permissions", label: "Permissions" },
  { id: "profiles", label: "Profiles" },
  { id: "managed-hosts", label: "Managed Hosts" },
];

export function SystemPanel(props: {
  id: SystemSection;
  active: boolean;
  children: JSX.Element;
}) {
  const [mounted, setMounted] = createSignal(false);
  createEffect(() => {
    if (props.active) setMounted(true);
  });
  return (
    <Tabs.Content value={props.id} forceMount
      id={`system-panel-${props.id}`}
      class="br-tab-panel system-panel"
      aria-labelledby={`system-tab-${props.id}`}
      hidden={!props.active}
    >
      <Show when={mounted()}>{props.children}</Show>
    </Tabs.Content>
  );
}

export function SystemPluginTabs(props: {
  children: JSX.Element;
  skills: JSX.Element;
  skillsAvailable: boolean;
  detailsRequestId?: number;
  /** A plugin's details asked to show its skills. */
  skillsRequestId?: number;
  browseRequest?: number;
  onListVisible?(visible: boolean): void;
  onBrowse?(): void;
}) {
  const [active, setActive] = createSignal("plugins");
  createEffect(() => props.onListVisible?.(active() === "plugins"));
  createEffect(on(() => props.browseRequest, request => { if (request) setActive("plugins"); }));
  createEffect(on(() => props.detailsRequestId, (id) => {
    if (id !== undefined) setActive("plugins");
  }));
  let skillsTab: HTMLElement | undefined;
  createEffect(on(() => props.skillsRequestId, (id) => {
    if (id === undefined || !props.skillsAvailable) return;
    setActive("skills");
    skillsTab?.focus();
  }));
  return <Tabs class="br-tabs plugin-sections" value={active()} onChange={value => {
    setActive(value);
    if (value === "plugins") props.onBrowse?.();
  }}>
    <Tabs.List class="br-tab-list" aria-label="Plugins and skills">
      <Tabs.Trigger class="br-tab" value="plugins">Plugins</Tabs.Trigger>
      <Tabs.Trigger class="br-tab" value="skills" disabled={!props.skillsAvailable}
        ref={(element: HTMLElement) => { skillsTab = element; }}>Skills</Tabs.Trigger>
      <Tabs.Indicator class="br-tab-indicator" />
    </Tabs.List>
    <Tabs.Content class="br-tab-panel plugin-sections__panel" value="plugins" forceMount hidden={active() !== "plugins"}>
      {props.children}
    </Tabs.Content>
    <Tabs.Content class="br-tab-panel plugin-sections__panel" value="skills" forceMount hidden={active() !== "skills"}>
      {props.skills}
    </Tabs.Content>
  </Tabs>;
}
