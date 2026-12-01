import { Badge, Button, DropdownMenu, Icon } from "@brane-uikit";
import { Show, createUniqueId, type JSX } from "solid-js";
import { AppearanceChoices } from "../appearance/AppearanceChoices";
import { SHELL_THEMES, type ShellAppearance } from "../appearance/appearance";
import type { WorkspaceCommand, WorkspaceUtilityState } from "../workspace/composition/ShellCompositionWorkspace";
import type { SystemSection } from "../system/composition/SystemSurface";
import type { OperationalStatusControl } from "../operational/OperationalStatus";
import type { NotificationUnreadState } from "../notifications/controller";

const SETTINGS_SECTIONS: readonly { section: SystemSection; label: string }[] = [
  { section: "registries", label: "Registries" },
  { section: "plugins", label: "Plugins Manager" },
  { section: "connections", label: "Connections" },
  { section: "browsers", label: "Paired Browsers" },
  { section: "data-authority", label: "Data Authority" },
  { section: "permissions", label: "Permissions" },
  { section: "profiles", label: "Profiles" },
  { section: "managed-hosts", label: "Managed Hosts" },
];

// Kobalte selects menu items on keydown. Consume that Enter's browser default
// before it can activate the control that the selection has just focused.
function consumeMenuEnter(event: KeyboardEvent): void {
  if (event.key === "Enter" && event.target instanceof HTMLElement &&
      event.target.getAttribute("role") === "menuitem") {
    event.preventDefault();
  }
}

