import { Show, type JSX } from "solid-js";

import { UiTooltip } from "../../../ui/UiPrimitives";

export function ProfileHelpTip(props: { ariaLabel: string; label: string }) {
  return (
    <UiTooltip label={props.label} enterDelayMs={180}>
      {(descriptionId) => (
        <button
          class="profile-help-tip"
          type="button"
          aria-label={props.ariaLabel}
          aria-describedby={descriptionId}
        >
          <svg viewBox="0 0 20 20" aria-hidden="true">
            <circle cx="10" cy="10" r="7.25" />
            <path d="M10 8.4v5.1M10 6.35h.01" />
          </svg>
        </button>
      )}
    </UiTooltip>
  );
}

export function ProfileSummaryDatum(props: {
  label: string;
  value: number | undefined;
  active: boolean;
}) {
  return (
    <div class="profile-summary__datum">
      <span class={props.active ? "is-active" : ""} aria-hidden="true" />
      <strong>{props.value ?? "—"}</strong>
      <small>{props.label}</small>
    </div>
  );
}

export function ProfileStatus(props: {
  isDefault: boolean;
  availability: "available" | "unavailable" | "indeterminate";
}) {
  return (
    <span
      class={`profile-status ${
        props.isDefault ? "profile-status--default" : ""
      }`}
      data-availability={props.availability}
    >
      {props.isDefault ? "Default" : props.availability}
    </span>
  );
}

export function ProfileRole(props: {
  code: string;
  label: string;
  detail: string;
}) {
  return (
    <div class="profile-role">
      <span>{props.code}</span>
      <div>
        <strong>{props.label}</strong>
        <small>{props.detail}</small>
      </div>
    </div>
  );
}

export function sequentialModelKey(
  providerId: string,
  modelId: string,
): string {
  return `${providerId}|${modelId}`;
}

export function computerOptionLabel(option: {
  readonly resourceReference: string;
  readonly descriptor: Readonly<Record<string, unknown>>;
}): string {
  const label = option.descriptor.display_label;
  if (typeof label === "string" && label.trim()) return label;
  const platform = option.descriptor.platform_family;
  const architecture = option.descriptor.architecture;
  const fallback = [platform, architecture]
    .filter((value): value is string => typeof value === "string" && !!value)
    .map(humanizeCapability)
    .join(" · ");
  return fallback || `Computer ${shortIdentity(option.resourceReference)}`;
}

export function providerDisplayName(
  providerId: string,
  pluginId: string,
): string {
  const haystack = `${providerId} ${pluginId}`.toLowerCase();
  if (haystack.includes("openai")) return "OpenAI";
  if (haystack.includes("ollama")) return "Ollama";
  if (haystack.includes("agentic_engine")) {
    return "Branespace Agentic Engine";
  }
  const meaningfulParts = pluginId
    .split(".")
    .filter(
      (part) =>
        part !== "ai" &&
        part !== "branespace" &&
        part !== "provider" &&
        part !== "core",
    )
    .slice(-2);
  const providerTail = providerId.split(".").at(-1);
  if (
    providerTail &&
    providerTail !== "default" &&
    !meaningfulParts.includes(providerTail)
  ) {
    meaningfulParts.push(providerTail);
  }
  return humanizeCapability(meaningfulParts.join(".") || providerId);
}

export function providerOptionLabel(
  provider: { readonly providerId: string; readonly providerPluginId: string },
  peers: readonly {
    readonly providerId: string;
    readonly providerPluginId: string;
  }[],
): string {
  const base = providerDisplayName(
    provider.providerId,
    provider.providerPluginId,
  );
  const duplicateCount = peers.filter(
    (peer) =>
      providerDisplayName(peer.providerId, peer.providerPluginId) === base,
  ).length;
  if (duplicateCount < 2) return base;
  const suffix = provider.providerId.split(".").at(-1);
  return suffix ? `${base} — ${humanizeCapability(suffix)}` : base;
}

export function humanizeCapability(value: string): string {
  return value
    .split(/[._-]+/u)
    .filter(Boolean)
    .map((part) => part[0]?.toUpperCase() + part.slice(1))
    .join(" ");
}

export function ProfileError(props: { message: string }): JSX.Element {
  return (
    <p class="system-error" role="alert">
      {props.message}
    </p>
  );
}

export function profileErrorMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  return "Core returned an unavailable or invalid profile projection.";
}

export function shortIdentity(value: string): string {
  if (value.length <= 14) return value;
  return `${value.slice(0, 8)}…${value.slice(-4)}`;
}

export function ProfileDialog(props: {
  readonly title: string;
  readonly description: string;
  readonly alertMessage?: string;
  readonly closeLabel: string;
  readonly danger?: boolean;
  readonly wizard?: boolean;
  readonly locked?: boolean;
  readonly onClose: () => void;
  readonly children: JSX.Element;
}) {
  return (
    <div
      class="profile-subdialog-layer"
      onMouseDown={(event) => {
        if (
          !props.locked &&
          !props.wizard &&
          event.target === event.currentTarget
        )
          props.onClose();
      }}
    >
      <section
        class="profile-subdialog"
        classList={{
          "profile-subdialog--danger": props.danger === true,
          "profile-subdialog--wizard": props.wizard === true,
        }}
        role="dialog"
        aria-modal="true"
        aria-labelledby="run-profile-dialog-title"
        aria-describedby="run-profile-dialog-description"
        onKeyDown={(event) => {
          if (event.key === "Tab") {
            const items = [
              ...event.currentTarget.querySelectorAll<HTMLElement>(
                'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href], [tabindex="0"]',
              ),
            ].filter((item) => !item.closest("[hidden]"));
            const next = event.shiftKey ? items.at(-1) : items[0];
            const edge = event.shiftKey ? items[0] : items.at(-1);
            if (
              next &&
              (document.activeElement === edge ||
                !items.includes(document.activeElement as HTMLElement))
            ) {
              event.preventDefault();
              next.focus();
            }
          }
          if (event.key !== "Escape") return;
          event.preventDefault();
          event.stopPropagation();
          if (!props.locked) props.onClose();
        }}
      >
        <header class="profile-subdialog__header">
          <div>
            <h4 id="run-profile-dialog-title">{props.title}</h4>
            <p id="run-profile-dialog-description">{props.description}</p>
          </div>
          <button
            type="button"
            class="profile-subdialog__close"
            aria-label={props.closeLabel}
            disabled={props.locked}
            onClick={props.onClose}
          >
            ×
          </button>
        </header>
        <div class="profile-subdialog__details">
          <Show when={props.alertMessage}>
            {(message) => <ProfileError message={message()} />}
          </Show>
          {props.children}
        </div>
      </section>
    </div>
  );
}
