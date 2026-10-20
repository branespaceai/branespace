# Allow vendor uninstall scripts to opt out of upgrades

Could the cask DSL support skipping a vendor uninstall script during `brew upgrade`
and `brew reinstall`, while still running it during explicit removal?

Some vendor installers update a background application in place. They need the
old installation available to check the replacement, settle active work and
preserve service registrations. Their uninstaller intentionally retires those
registrations, so running it before the replacement installer loses that update
context.

With the following ordinary cask artifacts, Homebrew currently invokes the old
uninstaller before the new installer:

```ruby
installer script: { executable: "vendor.sh", args: ["install"] }
uninstall script: { executable: "vendor.sh", args: ["remove"], must_succeed: true }
```

I reproduced this on `Homebrew/brew` commit
`41f40decfa0789cff312806606757300bb8bd1c3`, using local zip archives and inert vendor
scripts in a disposable prefix. After installing version 1, changing the tap
recipe to version 2 and running `brew upgrade --cask`, the recorded sequence was:

```text
install 1 missing
remove 1 1
install 2 missing
```

One possible API is a boolean option on `script:` and `early_script:`:

```ruby
uninstall script: {
  executable:     "vendor.sh",
  args:           ["remove"],
  must_succeed:   true,
  run_on_upgrade: false,
}
```

The default would remain `true`. Setting it to `false` would skip only that script
during upgrade/reinstall, preserve explicit uninstall failure handling and remain
representable in installed JSON metadata. Other uninstall directives would keep
their existing behaviour. The existing `on_upgrade:` option concerns `signal:`
and does not provide this vendor-script choice.

A local prototype passes `brew lgtm`. Inert real-command checks cover successful
upgrade/reinstall, a busy installation refusing an upgrade before any file change,
refused uninstall followed by retry, and an uncertain vendor result refusing
subsequent changes. Current JSON receipts retain the old receipt without replaying
the old installer; the prototype does not add a rollback mechanism.

Is this a suitable supported extension, or is there an existing supported mechanism
for this lifecycle? I would prefer to avoid a deprecated Ruby flight or overriding
Homebrew's internal artifact methods.

AI assistance: OpenAI Codex helped prepare this proposal, the local prototype and
its disposable checks. No Branespace release qualification or performance claim
is implied. The prototype has not been published or adopted as a product dependency.
