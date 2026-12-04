# Windows signing connectivity rehearsal

## Production PowerShell bootstrap

Render the direct install script from the frozen Core source and retain the exact
original bytes. Sign only that file with the selected Windows application publisher
and a trusted timestamp. On Windows, compare the two protected files using the
SHA-256 digests from the approved signing input and returned artifact.

```powershell
.\tools\web_shell\windows\signing\verify_bootstrap.ps1 -UnsignedPath $Original -SignedPath $Signed -UnsignedSha256 $OriginalSha256 -SignedSha256 $SignedSha256 -SignerSha256 $PublisherSha256
```

Pass the resulting JSON, both files and the independently selected certificate pin
to production download preparation. The direct bootstrap and the signed Chocolatey
package have separate publication inputs.

## Production Chocolatey recipe preparation

Use the frozen Core renderer, the Chocolatey-owned production Windows application archive and its exact payload manifest. Obtain the manifest SHA-256, package revision and production signer fingerprint from the independent release selection. The following commands run on the private Windows packaging host before the credential-bearing signing step.

```powershell
python -B -m tools.web_shell.windows.signing.chocolatey_recipe render --manifest $Manifest --sha256 $ManifestSha256 --revision $Revision --production-archive $Archive --signer-sha256 $SignerSha256 --output $NewRecipe
choco pack (Join-Path $NewRecipe 'branespace.nuspec') --outputdirectory $PrivatePackages --no-progress
```

For the Chocolatey Community Repository, pass `--community` to both `render`
and `admit-production`. The Community recipe declares `vcredist140` with an
inclusive minimum of 14.44.35228, the MSVC toolset used by the shipped x64
vector index. Chocolatey resolves this prerequisite before the first install.
The project-hosted package keeps its existing local-source installation and
the managed updater uses the exact package selected by the update offer.

Have the release custodian independently approve the complete packed unsigned `.nupkg` and its digest. Supply its unchanged bytes to the signer. Before exposing signing credentials, run the following admission check against those same inputs.

```powershell
python -B -m tools.web_shell.windows.signing.chocolatey_recipe admit-production --manifest $Manifest --sha256 $ManifestSha256 --revision $Revision --production-archive $Archive --signer-sha256 $SignerSha256 --package $UnsignedPackage --package-sha256 $ApprovedPackageSha256
```

Admission recomputes the archive digest, checks its protected owner, production origin, signer policy and release records, renders the recipe again, and matches the packed package to its trusted scripts and approved unsigned digest. A successful command prints that digest. Pass it to the existing native recipe signer and retain the distinct final NuGet author/timestamp, SHA-256 and exact payload observations. A timed-out signing request requires provider readback before any retry. The historical R&D workflow remains staging-only. Final signing requires an explicitly authorized protected operation. Publishing the signed recipe to Chocolatey Community is a later maintainer action.

## Enrolling a dedicated production signer

The release custodian approves the exact unsigned files. A separate eSigner
credential can authenticate those requests without someone entering a phone
code for every file. The production signer currently uses manual authentication.

