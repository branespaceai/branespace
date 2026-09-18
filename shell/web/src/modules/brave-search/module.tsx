import { render } from "solid-js/web";

import type {
  Disposable,
  FrontendContributionModule,
  FrontendModuleRuntime,
  FrontendViewController,
} from "../../composition/contracts";
import type { BraveSearchManagerViewOperations } from "../../contracts/connections/braveSearchManager";
import { BRAVE_SEARCH_MANAGER_CONTRIBUTION_ID } from "./descriptor";
import { BraveSearchManagerView } from "./view";
import "./brave-search.css";

export interface BraveSearchModuleBindings {
  readonly operations: BraveSearchManagerViewOperations;
}

export function createBraveSearchModule(
  bindings: BraveSearchModuleBindings,
): FrontendContributionModule {
  requireNarrowBraveSearchOperations(bindings.operations);
  return {
    apiVersion: 1,
    activate(): FrontendModuleRuntime {
      let disposed = false;
      return {
        createView(contributionId, context): FrontendViewController {
          if (
            disposed ||
            contributionId !== BRAVE_SEARCH_MANAGER_CONTRIBUTION_ID
          ) {
            throw new Error("Brave Search settings contribution is unavailable.");
          }
          context.setTitle("Brave Search settings");
          let mounted = false;
          return {
            kind: "dom",
            mount(container): Disposable {
              if (mounted) {
                throw new Error("Brave Search settings view is already mounted.");
              }
              mounted = true;
              const dispose = render(
                () => (
                  <BraveSearchManagerView
                    operations={bindings.operations}
                    abortSignal={context.abortSignal}
                  />
                ),
                container,
              );
              return {
                dispose() {
                  if (!mounted) return;
                  mounted = false;
                  dispose();
                },
              };
            },
            dispose() {
              // The native host owns the mounted Solid root disposable.
            },
          };
        },
        dispose() {
          if (disposed) return;
          disposed = true;
        },
      };
    },
  };
}

function requireNarrowBraveSearchOperations(
  operations: BraveSearchManagerViewOperations,
): void {
  const keys = Reflect.ownKeys(operations).sort((left, right) =>
    String(left).localeCompare(String(right)),
  );
  if (
    keys.length !== 2 ||
    keys[0] !== "configureApiKey" ||
    keys[1] !== "inspectConfiguration" ||
    typeof operations.configureApiKey !== "function" ||
    typeof operations.inspectConfiguration !== "function"
  ) {
    throw new TypeError(
      "Brave Search settings module operations are not narrowly bound.",
    );
  }
}
