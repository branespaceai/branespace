import type { Disposable } from "../../../composition/contracts";
import type { DomainRecordOperations } from "../../../contracts/records/domainRecords";
import type { FeedbackOperations } from "../../../contracts/feedback/feedback";
import { type SpatialSemanticRecordOperations } from "../../../contracts/relevance/spatial";

export interface SpatialModuleOptions {
  readonly domainRecords?: () => DomainRecordOperations | undefined;
  readonly semanticRecords?: () => SpatialSemanticRecordOperations | undefined;
  readonly feedback?: () => FeedbackOperations | undefined;
  readonly onFeedbackChanged?: () => void;
  readonly catalogRevision?: () => number;
  readonly onOpenOperationalStatus?: () => void;
  readonly onOpenIndexing?: () => void;
  readonly onOpenRelevancePermissions?: (category: "query" | "maintenance") => void;
  readonly subscribeRelevanceAuthorizationInvalidation?: (listener: () => void) => Disposable;
}
