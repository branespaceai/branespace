import {
  RoutingProfileMutationError,
  type RoutingProfile,
  type RoutingProfileOperations,
} from "../../../../contracts/routing/routingProfiles";
import { createSavedProfilesController } from "../catalog/savedProfilesController";

export function createRoutingProfilesController(props: {
  readonly operations: RoutingProfileOperations | undefined;
  readonly onChanged?: () => void;
}) {
  return createSavedProfilesController(props, {
    list: (operations, after, signal) =>
      operations.listProfiles({ limit: 50, afterProfileId: after, signal }),
    items: (page) => page.profiles,
    next: (page) => page.nextAfterProfileId,
    id: (profile: RoutingProfile) => profile.profileId,
    remove: (operations, profile, signal) =>
      operations.deleteProfile({
        profileId: profile.profileId,
        expectedRevision: profile.revision,
        signal,
      }),
    MutationError: RoutingProfileMutationError,
    readError: "Router profiles could not be read. Refresh to inspect their saved state.",
    savedNotice: "Profile saved. Review routing access and the destination profiles before sending.",
  });
}

export type RoutingProfilesController = ReturnType<
  typeof createRoutingProfilesController
>;
