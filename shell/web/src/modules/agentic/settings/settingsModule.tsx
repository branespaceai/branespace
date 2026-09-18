import { render } from "solid-js/web";

import type { FrontendContributionModule } from "../../../composition/contracts";
import type { AgenticRunDefaultsOperations } from "../../../contracts/agents/agenticRunDefaults";
import { AGENTIC_SETTINGS_CONTRIBUTION_ID } from "./settingsDescriptor";
import { AgenticSettingsView } from "./settingsView";
import "./settings.css";

export interface AgenticSettingsModuleBindings {
  readonly operations: AgenticRunDefaultsOperations;
}

export function createAgenticSettingsModule(
  bindings: AgenticSettingsModuleBindings,
): FrontendContributionModule {
  const keys = Reflect.ownKeys(bindings.operations);
  if (
    keys.length !== 2 ||
    !keys.includes("inspectAgenticRunDefaults") ||
    !keys.includes("replaceAgenticRunDefaults") ||
    typeof bindings.operations.inspectAgenticRunDefaults !== "function" ||
    typeof bindings.operations.replaceAgenticRunDefaults !== "function"
  ) {
    throw new TypeError("Agentic Engine settings operations are not narrowly bound.");
  }
  return {
    apiVersion: 1,
    activate() {
      let disposed = false;
      return {
        createView(contributionId, context) {
          if (disposed || contributionId !== AGENTIC_SETTINGS_CONTRIBUTION_ID) {
            throw new Error("Agentic Engine settings contribution is unavailable.");
          }
          context.setTitle("Agentic Engine");
          let mounted = false;
          return {
            kind: "dom",
            mount(container) {
              if (mounted) throw new Error("Agentic Engine settings view is already mounted.");
              mounted = true;
              const dispose = render(() => <AgenticSettingsView
                operations={bindings.operations} abortSignal={context.abortSignal}
              />, container);
              return { dispose() {
                if (!mounted) return;
                mounted = false;
                dispose();
              } };
            },
            dispose() {
              // The native host owns the mounted Solid root disposable.
            },
          };
        },
        dispose() { disposed = true; },
      };
    },
  };
}
