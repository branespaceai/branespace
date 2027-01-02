import { FunctionToolProfileToolsChangedError } from "../../../contracts/functionTools/functionToolGrants";
import { FunctionToolPreparationStorageBusyError } from "../../../contracts/functionTools/functionToolRuns";
import { isSkillReferenceRejection, SKILL_REFERENCE_HTTP } from "../../agents/agentSessionClient";
import { ApiClientError } from "../../transport/apiClient";
import { isProfileToolsChangedHttp, PROFILE_TOOLS_CHANGED_HTTP } from "../profiles/functionToolProfileErrors";

export const SUBMISSION_REFUSAL_HTTP = {
  ...PROFILE_TOOLS_CHANGED_HTTP,
  ...SKILL_REFERENCE_HTTP,
  503: ["profile_preparation_storage_busy"],
} as const;

/** Match a known refusal on submission or its retained receipt. */
export function submissionRefusal(error: unknown) {
  if (isSkillReferenceRejection(error)) return error;
  if (isProfileToolsChangedHttp(error)) return new FunctionToolProfileToolsChangedError();
  if (error instanceof ApiClientError && error.kind === "http" && error.status === 503 &&
    error.detailCode === "profile_preparation_storage_busy") return new FunctionToolPreparationStorageBusyError();
}
