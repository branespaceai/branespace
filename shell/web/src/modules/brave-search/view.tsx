import { Show, createSignal, onCleanup, onMount } from "solid-js";

import type { BraveSearchManagerViewOperations } from "../../contracts/connections/braveSearchManager";
import { UiAlert, UiLoadingIndicator } from "../../host/ui/UiPrimitives";

interface BraveSearchManagerViewProps {
  readonly operations: BraveSearchManagerViewOperations;
  readonly abortSignal: AbortSignal;
}

interface Feedback {
  readonly severity: "error" | "success" | "warning";
  readonly title: string;
  readonly message: string;
}

export function BraveSearchManagerView(props: BraveSearchManagerViewProps) {
  const [configured, setConfigured] = createSignal<boolean>();
  const [inspecting, setInspecting] = createSignal(false);
  const [submitting, setSubmitting] = createSignal(false);
  const [feedback, setFeedback] = createSignal<Feedback>();
  let apiKeyInput: HTMLInputElement | undefined;

  const clearApiKeyInput = () => {
    if (apiKeyInput !== undefined) apiKeyInput.value = "";
  };

  onMount(() => {
    const clearOnAbort = () => clearApiKeyInput();
    if (props.abortSignal.aborted) clearOnAbort();
    else props.abortSignal.addEventListener("abort", clearOnAbort, { once: true });
    onCleanup(() => {
      props.abortSignal.removeEventListener("abort", clearOnAbort);
      clearApiKeyInput();
    });
    void inspectConfiguration();
  });

  async function inspectConfiguration(): Promise<void> {
    if (inspecting() || props.abortSignal.aborted) return;
    clearApiKeyInput();
    setInspecting(true);
    setFeedback(undefined);
    try {
      const status = await props.operations.inspectConfiguration({
        signal: props.abortSignal,
      });
      if (props.abortSignal.aborted) return;
      if (typeof status.configured !== "boolean") {
        throw new TypeError("Invalid Brave Search configuration status.");
      }
      setConfigured(status.configured);
    } catch {
      if (props.abortSignal.aborted) return;
      setConfigured(undefined);
      setFeedback({
        severity: "error",
        title: "Configuration status unavailable",
        message:
          "Branespace could not confirm whether Brave Search has an API key. No credential details were returned to this view.",
      });
    } finally {
      if (!props.abortSignal.aborted) setInspecting(false);
    }
  }

  async function submitApiKey(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (submitting() || props.abortSignal.aborted) return;

    let exactApiKey = apiKeyInput?.value ?? "";
    // Retire the rendered copy before validation and before authority is entered.
    clearApiKeyInput();
    setFeedback(undefined);
    if (exactApiKey.trim().length === 0) {
      exactApiKey = "";
      setFeedback({
        severity: "error",
        title: "API key required",
        message: "Enter a Brave Search API key to continue.",
      });
      return;
    }
    if (exactApiKey !== exactApiKey.trim()) {
      exactApiKey = "";
      setFeedback({
        severity: "error",
        title: "Remove surrounding whitespace",
        message:
          "Enter the API key without leading or trailing spaces, then submit it again.",
      });
      return;
    }

    const wasConfigured = configured() === true;
    setSubmitting(true);
    try {
      const result = await props.operations.configureApiKey({
        apiKey: exactApiKey,
        signal: props.abortSignal,
      });
      if (props.abortSignal.aborted) return;
      if (result.outcome === "refused") {
        setFeedback({
          severity: "error",
          title: "API key not saved",
          message:
            "Branespace refused the credential update before it could be completed. Check that the Brave Search module is ready, then submit the intended key again.",
        });
        return;
      }
      if (result.outcome === "outcome_unknown") {
        setConfigured(undefined);
        setFeedback({
          severity: "warning",
          title: "API key outcome is uncertain",
          message:
            "Branespace could not confirm which value is stored and did not retry automatically. Refresh the status before deciding whether to enter the intended key again.",
        });
        return;
      }
      if (result.outcome !== "configured" || result.configured !== true) {
        throw new TypeError("Invalid Brave Search configuration result.");
      }
      setConfigured(true);
      if (result.managedProfileReconciliation === "required") {
        setFeedback({
          severity: "warning",
          title: "API key configured; profile update required",
          message:
            "The API key was saved, but Branespace could not finish updating the default Agent profile. Keep the saved credential and review that profile in System → Profiles before expecting Web search to be available.",
        });
        return;
      }
      if (
        result.managedProfileReconciliation !== "completed" &&
        result.managedProfileReconciliation !== "not_applicable"
      ) {
        throw new TypeError("Invalid managed-profile reconciliation result.");
      }
      setFeedback({
        severity: "success",
        title: wasConfigured ? "API key rotated" : "API key configured",
        message:
          "The API key was saved through the host secret boundary, not plugin settings.",
      });
    } catch {
      if (props.abortSignal.aborted) return;
      setConfigured(undefined);
      setFeedback({
        severity: "warning",
        title: "API key outcome is uncertain",
        message:
          "Branespace could not confirm which value is stored and did not retry automatically. Refresh the status before deciding whether to enter the intended key again.",
      });
    } finally {
      exactApiKey = "";
      if (!props.abortSignal.aborted) setSubmitting(false);
    }
  }

  return (
    <section
      class="brave-search-manager"
      aria-label="Brave Search settings contents"
    >
      <header class="brave-search-manager__intro">
        <div>
          <p class="brave-search-manager__eyebrow">Web search provider</p>
          <p>
            Configure Brave Search without exposing its API key as ordinary
            plugin settings.
          </p>
        </div>
        <button
          class="ui-action"
          type="button"
          disabled={inspecting() || submitting()}
          onClick={() => void inspectConfiguration()}
        >
          Refresh status
        </button>
      </header>

      <section
        class="brave-search-manager__status"
        aria-label="Brave Search configuration status"
      >
        <Show
          when={!inspecting() && configured() !== undefined}
          fallback={
            <Show
              when={inspecting()}
              fallback={<span>Status unavailable</span>}
            >
              <UiLoadingIndicator label="Checking Brave Search configuration…" />
            </Show>
          }
        >
          <span
            classList={{
              "brave-search-manager__status-value": true,
              "brave-search-manager__status-value--configured":
                configured() === true,
            }}
          >
            {configured() ? "API key configured" : "API key not configured"}
          </span>
        </Show>
      </section>

      <Show when={feedback()}>
        {(notice) => (
          <UiAlert
            severity={notice().severity}
            title={notice().title}
            onDismiss={() => setFeedback(undefined)}
          >
            {notice().message}
          </UiAlert>
        )}
      </Show>

      <form class="brave-search-manager__form" onSubmit={submitApiKey}>
        <label for="brave-search-api-key">
          {configured() ? "Replace API key" : "Brave Search API key"}
        </label>
        <p id="brave-search-api-key-help">
          The field is cleared before submission. Branespace stores the secret
          through its protected connection boundary.
        </p>
        <input
          id="brave-search-api-key"
          ref={(element) => {
            apiKeyInput = element;
          }}
          type="password"
          autocomplete="new-password"
          aria-describedby="brave-search-api-key-help"
          disabled={inspecting() || submitting()}
          spellcheck={false}
        />
        <div class="brave-search-manager__actions">
          <button
            class="ui-action ui-action--primary"
            type="submit"
            disabled={inspecting() || submitting()}
          >
            {submitting()
              ? "Saving…"
              : configured()
                ? "Replace API key"
                : "Save API key"}
          </button>
        </div>
      </form>
    </section>
  );
}
