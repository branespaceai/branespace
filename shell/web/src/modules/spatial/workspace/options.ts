import type { Disposable } from "../../../composition/contracts";
import type { DomainRecordOperations } from "../../../contracts/domainRecords";
import type { FeedbackOperations } from "../../../contracts/feedback";
import { type SpatialSemanticRecordOperations } from "../../../contracts/spatial";

export interface SpatialModuleOptions {
  readonly domainRecords?: () => DomainRecordOperations | undefined;
  readonly semanticRecords?: () => SpatialSemanticRecordOperations | undefined;
  readonly feedback?: () => FeedbackOperations | undefined;
  readonly onFeedbackChanged?: () => void;
  readonly catalogRevision?: () => number;
  readonly onOpenRelevancePermissions?: () => void;
  readonly subscribeRelevanceAuthorizationInvalidation?: (listener: () => void) => Disposable;
}