1. In SSL.com, open **Orders**, select the code-signing order, and check its
   product, validation type and included signing credentials. SSL.com documents
   team sharing for organization-validated and EV code-signing certificates.
   Individual code-signing certificates are limited to their named subscriber.
   If the order has mixed validation labels, ask SSL.com whether it allows a
   separately revocable CI credential on the existing certificate, and what
   role and fee it requires.
   [Signing credentials](https://www.ssl.com/guide/esigner-signing-credential-guide/) ·
   [Current eSigner prices](https://www.ssl.com/guide/esigner-pricing-for-code-signing/)
2. Once SSL.com confirms eligibility, use a dedicated release account and enroll
   its own credential through the provider. For the documented team-sharing
   flow, SSL.com names `account_admin` or `owner` as the recipient role.
   The recipient opens the certificate details in their own account, sets a PIN
   and selects **Create OTP**. Provision only the release account's credentials
   into the protected private signer. Its enrollment can be disabled under
   **Signing Credentials** on the order. The owner's authenticator stays with
   the owner. If a separate organization certificate is needed, plan and
   test the publisher-pin transition with an installation that trusts the old
   certificate before using the new certificate for updates.
   [Team enrollment](https://www.ssl.com/how-to/team-sharing-for-esigner-document-and-ev-code-signing-certificates/) ·
   [SSL.com CI integration](https://www.ssl.com/how-to/integrating-esigner-with-ci-cd-pipelines-a-complete-setup-and-configuration-guide/)
3. Keep signing credentials outside public Core and the private acceptance
   builder. The historical workflow below requires Core itself to be private.
   A GitHub Team private environment can restrict deployment branches and hold
   secrets. Independent required environment reviewers for private repositories
   require an eligible Enterprise plan. On Team, a separately controlled private
   signer must enforce approval of the release inputs before using credentials.
   [GitHub environment controls](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments)
4. First verify credential access and the independently selected certificate
   fingerprint. Rehearse file admission and native signature and timestamp
   verification on disposable inputs before authorizing a production signing.
   CodeSignTool supports up to 100 ready files per batch with one OTP and
   counts each successfully signed file toward the subscription. Limit a batch
   to the exact approved files, pre-scan each file and verify each returned
   file. Build dependent catalogs and packages after their signed inputs are
   final. Record completed files and reconcile an interrupted request with the
   provider before retrying.
   [CodeSignTool batch signing](https://www.ssl.com/guide/esigner-codesigntool-command-guide/#ftoc-heading-8) ·
   [How signatures are counted](https://www.ssl.com/guide/esigner-pricing/)

## Preparing the files for one batch

Use the approved selection JSON and its independently recorded SHA-256. Each
entry in the array supplies `role`, `file`, `alias`, `bytes` and the unsigned
`sha256`. Keep the original in `$RoleRoot/<role>/<file>`. For example, two
architectures can both supply `install.ps1` under separate roles, with
`x64-install.ps1` and `arm64-install.ps1` as their flat provider names.
This helper supports the PowerShell scripts, catalogs and NuGet packages used
in the desktop batch. Each alias preserves its file format.

Run these commands from the Core checkout in a private working directory.
Choose fresh output directories outside the source and provider directories.

```powershell
$Batch = @('-B', '-m', 'tools.web_shell.windows.signing.batch',
           '--selection', $Selection, '--sha256', $ApprovedSelectionSha256)
python @Batch prepare --source $RoleRoot --output $Prepared
if ($LASTEXITCODE -ne 0) { throw 'Batch preparation failed.' }
$Inputs = Join-Path $Prepared 'files'
python @Batch check --inputs $Inputs
if ($LASTEXITCODE -ne 0) { throw 'The batch inputs differ from the approved selection.' }
```

Give that exact directory to the approved scanner and batch signer. Use a
separate empty provider output directory. Once all expected outputs are present,
restore their original filenames for the native checks.

```powershell
python @Batch restore --inputs $Inputs --returned $ProviderOutput --output $Review
if ($LASTEXITCODE -ne 0) { throw 'Reconcile the provider results before continuing.' }
```

The command reports each alias, role and both hashes. Review the files under
`$Review/files/<role>/<file>`. Before publication, verify the pinned publisher
and timestamp plus the corresponding script body, catalog manifest, or NuGet
package contents using the role's native verifier. A partial return remains
available for provider reconciliation. None of these commands contacts eSigner.

## Private staging workflow

This manual R&D check used the `windows-signing` GitHub environment on
`codex/macos-package-coordinator-rnd`. Its default `signing_access_only=true`
checks certificate loading without requesting a signature. With that input
explicitly false, it signs one inert executable and one file catalog, verifies
both with Windows against the owner-pinned certificate, then exercises the
existing complete-payload verifier and changed-payload refusal.
It neither builds nor publishes a release. Successful authentication alone is
not a successful signature or release qualification.

The rehearsal used four environment secrets, `ESIGNER_USERNAME`,
`ESIGNER_PASSWORD`, `ESIGNER_TOTP_SECRET` and `ESIGNER_CREDENTIAL_ID`.
`WINDOWS_SIGNER_SHA256` selected the public certificate pin.

The job downloads SSL.com eSigner CKA 1.1.2 using its recorded SHA-256, validates
its native signature and exact vendor certificate, and installs it only on the
disposable hosted runner. Microsoft SignTool signs and timestamps the executable;
CodeSignTool scans, signs and timestamps the catalog. The leaf certificate is
selected by its exact SHA-256; the first certificate in the Windows store is
never implicitly selected.

Only the sanitized phase/check report, fixed OAuth error codes and HTTP status
codes are retained. Vendor output and credential configuration are not uploaded; the adapter is unloaded and its local files
removed. The hosted runner is discarded afterward. No step automatically retries
a signing request. A timeout or failed response requires inspection before
another manual run. Choosing the full rehearsal requests two signatures from
the enrolled signing account; the default access check requests none.

References: [SSL.com automation](https://www.ssl.com/how-to/automate-esigner-ev-code-signing/)
and [CKA integration](https://www.ssl.com/how-to/how-to-integrate-esigner-cka-with-ci-cd-tools-for-automated-code-signing/).

The first issued-identity access check reported authentication failure during
configuration despite the vendor process returning zero. The probe now treats
that reported failure as a failure at configuration, before certificate loading.
Use the SSL.com account username shown in the profile; it can differ from the
website login email, or itself have email-address form. Do not reset the signing
PIN or TOTP merely for this check.

The separate `windows-signing-credential` focused check runs SSL.com's pinned
CodeSignTool 1.3.2 `credential_info` command with `ESIGNER_CREDENTIAL_ID`,
`ESIGNER_USERNAME` and `ESIGNER_PASSWORD`. Save the ID for the intended code
signing certificate in the same environment. This diagnostic does not receive
the TOTP secret, request a signature, or install a Windows key provider. It uses
the hosted Java 17 runtime and the portable vendor archive; only the fixed JAR
and production configuration are extracted. Credentials are direct process
arguments, without a shell, and raw responses are discarded. The report records
only closed error codes and whether certificate details were returned. That
result alone does not verify a signature or the certificate fingerprint.

Reference: [CodeSignTool commands](https://www.ssl.com/guide/esigner-codesigntool-command-guide/).


The corrected saved password passed both hosted `credential_info` and native CKA
certificate-loading checks on 2026-10-23. The first actual signing rehearsal
then stopped at x64 SignTool certificate selection. SSL.com's integration guide
explicitly recommends x86 SignTool for that adapter compatibility problem; the
probe now selects the x86 tool without changing the exact certificate pin.
Its debug output remains private. Only closed filter names and bounded remaining
certificate counts join the existing sanitized report. A signing failure is
inspected before another manual run; no fallback or automatic retry is added.

The x86 rehearsal passed certificate selection but stopped later during its
first signing call. A failed remote request remains unconfirmed. The probe now
also records a strictly shaped native SignTool error code and inspects the fixed
inert output files for a signature and timestamp after failure. Bounded provider
log inspection exposes only closed error facts; raw logs are not retained as
evidence. These observations do not turn an unconfirmed remote outcome into a
successful signature or authorize an automatic retry.

The provider's subsequent diagnostic required a pre-signing malware scan. The
executable rehearsal uses pinned CodeSignTool 1.3.2 `scan_code` before SignTool.
It supplies the explicit Credential ID, uses direct process arguments, and
disables vendor file logging. Signing requires the
scanner's exact positive result, no reported error, and unchanged input bytes.
The selected certificate's malware protection stays enabled. The scanner and
its temporary files are removed with the adapter; access-only checks do not scan.

Reference: [SSL.com pre-signing scan with CKA](https://www.ssl.com/guide/how-to-use-pre-signing-malware-scan-with-ssl-com-esigner/amp/).


The scanned executable passed native signature, exact certificate and timestamp
verification in hosted run `40029069232`. The catalog scan passed too, but its
subsequent CKA/SignTool request still required scanning of the signing hash.
That result is retained; it does not authorize an automatic retry. The corrected
route uses CodeSignTool's own catalog signing with `-malware_block`,
so its scanner and signer share the catalog digest implementation. The tool
writes a separate output; the original catalog is replaced only after unchanged
input and native signature, exact signer and timestamp verification. The same
explicit Credential ID is supplied. No protection setting is disabled.

Hosted run `40030555277` passed on the corrected catalog route: both signatures
and timestamps validate against the exact owner certificate, the complete
payload verifier accepts the original inputs, and rejects a changed archive.
Two signatures were requested; certificate unloading completed. This closes
the issued-identity connectivity rehearsal, not application release qualification.


The separate `windows-signing-application` focused workflow builds the desktop,
service and installer entrypoints from the selected private source revision.
It requires `signing_access_only=false`. Native compilation and twelve focused
admission/failure tests run before the signing step receives credentials. Each
entry is scanned, signed and verified with Windows against the owner certificate
and a timestamp. The signing input directory accepts exactly those three
unsigned x64 images; additional files, named streams and mismatched profiles
are refused before remote calls.

Only after all three signatures verify does `native-inputs.json` record their
source revision and original/signed hashes. A partial batch retains diagnostics
and never retries or emits that completed-set record. The private workflow
artifact retains only those entries, build source hashes and the sanitized
result for seven days, using the pinned
[artifact action](https://github.com/actions/upload-artifact). It excludes vendor
configuration and logs. Require the workflow/result to pass as well as native
signature verification before consuming its outputs.

The signed desktop and service bytes must be selected **before** runtime
preparation records their hashes. The installer remains an acquisition input
outside the runtime. Final application assembly, authenticated archive/catalog
construction and qualification are subsequent steps; signed entrypoints alone
do not constitute an installable release.

The native Python test harness clears only inherited `PSModulePath` when it
starts Windows PowerShell. This follows Microsoft's documented
[PowerShell 7 child-process behavior](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_psmodulepath):
a Python intermediary otherwise carries the newer shell's modules into Windows
PowerShell 5.1. No machine or user environment setting is changed.

Private [run 40038865875](https://github.com/branespaceai/branespace/actions/runs/40038865875)
passed the actual three-entry build/sign/verify path. Their downloaded hashes
and build inputs were checked, and all three signatures and timestamps also
verified on the separate Windows VM. This is native-entry R&D evidence; complete
application delivery is checked separately below.

The `windows-signing-payload` focused check signs one application catalog.
`signing_access_only` must be false. Its inputs are the exact closed
`windows_payload_manifest` text and independently selected
`windows_payload_manifest_sha256` from
`tools.web_shell.windows.delivery.payload`. They contain public release
coordinates and file hashes, never credentials. The job validates the selection
before receiving signing secrets, constructs the native SHA-256 catalog, and
uses the existing single-attempt CodeSignTool route. This route installs no key
provider and loads no certificate into the Windows store. Native signature,
exact signer, timestamp and exact manifest membership must all pass.

Only the catalog, unchanged manifest and sanitized report are retained in a
seven-day private artifact. An incomplete artifact is diagnostic data; callers
must check the successful report and reverify the complete payload on Windows
before using it. This small signing step does not rebuild or resign the three
native entries and does not publish an application.

Private [run 40043113368](https://github.com/branespaceai/branespace/actions/runs/40043113368)
passed the application-catalog path at
`8d20b3fdc4365abc995615dde4a08098c27970f5`. The signing job took 105 seconds
and made one scan/signing request. Its exact manifest and catalog hashes matched
the downloaded artifact. The Windows VM independently verified both payload
signatures, timestamps and the complete 92,442,416-byte application archive.
The generated PowerShell installer then passed installation, a same-package
update and explicit uninstall with an empty consumer inventory. The ordinary
account verified the installed application before and after the update and
could not write its runtime metadata. This is Windows Server 2025 R&D, with
no instance creation, running-instance update or Windows client qualification.


## Native NuGet feasibility

The `windows-signing-nuget` focused check signs one fixed inert `.nupkg`, then
uses Microsoft's NuGet 7.9.0 verifier with the existing owner certificate pin.
Select `signing_access_only=false` explicitly. The signing job never installs or publishes the package, which contains only a
readme. This is preparation for authenticating
Chocolatey recipe contents; it does not finish Chocolatey's in-app Update path.

Before the signing step receives credentials, four native checks accept an
unchanged Microsoft package and reject a different signer, changed contents and
an unsigned copy. Seven focused scan/signing tests also run. The verifier is
pinned by its official download hash and validated with Windows Authenticode.
Verification uses an explicit configuration, online revocation checks, the exact
SHA-256 certificate pin, and requires a verified author signature and timestamp.

The issued-identity step uses CodeSignTool's documented NuGet route with its
legacy timestamp endpoint and malware protection enabled. It requests one
signature, preserves the unsigned input, and validates the separate output.
A failed or timed-out remote request remains unconfirmed and is never retried
automatically. Only the inert signed package and sanitized result are retained
privately for seven days. No application release is constructed or qualified.

The issued-identity checks now live in `windows-signing.yml`, called by the
existing manual `ci.yml` entry point. The private-repository, exact R&D branch,
manual-dispatch and `windows-signing` environment restrictions remain in both
layers. The caller forwards only the four named eSigner secrets; the called job
resolves them through the restricted environment and exposes them only to the
signing step. No other repository secrets are inherited.

References: [Microsoft native verification](https://learn.microsoft.com/en-us/nuget/reference/cli-reference/cli-ref-verify)
and [SSL.com NuGet signing](https://www.ssl.com/how-to/code-signing-nuget-packages-with-esigner/).


Private [run 40055474849](https://github.com/branespaceai/branespace/actions/runs/40055474849)
passed at `2b776de278198b080fd35d038c15a0078591fdeb` on 2026-10-24.
The Windows job took 2 minutes 33 seconds and made one signing request with
malware protection enabled. Native NuGet verification accepted the exact owner
certificate, author signature and timestamp. No CKA/key-store installation was
needed for this route.

The Windows VM independently verified the 12,476-byte signed inert package,
SHA-256 `89073d62f04ef1250a63e4fa783ed1575a9705bd38d12b4171563c76bb850ea9`.
Chocolatey 2.7.4 then installed and removed that file-only fixture in a fresh
standard-user directory. Machine/user environment settings were unchanged; no
Branespace application, instance or database was installed. The earlier run
`40055199131` stopped before any signing request because the reusable caller had
not explicitly forwarded its environment secrets. Its failure log is retained.

The combined local result is
`/private/tmp/brane-nuget-verification-20261024/complete-result.json`. Seven
focused signing tests, four native signature acceptance/refusal cases, native
package construction, Ruff, YAML checks and repository structure checks passed.
The full Chocolatey application and in-app Update integration remain open.


## Complete Chocolatey recipe signing

The private `windows-signing-chocolatey` selection uses the manifest and hash
from a completed Chocolatey-owned application build, plus its explicit
`windows_package_revision`. Select `signing_access_only=false`. The trusted
source supplies the staging origin and certificate pin; dispatch inputs cannot
supply another server, script or package URL.

Before signing credentials enter the process, the existing renderer prepares the
recipe and Chocolatey 2.7.4 packs it. A readback compares its inventory, metadata,
scripts and manifest with the generated source. The signing step captures that
exact package hash and rechecks it before one scan/signing request. It then uses
the native NuGet author/timestamp verifier and the existing installed-package
admission checks, including the unchanged payload manifest and package revision.
The signer does not execute or install the recipe. The original unsigned package
is preserved in the runner workspace; only the signed recipe and sanitized
result join the seven-day private artifact. A partial or unconfirmed result is
never retried automatically.

The focused VM check passed 22 signing/recipe tests and real Chocolatey packing,
without signing requests. The complete 95,467,332-byte Chocolatey application
also passed independent Windows verification after catalog signing in
[private run 40067547652](https://github.com/branespaceai/branespace/actions/runs/40067547652),
at Core `69506606268437c13c51ad0a052d3662d5fc79e6`. The catalog job requested one
signature and passed.

The complete recipe then passed
[private run 40068314247](https://github.com/branespaceai/branespace/actions/runs/40068314247)
at `0732676347ea553f5deb7106bb32c5d6dc6452fa`. It requested one signature.
The 23,136-byte `branespace.0.1.0-rc0001r0001.nupkg` has SHA-256
`0b8bad5d0a0bcd1f8a6f5264dcf54b4fae841ab58ec4e0841463e71274007d53`.
Independent readback matched all four embedded tool files to the trusted renderer;
the separate Windows Server 2025 VM also verified its pinned author, timestamp,
manifest, revision and compatibility selection through normal package admission.

The real Chocolatey installation and fresh ordinary-user Core/Shell startup passed
on that VM. See [the application rehearsal](../chocolatey/README.md#full-application-rehearsal).
These are R&D observations. Running-instance upgrades, interrupted repair and
release qualification remain separate until their results are recorded.
