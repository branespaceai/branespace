# branespace licensing policy

This file explains the intended licensing boundaries of the branespace project.
It is a policy summary, not a substitute for the license texts themselves.

## Main branespace repository

Unless a file or directory contains an explicit different license notice, the
software, source code, tests, documentation, schemas, Web Shell, and other
copyrightable material in the main branespace repository are licensed under:

> **GNU Affero General Public License, version 3 only**
>
> SPDX identifier: `AGPL-3.0-only`

The complete license text is in [`LICENSE`](LICENSE) and
[`LICENSES/AGPL-3.0-only.txt`](LICENSES/AGPL-3.0-only.txt).

“Version 3 only” is deliberate. It does not automatically authorize use under a
future version of the GNU Affero General Public License.

## Network interaction

The AGPL contains requirements that apply when users interact with a modified
covered program over a computer network. A deployed interactive branespace
surface should provide a clear way for those users to obtain the corresponding
source required by the license. The project should retain a visible **Source**
link in network-accessible user interfaces and deployment documentation.

## Standalone SDKs, protocols, and interoperability packages

The project may publish genuinely standalone interoperability materials under
the **Apache License 2.0** to encourage broad ecosystem adoption. Suitable
candidates include independently packaged:

- protocol and schema packages;
- generated client types;
- remote client libraries;
- plugin-development SDKs that do not incorporate AGPL-covered implementation
  code;
- minimal examples that communicate with branespace only through documented
  external contracts.

Such a package is Apache-licensed only when its own repository or package root
explicitly says so and contains the Apache 2.0 license text. Nothing in the
main branespace repository becomes Apache-licensed merely because
[`LICENSES/Apache-2.0.txt`](LICENSES/Apache-2.0.txt) is present.

## Plugins

This policy grants no blanket proprietary-plugin or linking exception.

Whether a particular plugin is a separate work or part of one combined covered
work depends on the technical relationship and applicable law. In-process
Python plugins that import branespace APIs, exchange rich internal objects, or
share runtime structures may raise different licensing questions from an
independent process or iframe communicating only through a documented external
protocol.

The project should therefore:

1. license official first-party in-process plugins under `AGPL-3.0-only`;
2. keep standalone remote/IPC/HTTP/iframe SDKs and protocol packages capable of
   being licensed separately under `Apache-2.0`;
3. avoid promising that arbitrary proprietary in-process plugins are permitted
   until a specialist reviews the actual plugin boundary; and
4. add any future plugin exception only as a separately reviewed legal and
   architectural decision.

Third-party plugins must declare their own license. Publication in an official
registry does not by itself change or validate that license.

## Commercial licensing

The copyright holder may offer separate commercial terms for organizations
that want rights beyond the AGPL terms, including proprietary distribution or
embedding arrangements. A commercial license is a separate written agreement;
it does not reduce anyone's rights under the AGPL for copies received under the
AGPL.

Commercial-license enquiries may be directed to:

```text
licensing@branespace.ai
```

Replace that address before publication if it is not operational.

## Contributions and relicensing rights

To preserve the ability to enforce the AGPL and offer separate commercial
licenses, the project should not merge non-trivial outside contributions until
an appropriate contributor agreement has been reviewed and adopted.

The intended contributor model is:

- contributors retain copyright in their contributions;
- contributors grant the project sufficient copyright and patent rights to
  use, distribute, enforce, and relicense accepted contributions;
- corporate contributors provide appropriate employer authorization; and
- contribution terms do not weaken the public AGPL license.

A Developer Certificate of Origin alone does not necessarily supply all rights
needed for a future proprietary commercial license. The final ICLA/CCLA or
copyright-assignment approach should be reviewed by counsel before public
contributions are accepted.

## Trademarks and branding

The software licenses do not grant permission to use the `branespace`,
`branespace.ai`, associated logos, or other project marks in a way that implies
sponsorship, endorsement, or an official distribution. A separate trademark
policy should govern compatible distributions, forks, plugin publishers, and
the official registry.

## Third-party material

Dependencies, vendored files, generated artifacts containing third-party
material, fonts, icons, screenshots, and other incorporated works remain under
their respective licenses. Their notices must be preserved. The project
license cannot grant rights that the project does not own.

## User content and generated output

The branespace software license does not, merely by operating on data, claim
ownership of a user's prompts, files, branes, conversations, or generated
outputs. Rights in particular inputs and outputs may still depend on their
contents, source materials, model-provider terms, and applicable law.

## No legal warranty

This policy records the project's intended licensing model. It is not legal
advice and does not replace review by counsel familiar with Czech/EU and the
relevant distribution jurisdictions.
