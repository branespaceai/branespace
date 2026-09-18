import { Show } from "solid-js";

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
        <button
          class="system-action system-action--quiet"
          type="button"
          disabled={!props.retryAvailable}
          onClick={props.retry}
        >
          Retry setup check
        </button>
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
    <span class={`onboarding__status is-${state()}`}>
      {props.label}: {detail()}
    </span>
  );
}
