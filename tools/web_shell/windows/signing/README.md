# Windows release signing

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

Admission recomputes the archive digest, checks its protected owner, production origin, signer policy and release records, renders the recipe again, and matches the packed package to its trusted scripts and approved unsigned digest. A successful command prints that digest. Pass it to the existing native recipe signer and retain the distinct final NuGet author/timestamp, SHA-256 and exact payload observations. A timed-out signing request requires provider readback before any retry. Final signing requires an explicitly authorized protected operation. Publishing the signed recipe to Chocolatey Community is a later maintainer action.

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
   builder.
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

Native executables require a separate approved signing operation. Check the
exact source selection, executable hashes, publisher and timestamps before
using them to prepare a payload. The batch helper above accepts only scripts,
catalogs and NuGet packages.

The [private staging rehearsal](https://github.com/branespaceai/branespace/blob/8392d9d843e7068c8cb29391ba39e10779a22427/tools/web_shell/windows/signing/README.md#private-staging-workflow)
records the retired dispatch instructions and their results.
