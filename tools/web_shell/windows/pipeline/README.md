# Hosted Windows application preparation

The private `windows-application` CI selection captures exact Core and starter
plugin commits on Ubuntu, then prepares the actual Windows runtime on a native
Windows runner. It uses the same offline runtime preparer as the complete signed
package rehearsal. This workflow is R&D: it creates no instance, installs no
application, requests no signatures and publishes no release.

The source job builds Core from its selected Git archive, captures the starter
catalog through the existing source reader, and downloads only the exact public
wheel and Python hashes. `dependencies.toml` retains the versions already tested
on Windows. Core is built separately; the resulting lock includes its observed
wheel hash. Native dependency closure, installed file ownership, imports, TLS,
SQLite, ANN and relocation are checked by the existing preparer.

`native-inputs.json` selects an already-signed private Actions artifact. Its exact
entry hashes and normalized build-source hashes are checked before reuse. A
native source change requires an explicitly selected new signed build; the
preparer never signs or silently substitutes another artifact. The selected
artifact has seven-day R&D retention, so this selection is not a permanent
production distribution source.

The `application-build` environment is limited to
`codex/macos-package-coordinator-rnd`. `STARTER_SOURCE_TOKEN` is a fine-grained
GitHub token with Contents read access only to `branespaceai/branespace_plugins`.
The checkout does not persist credentials. The ordinary workflow token has only
Contents and Actions read access. No signing environment secrets are inherited.
Repository deploy keys are disabled, so this path preserves that setting.

Dispatch `ci.yml` on the selected R&D branch with `focused_check` set to
`windows-application`. Input and prepared-runtime artifacts remain private for
seven days. A failed attempt retains build logs and native progress records.
The source job passes its exact archive hash to Windows; partial results cannot
become a prepared runtime. Inspect failures before starting a fresh attempt.

This slice ends at the prepared runtime and desktop input record. Hosted Shell
assembly, catalog signing, publication and the complete installed-application
rehearsal remain separate steps. The existing complete signed package lifecycle
has been exercised on the Windows VM through local orchestration.
