import {
  FunctionToolProfileMutationError,
  type FunctionToolProfile,
  type FunctionToolProfileOperations,
} from "../../../../contracts/functionTools/functionTools";
import type { ConnectionOperations } from "../../../../contracts/connections/connections";
import type { RemoteToolOperations } from "../../../../contracts/connections/remoteTools";
import type { FunctionToolGrantOperations } from "../../../../contracts/functionTools/functionToolGrants";
import { createSavedProfilesController } from "../catalog/savedProfilesController";

export interface FunctionToolProfileServices {
  readonly profiles: FunctionToolProfileOperations | undefined;
  readonly remoteTools: RemoteToolOperations | undefined;
  readonly connections: ConnectionOperations | undefined;
  readonly grants?: FunctionToolGrantOperations;
}

export function createFunctionToolProfilesController(props: {
  readonly operations: FunctionToolProfileOperations | undefined;
  readonly onChanged?: () => void;
}) {
  return createSavedProfilesController(props, {
    list: (operations, after, signal) =>
      operations.listFunctionToolProfiles({ limit: 50, afterPresetId: after, signal }),
    items: (page) => page.presets,
    next: (page) => page.nextAfterPresetId,
    id: (profile: FunctionToolProfile) => profile.presetId,
    remove: (operations, profile, signal) =>
      operations.deleteFunctionToolProfile({
        presetId: profile.presetId,
        expectedRevision: profile.revision,
        signal,
      }),
    MutationError: FunctionToolProfileMutationError,
    readError: "Function-tool profiles could not be read. Refresh to inspect their saved state.",
    savedNotice: "Profile saved.",
  });
}

export type FunctionToolProfilesController = ReturnType<
  typeof createFunctionToolProfilesController
>;
