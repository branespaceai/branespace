export interface BraveSearchConfigurationStatus {
  readonly configured: boolean;
}

export type BraveSearchManagedProfileReconciliation =
  | "completed"
  | "not_applicable"
  | "required";

export type BraveSearchConfigurationResult =
  | {
      readonly outcome: "configured";
      readonly configured: true;
      readonly managedProfileReconciliation: BraveSearchManagedProfileReconciliation;
    }
  | {
      readonly outcome: "refused";
    }
  | {
      readonly outcome: "outcome_unknown";
    };

export interface BraveSearchConfigurationInspectionOptions {
  readonly signal?: AbortSignal;
}

export interface BraveSearchApiKeyConfigurationOptions {
  readonly apiKey: string;
  readonly signal?: AbortSignal;
}

/** The only authority exposed to the audited bundled manager module. */
export interface BraveSearchManagerViewOperations {
  inspectConfiguration(
    options?: BraveSearchConfigurationInspectionOptions,
  ): Promise<BraveSearchConfigurationStatus>;
  configureApiKey(
    options: BraveSearchApiKeyConfigurationOptions,
  ): Promise<BraveSearchConfigurationResult>;
}
