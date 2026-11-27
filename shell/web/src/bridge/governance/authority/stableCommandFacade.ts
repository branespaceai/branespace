/** Stable command identities and shape checks across Shell authority generations. */

import type {
  AgenticViewAttribution,
  AgenticViewOperations,
} from "../../../contracts/agents/agentic";
import type { TrustedCommandOperations } from "./trustedShellSession";
import type { PluginLifecycleMutationOptions, PluginLifecycleMutationResult, PluginLifecycleOperation } from "../../../contracts/plugins/pluginLifecycle";
import type { AgenticViewReceiptBinding, AgenticViewReceiptCustody } from "../../agents/agenticClient";
import { ApiClientError } from "../../transport/apiClient";

export interface ResolvedOperations<T extends object> {
  readonly generation: number;
  readonly operations: T;
}

type OperationRecord = Record<string, unknown>;

interface OperationShape {
  readonly [key: string]: true | OperationShape;
}

export class ManagedRuntimeCoordinationRequiredError extends Error {
  constructor(readonly operation: PluginLifecycleOperation) {
    super(
      `Plugin lifecycle operation ${operation} requires managed runtime coordination.`,
    );
    this.name = "ManagedRuntimeCoordinationRequiredError";
  }
}

export function createCommandFacade(
  resolve: () => ResolvedOperations<TrustedCommandOperations>,
  shape: OperationShape,
): TrustedCommandOperations {
  const coordinatedLifecycleOperations = [
    "installPlugin",
    "enablePlugin",
    "disablePlugin",
    "uninstallPlugin",
    "activatePlugin",
  ] as const;
  const facade = createOperationFacade(
    resolve,
    shape,
    new Set(["bindAgenticView", ...coordinatedLifecycleOperations]),
  );
  for (const [key, operation] of [
    ["installPlugin", "install"],
    ["enablePlugin", "enable"],
    ["disablePlugin", "disable"],
    ["uninstallPlugin", "uninstall"],
    ["activatePlugin", "activate"],
  ] as const) {
    Object.defineProperty(facade, key, {
      enumerable: true,
      configurable: false,
      writable: false,
      value() {
        return Promise.reject(
          new ManagedRuntimeCoordinationRequiredError(operation),
        );
      },
    });
  }
  Object.defineProperty(facade, "bindAgenticView", {
    enumerable: true,
    configurable: false,
    writable: false,
    value(attribution: AgenticViewAttribution): AgenticViewOperations {
      const retainedAttribution = Object.freeze({
        moduleId: attribution.moduleId,
        viewId: attribution.viewId,
      });
      const receipts: AgenticViewReceiptCustody = {};
      const bind = (commands: TrustedCommandOperations) =>
        (commands.bindAgenticView as AgenticViewReceiptBinding)(retainedAttribution, receipts);
      const initial = resolve();
      let boundGeneration = initial.generation;
      let bound = bind(initial.operations);
      const boundShape = captureOperationShape(bound, "agentic view commands");
      return createOperationFacade(
        () => {
          const current = resolve();
          if (current.generation !== boundGeneration) {
            const replacement = bind(current.operations);
            assertCompatibleOperationSet(boundShape, replacement, "agentic view commands");
            bound = replacement;
            boundGeneration = current.generation;
          }
          return { generation: boundGeneration, operations: bound };
        },
        boundShape,
      );
    },
  });
  return Object.freeze(facade) as TrustedCommandOperations;
}

function createOperationFacade<T extends object>(
  resolve: () => ResolvedOperations<T>,
  shape: OperationShape,
  omitted = new Set<string>(),
): T {
  const facade: OperationRecord = {};
  for (const key of Object.keys(shape)) {
    if (omitted.has(key)) continue;
    const expected = shape[key];
    if (expected === true) {
      Object.defineProperty(facade, key, {
        enumerable: true,
        configurable: false,
        writable: false,
        value(...args: unknown[]) {
          try {
            const current = resolve().operations as OperationRecord;
            const operation = current[key];
            if (typeof operation !== "function") {
              throw new Error(`Current Shell operation ${key} is unavailable.`);
            }
            return Reflect.apply(operation, current, args);
          } catch (error) {
            return Promise.reject(error);
          }
        },
      });
      continue;
    }
    if (expected !== undefined) {
      Object.defineProperty(facade, key, {
        enumerable: true,
        configurable: false,
        writable: false,
        value: createOperationFacade(
          () => {
            const current = resolve();
            const nested = (current.operations as OperationRecord)[key];
            if (!isOperationRecord(nested)) {
              throw new Error(`Current Shell operation group ${key} is unavailable.`);
            }
            return { generation: current.generation, operations: nested };
          },
          expected,
        ),
      });
      continue;
    }
    throw new Error(`Shell operation shape ${key} is unsupported.`);
  }
  return facade as T;
}

export function assertCompatibleOperationSet(
  expected: OperationShape,
  actual: object,
  label: string,
): void {
  const actualRecord = actual as OperationRecord;
  const expectedKeys = Object.keys(expected).sort();
  const actualKeys = Object.keys(actualRecord).sort();
  if (
    expectedKeys.length !== actualKeys.length ||
    expectedKeys.some((key, index) => key !== actualKeys[index])
  ) {
    throw new Error(`Replacement ${label} shape is incompatible.`);
  }
  for (const key of expectedKeys) {
    const expectedValue = expected[key];
    const actualValue = actualRecord[key];
    if (expectedValue === true) {
      if (typeof actualValue !== "function") {
        throw new Error(`Replacement ${label} shape is incompatible.`);
      }
    } else if (expectedValue !== undefined) {
      if (!isOperationRecord(actualValue)) {
        throw new Error(`Replacement ${label} shape is incompatible.`);
      }
      assertCompatibleOperationSet(expectedValue, actualValue, `${label}.${key}`);
    }
  }
}

export function captureOperationShape(value: object, label: string): OperationShape {
  const record = value as OperationRecord;
  const shape: Record<string, true | OperationShape> = {};
  for (const key of Object.keys(record)) {
    const operation = record[key];
    if (typeof operation === "function") {
      shape[key] = true;
    } else if (isOperationRecord(operation)) {
      shape[key] = captureOperationShape(operation, `${label}.${key}`);
    } else {
      throw new Error(`Shell operation shape ${label}.${key} is unsupported.`);
    }
  }
  return Object.freeze(shape);
}

function isOperationRecord(value: unknown): value is OperationRecord {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function isDefiniteCommandRejection(error: unknown): boolean {
  return error instanceof ApiClientError && error.status !== undefined
    && [400, 401, 403, 404, 405, 409, 413, 415, 422].includes(error.status);
}

export function dispatchPluginLifecycleMutation(
  commands: TrustedCommandOperations,
  operation: PluginLifecycleOperation,
  options: PluginLifecycleMutationOptions,
): Promise<PluginLifecycleMutationResult> {
  switch (operation) {
    case "install":
      return commands.installPlugin(options);
    case "enable":
      return commands.enablePlugin(options);
    case "uninstall":
      return commands.uninstallPlugin(options);
    case "disable":
      return commands.disablePlugin(options);
    case "activate":
      return commands.activatePlugin(options);
  }
}
