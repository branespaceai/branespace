import { render } from "solid-js/web";

import type {
  Disposable,
  FrontendContributionModule,
  FrontendModuleRuntime,
  FrontendViewController,
} from "../../composition/contracts";
import type { MemoryManagerViewOperations } from "../../contracts/memory/memoryManager";
import {
  MEMORY_MANAGER_CONTRIBUTION_ID,
} from "./descriptor";
import { MemoryManagerView } from "./view";
import "./memory.css";

export interface MemoryModuleBindings {
  readonly operations: MemoryManagerViewOperations;
}

export function createMemoryModule(
  bindings: MemoryModuleBindings,
): FrontendContributionModule {
  requireNarrowMemoryOperations(bindings.operations);
  return {
    apiVersion: 1,
    activate(): FrontendModuleRuntime {
      let disposed = false;
      return {
        createView(contributionId, context): FrontendViewController {
          if (
            disposed ||
            contributionId !== MEMORY_MANAGER_CONTRIBUTION_ID
          ) {
            throw new Error("Memory manager contribution is unavailable.");
          }
          context.setTitle("Memory manager");
          let mounted = false;
          return {
            kind: "dom",
            mount(container): Disposable {
              if (mounted) {
                throw new Error("Memory manager view is already mounted.");
              }
              mounted = true;
              const dispose = render(
                () => (
                  <MemoryManagerView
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
              // The native host owns the mounted Solid root disposable. A
              // controller that never mounted has no additional resources.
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

function requireNarrowMemoryOperations(
  operations: MemoryManagerViewOperations,
): void {
  const keys = Reflect.ownKeys(operations).sort((left, right) =>
    String(left).localeCompare(String(right)),
  );
  if (
    keys.length !== 3 ||
    keys[0] !== "listUnresolvedForgetRequests" ||
    keys[1] !== "queryMemoryItems" ||
    keys[2] !== "requestForgetMemoryItem" ||
    typeof operations.listUnresolvedForgetRequests !== "function" ||
    typeof operations.queryMemoryItems !== "function" ||
    typeof operations.requestForgetMemoryItem !== "function"
  ) {
    throw new TypeError("Memory manager module operations are not narrowly bound.");
  }
}
