# Allow vendor uninstall scripts to skip upgrades

**Withdrawn locally on 2026-10-26. Do not submit.** The owner rejected making
Branespace distribution depend on an upstream Homebrew change. This document
and its patch are retained only as historical R&D evidence. The current route
must use released, unmodified Homebrew and adapt Branespace's own lifecycle.

This is a private submission draft, refreshed against Homebrew/brew
`8d799352d3ff25e726867ce3a8c989461df25ab2` on 2026-10-25. Nothing has been
submitted upstream. The patch is `lifecycle-proposal.patch` beside this file.
Before publication, the owner must review the patch and public text under
[Homebrew's contribution policy](https://github.com/Homebrew/brew/blob/main/CONTRIBUTING.md).
The final AI checkbox and contributor-attestation checkbox are intentionally
unchecked; they require the human submitter's review and commitment.

## Proposed pull request body

Casks using a vendor installer and uninstaller currently run the old uninstaller
before the replacement installer during an upgrade. Some vendor installers need
the existing installation to coordinate running services and perform their own
replacement transaction. Their full uninstaller is appropriate only for explicit
removal.

This adds an optional boolean to `uninstall script:` and `early_script:`:

```ruby
installer script: { executable: "vendor.sh", args: ["install"] }
uninstall script: {
  executable:     "vendor.sh",
  args:           ["remove"],
  must_succeed:   true,
  run_on_upgrade: false,
}
```

The default remains `true`. Setting it to `false` skips only that script during
`brew upgrade` and `brew reinstall`. Explicit uninstall still runs the script,
including its existing failure handling. Other uninstall directives are unchanged.
The option is retained in installed JSON metadata and removed from the arguments
passed to the script runner.

The existing `on_upgrade:` option applies to `signal:` and cannot express this
vendor-script distinction. Changing to `pkgutil:` does not solve it. This avoids
requiring a legacy Ruby flight or an override of internal artifact methods.
It adds no updater, rollback behaviour or application-specific logic to Homebrew.

### Observed behaviour

Using local ZIP archives and inert vendor scripts in a disposable prefix, the
current unpatched version records the following after installing version 1,
changing the recipe to version 2 and running `brew upgrade --cask`:

```text
install 1 missing
remove 1 1
install 2 missing
```

With this patch and `run_on_upgrade: false`, the replacement installer instead
sees version 1 still present. Same-version reinstall also skips removal. Explicit
uninstall continues to invoke the vendor's removal script.

### Verification

Verified on macOS arm64 against Homebrew/brew
`8d799352d3ff25e726867ce3a8c989461df25ab2`, using its portable Ruby 4.0.9:

- Applied only the new spec first: `./bin/brew tests --only=cask/artifact/uninstall:20`
  failed both script/early-script examples on stock Homebrew. The same two
  examples passed after applying the implementation.
- `./bin/brew lgtm` and `./bin/brew lgtm --online` passed global type checking,
  style and both affected RSpec files. The patch adds twelve examples covering both script types, upgrade,
  reinstall, explicit removal, unchanged defaults and invalid option values.
- Real `brew` commands with inert fixtures verified successful upgrade/reinstall,
  a busy installer refusing before file changes, refused uninstall and forced
  uninstall followed by successful explicit retry, and an uncertain installer
  result refusing subsequent effects until a separate simulated owner repair.
- Normal installed JSON receipts retained the removal handler after refusal.
  The uncertain upgrade retained the old receipt without replaying the old
  installer. These observations concern the JSON path, not legacy Ruby flights.
- From `docs/`, `bundle exec rake lint` and `bundle exec rake test` passed,
  including the Jekyll build and link checks. `./bin/brew style ./docs` and
  Vale 3.25.1's `vale docs/` also passed. Documentation dependencies used an
  isolated bundle with Homebrew's portable Ruby.
- `git apply --check --whitespace=error` and `git diff --check` passed.

The disposable prefix is a Tier 3 configuration. These are focused lifecycle
observations, not qualification of a vendor application or supported-prefix
installation. No performance claim is made.

-----

- [ ] Have you followed our [Contributing](https://github.com/Homebrew/brew/blob/HEAD/CONTRIBUTING.md) guidelines?
- [x] Have you checked for other open [Pull Requests](https://github.com/Homebrew/brew/pulls) for the same change?
- [x] Have you explained what your changes do? Performance claims (e.g. "this is faster") must include `brew benchmark` results.
- [x] Have you explained why you'd like these changes included, not just what they do?
- [ ] For bug fixes, have you given step-by-step `brew` commands to reproduce the bug?
- [x] Have you written new tests (excluding integration tests)? [Here's an example](https://github.com/Homebrew/brew/blob/HEAD/Library/Homebrew/test/PATH_spec.rb).
- [x] Have you successfully run `brew lgtm` (style, typechecking and tests) locally?

This is an opt-in feature proposal, not a claim that Homebrew's current default
behaviour is a bug. The bug-reproduction checkbox is left unchecked.

-----

- [ ] I did not use AI/LLM to create this PR, or I disclosed the tool/model below and reviewed its output; I did not attribute commits to AI and will answer maintainer questions and review comments myself without AI/LLM.

OpenAI Codex (GPT-6) helped refresh the patch, prepare this text and run the focused
checks. Human review and the submitter's commitment to answer maintainer questions
without AI assistance are required before submission.
