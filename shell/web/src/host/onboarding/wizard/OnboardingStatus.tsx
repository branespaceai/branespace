import { Button } from "@brane-uikit";
import { Show } from "solid-js";
import { UiTooltip } from "../../ui/UiPrimitives";

export function OnboardingStatusNotice(props: {
  readonly visible: boolean;
  readonly retryAvailable: boolean;
  readonly retry: () => void;
}) {
  return (
    <Show when={props.visible}>
      <div class="status-message" data-onboarding-status-unavailable role="alert">
        <span>
          Branespace could not check your saved setup. Try again when the connection is available.
        </span>
        <Button variant="quiet"
          class="system-action system-action--quiet"
          type="button"
          disabled={!props.retryAvailable}
          onClick={props.retry}
        >
          Retry setup check
        </Button>
      </div>
    </Show>
  );
}

export function SetupStatus(props: {
  label: string;
  readinessRequirement: "source" | "activation" | "runtime";
  activated: boolean;
  runtimeLoaded: boolean;
  discovered: boolean;
}) {
  const state = (): "missing" | "planned" | "ready" => {
    if (!props.discovered) return "missing";
    if (
      props.readinessRequirement === "source" ||
      (props.readinessRequirement === "activation" && props.activated) ||
      props.runtimeLoaded
    ) {
      return "ready";
    }
    return "planned";
  };
  const detail = () => {
    if (!props.discovered) return "source missing";
    if (props.readinessRequirement === "source") return "source ready";
    if (props.readinessRequirement === "activation" && props.activated) return "ready";
    if (props.runtimeLoaded) return "runtime ready";
    return props.activated ? "will load when you finish" : "included in setup";
  };
  return (
    <UiTooltip material="glass" label={`${props.label}: ${detail()}`}>
      {(tooltipId) => (
        <span class={`onboarding__status is-${state()}`} tabIndex={0} aria-describedby={tooltipId}>
          {props.label}
        </span>
      )}
    </UiTooltip>
  );
}
