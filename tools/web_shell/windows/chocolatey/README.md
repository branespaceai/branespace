# Chocolatey recipe — R&D

This renderer creates a private, explicit-release recipe for the existing Windows
bootstrap. It does not publish a package or establish release qualification.

From the repository root, run:

```powershell
python -B -m tools.web_shell.windows.chocolatey.render --help
```

Supply the selected channel, immutable HTTPS release directory, version,
architecture, compatibility hash, archive hash/size and owner-selected certificate
pins. The output directory must be new. Then use Chocolatey's normal `choco pack
<output>/branespace.nuspec --outputdirectory <private-feed>` command.

The recipe installs into `Program Files/Branespace`, outside Chocolatey's recipe
directory. Both installation and upgrade call the shared authenticated bootstrap.
An upgrade keeps the installed application until the native coordinator has
prepared every registered instance. Active work or unavailable accounts can
postpone the operation; an uncertain result retains diagnostics for explicit
inspection. There is no automatic force-stop or retry.

Explicit uninstall uses the same bootstrap and native removal owner. It verifies
the selected signed manifest, catalog and installer without downloading the
application archive. Instance data stays with each ordinary account. A network
connection to that immutable release directory is required for this acquisition.

Versions retain their exact Core spelling in the embedded download selection.
Chocolatey prereleases use a single padded label: `0.1.0rc2` becomes
`0.1.0-rc0002`. Alpha and beta use `alpha0001` and `beta0001`. Padding preserves
numeric prerelease order in clients using lexical ordering; stable versions retain
their three numeric components. Scripts never derive trusted release coordinates
from Chocolatey's normalized environment version.

The package carries scripts, not application binaries. The initial recipe is a
trust input. Neither a release server nor its manifest selects signing trust.
Production signing, real running-instance composition and publication are separate
remaining checks.

The native CI rehearsal uses real `choco pack/install/upgrade/uninstall` with a
private local feed, loopback HTTPS and disposable certificates. Its applications
are inert fixtures; it does not open a user's database.

References: [script packages](https://docs.chocolatey.org/en-us/guides/create/create-script-package/),
[version normalization](https://docs.chocolatey.org/en-us/choco/features/version-number-normalization/).

The focused rehearsal passed on 2026-10-22 with Chocolatey 2.7.4: two locally
packed versions, installation, rejected truncated upgrade with the old package
preserved, successful upgrade, uninstall, reinstall and another uninstall.
See [the lifecycle checkpoint](../../../../docs/design/platforms/personal-desktop-lifecycle.md)
for exact source/run coordinates and the remaining running-Core checks.