export function SystemMenu(props: {
  open: boolean;
  onOpenChange(open: boolean): void;
  triggerRef(element: HTMLButtonElement): void;
  settingsOpen: boolean;
  workspace: WorkspaceUtilityState;
  personalWorkspaceAvailable?: boolean;
  releaseDifferenceCount: number;
  operationalStatus: OperationalStatusControl;
  notificationUnread: NotificationUnreadState;
  appearance: ShellAppearance;
  onAppearanceChange(value: ShellAppearance): void;
  onWorkspaceCommand(command: WorkspaceCommand): void;
  onOpenSection(section: SystemSection): void;
  onOpenOnboarding(): void;
  onOpenAbout(): void;
  onOpenRestart(): void;
  onOpenOperationalStatus(): void;
  onOpenNotifications(): void;
  onCloseAutoFocus(): void;
  modules: () => JSX.Element;
}) {
  const issueCountId = `system-operational-issues-${createUniqueId()}`;
  const notificationCountId = `system-unread-notifications-${createUniqueId()}`;
  const unreadDescription = () => `${props.notificationUnread.unavailable ? "Last known: " : ""}${props.notificationUnread.count} unread ${props.notificationUnread.count === 1 ? "notification" : "notifications"}${props.notificationUnread.unavailable ? "; current count unavailable" : ""}`;
  const unreadBadge = (id?: string) => <Show when={(props.notificationUnread.count ?? 0) > 0}>
    <Badge id={id} class="br-badge system-menu__notification-count" title={unreadDescription()}
      aria-label={unreadDescription()}>{props.notificationUnread.count}</Badge>
  </Show>;
  const statusTone = () => {
    const status = props.operationalStatus;
    if (status.unavailable) return "warning";
    if (status.attentionCount > 0) return "danger";
    if (status.mode === "incomplete") return "warning";
    return status.mode === "normal" ? "success" : undefined;
  };
  const issueDescription = () => `${props.operationalStatus.unavailable ? "Last known: " : ""}${props.operationalStatus.attentionCount} operational ${props.operationalStatus.attentionCount === 1 ? "issue needs" : "issues need"} attention${props.operationalStatus.unavailable ? "; current status unavailable" : ""}`;
  return <DropdownMenu open={props.open} onOpenChange={props.onOpenChange}
    placement="bottom-end" gutter={8} fitViewport>
    <DropdownMenu.Trigger as={Button} ref={props.triggerRef}
      class="product-toolbar__action system-menu__trigger"
      classList={{ "product-toolbar__action--active": props.settingsOpen }} aria-label="Open System menu"
      aria-describedby={[props.operationalStatus.attentionCount > 0 ? issueCountId : "", (props.notificationUnread.count ?? 0) > 0 ? notificationCountId : ""].filter(Boolean).join(" ") || undefined}>
      <span>System</span>
      <Show when={props.operationalStatus.attentionCount > 0}>
        <span id={issueCountId} class="system-menu__issue-count" role="status"
          aria-label={issueDescription()}>
          {props.operationalStatus.attentionCount}
        </span>
      </Show>
      {unreadBadge(notificationCountId)}
      <Icon name="chevron" />
    </DropdownMenu.Trigger>
    <DropdownMenu.Portal>
      <DropdownMenu.Content class="br-popup br-menu system-menu__content" aria-label="System options"
        onKeyDown={consumeMenuEnter} onCloseAutoFocus={props.onCloseAutoFocus}>
        <DropdownMenu.Item class="br-menu-item" textValue="Notification Center" aria-haspopup="dialog" onSelect={props.onOpenNotifications}>
          <span>Notification Center</span>{unreadBadge()}
        </DropdownMenu.Item>
        <SystemSubmenu label="Modules">{props.modules()}</SystemSubmenu>
        <Show when={props.releaseDifferenceCount > 0}>
          <DropdownMenu.Item class="br-menu-item" onSelect={() => props.onOpenSection("plugins")}>
            Plugin updates ({props.releaseDifferenceCount})
          </DropdownMenu.Item>
        </Show>
        <DropdownMenu.Separator class="br-menu-separator" />
        <SystemSubmenu label="Settings">
          <DropdownMenu.Item class="br-menu-item" onSelect={() => props.onOpenSection("overview")}>All settings</DropdownMenu.Item>
          <DropdownMenu.Separator class="br-menu-separator" />
          {SETTINGS_SECTIONS.map(option => <DropdownMenu.Item class="br-menu-item"
            onSelect={() => props.onOpenSection(option.section)}>{option.label}</DropdownMenu.Item>)}
          <DropdownMenu.Separator class="br-menu-separator" />
          <Show when={props.personalWorkspaceAvailable !== false}><DropdownMenu.Group>
            <DropdownMenu.Item class="br-menu-item" disabled={props.workspace.busy} aria-haspopup="dialog"
              onSelect={() => props.onWorkspaceCommand("open-archive")}>
              Archived conversations ({props.workspace.archivedSessionCount})
            </DropdownMenu.Item>
            <DropdownMenu.Item class="br-menu-item" disabled={props.workspace.busy || props.workspace.safeMode}
              onSelect={() => props.onWorkspaceCommand("toggle-spatial")}>
              {props.workspace.spatialEnabled ? "Disable spatial" : "Enable spatial"}
            </DropdownMenu.Item>
            <DropdownMenu.Item class="br-menu-item" disabled={props.workspace.busy}
              onSelect={() => props.onWorkspaceCommand("toggle-safe-mode")}>
              {props.workspace.safeMode ? "Leave safe mode" : "Enter safe mode"}
            </DropdownMenu.Item>
          </DropdownMenu.Group></Show>
          <DropdownMenu.Separator class="br-menu-separator" />
          <DropdownMenu.Item class="br-menu-item" onSelect={props.onOpenOnboarding}>Onboarding Wizard</DropdownMenu.Item>
        </SystemSubmenu>
        <SystemSubmenu label="Themes" detail={SHELL_THEMES.find(item => item.id === props.appearance.skin)?.label}>
          <AppearanceChoices value={props.appearance} onChange={props.onAppearanceChange} />
        </SystemSubmenu>
        <DropdownMenu.Separator class="br-menu-separator" />
        <DropdownMenu.Item class="br-menu-item" aria-haspopup="dialog"
          aria-label={`Operational status: ${statusTone() ? props.operationalStatus.label : "All warnings dismissed"}`}
          onSelect={props.onOpenOperationalStatus}>
          <span>Operational status</span>
          <Show when={statusTone()}>{tone => <svg class="br-icon system-menu__status-icon" data-tone={tone()}
            viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"
            stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <circle cx="12" cy="12" r="9" />
            <path d={tone() === "success" ? "m8 12 3 3 5-6" : "M12 7v6m0 4v.01"} />
          </svg>}</Show>
        </DropdownMenu.Item>
        <DropdownMenu.Separator class="br-menu-separator" />
        <DropdownMenu.Item class="br-menu-item" aria-haspopup="dialog"
          onSelect={props.onOpenRestart}>Restart</DropdownMenu.Item>
        <DropdownMenu.Separator class="br-menu-separator" />
        <DropdownMenu.Item class="br-menu-item" aria-haspopup="dialog"
          onSelect={props.onOpenAbout}>About</DropdownMenu.Item>
      </DropdownMenu.Content>
    </DropdownMenu.Portal>
  </DropdownMenu>;
}

function SystemSubmenu(props: { label: string; detail?: string; children: JSX.Element }) {
  return <DropdownMenu.Sub gutter={6} fitViewport overlap>
    <DropdownMenu.SubTrigger class="br-menu-item" textValue={props.label}>
      <span>{props.label}</span><span class="system-menu__submenu-hint">{props.detail}<Icon name="right" /></span>
    </DropdownMenu.SubTrigger>
    <DropdownMenu.Portal>
      <DropdownMenu.SubContent class="br-popup br-menu system-menu__content" aria-label={props.label} onKeyDown={consumeMenuEnter}>
        {props.children}
      </DropdownMenu.SubContent>
    </DropdownMenu.Portal>
  </DropdownMenu.Sub>;
}
