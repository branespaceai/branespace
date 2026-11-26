import { Badge, Button } from "@brane-uikit";
import { Show, createEffect, createSignal, onCleanup } from "solid-js";
import { withDeadline } from "../../../../composition/lifecycle";
import type { RoutingProfile, RoutingProfileAvailability, RoutingProfileOperations } from "../../../../contracts/routing/routingProfiles";
import { UiTooltip } from "../../../ui/UiPrimitives";
import type { RoutingProfilesController } from "./routingProfilesController";

type Status = RoutingProfileAvailability | "checking" | "unknown" | "reload_shell";
const presentation: Record<Status, { label: string; tone: string; help: string; action?: string }> = {
  available: { label: "Available", tone: "success", help: "The router passed its last check. Each destination checks its own permissions before it runs." },
  needs_permission: { label: "Needs permission", tone: "warning", help: "Review the permissions this router needs to choose a destination.", action: "Review permissions" },
  configuration_changed: { label: "Setup changed", tone: "warning", help: "Review the router and its saved destinations.", action: "Edit router" },
  destination_tools_changed: { label: "Tools changed", tone: "warning", help: "A destination profile uses tools from a plugin that changed. Review its tool selection before sending.", action: "Review destination tools" },
  unavailable: { label: "Unavailable", tone: "danger", help: "Check that the selected router is enabled and configured.", action: "Review setup" },
  checking: { label: "Checking…", tone: "neutral", help: "Checking the router, its destinations and routing permissions." },
  not_checked: { label: "Not checked", tone: "neutral", help: "Open the router’s access review to check availability.", action: "Check availability" },
  reload_shell: { label: "Not checked", tone: "neutral", help: "Reload the page to use the updated router checks.", action: "Reload page" },
  unknown: { label: "Couldn’t check", tone: "warning", help: "Refresh profiles to check this router again.", action: "Retry check" },
};

/** Keep inventory reads independent from the permission review a user can approve. */
export function createRoutingAvailability(controller: RoutingProfilesController, operations: () => RoutingProfileOperations | undefined, reviewing: () => boolean) {
  const [results, setResults] = createSignal<ReadonlyMap<RoutingProfile, Status>>(new Map());
  createEffect(() => {
    const api = operations();
    const inspect = api?.inspectAvailability;
    const profiles = controller.presets();
    if (reviewing()) return;
    setResults(new Map());
    if (controller.loading() || controller.error() || !inspect || !profiles.length) return;
    const lifetime = new AbortController();
    onCleanup(() => lifetime.abort());
    // Resolve one row at a time so an inventory page cannot flood Core with checks.
    void (async () => {
      for (const profile of profiles) {
        const request = new AbortController();
        const signal = AbortSignal.any([lifetime.signal, request.signal]);
        let state: Status;
        try {
          state = await withDeadline(inspect.call(api, {
            profileId: profile.profileId, expectedRevision: profile.revision, signal,
          }), 8_000, "Router availability");
        } catch {
          request.abort();
          state = "unknown";
        }
        if (lifetime.signal.aborted) return;
        setResults(previous => new Map(previous).set(profile, state));
      }
    })();
  });
  return (profile: RoutingProfile): Status => controller.error() ? "unknown"
    : results().get(profile) ?? (operations()?.inspectAvailability ? "checking" : "reload_shell");
}

export function RoutingProfileStatus(props: {
  state: Status; name: string; busy: boolean; onCheck: (event: MouseEvent) => void;
  onEdit: (event: MouseEvent) => void; onRetry: () => void;
}) {
  const status = () => presentation[props.state];
  return <td>
    <UiTooltip label={status().help}>{id =>
      <Badge class="br-badge profile-availability" data-status={props.state} data-tone={status().tone}
        aria-describedby={id} tabIndex={0}>{status().label}</Badge>
    }</UiTooltip>
    <Show when={status().action}>{action =>
      <Button variant="quiet" class="profile-inventory__status-action" disabled={props.busy}
        aria-label={`${action()} for ${props.name}`}
        onClick={event => {
          if (props.state === "reload_shell") window.location.reload();
          else if (props.state === "unknown") props.onRetry();
          else if (props.state === "configuration_changed" || props.state === "unavailable") props.onEdit(event);
          else props.onCheck(event);
        }}>{action()}</Button>
    }</Show>
  </td>;
}
