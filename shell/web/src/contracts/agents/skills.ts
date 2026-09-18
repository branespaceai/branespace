export interface SkillDescriptor {
  readonly id: string;
  readonly plugin_id: string;
  readonly plugin_version: string;
  readonly name: string;
  readonly description: string;
  readonly manifest_digest: string;
  readonly runtime_artifact_revision: string;
}

export interface SkillPackage {
  readonly skill: SkillDescriptor;
  readonly files: Readonly<Record<string, string>>;
  readonly editable: boolean;
}

export interface SkillOperations {
  list(signal?: AbortSignal): Promise<readonly SkillDescriptor[]>;
  read(id: string, signal?: AbortSignal): Promise<SkillPackage>;
  save(input: {
    files: Readonly<Record<string, string>>;
    plugin_id?: string;
    expected_manifest_digest?: string;
  }): Promise<void>;
}
