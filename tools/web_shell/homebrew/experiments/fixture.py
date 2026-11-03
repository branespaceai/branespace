"""Inert cask fixtures; these are experiments, not a Branespace installer."""

import hashlib
import shlex
import zipfile
from pathlib import Path


def ruby_string(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def publish(root: Path, case: str, generation: int, *, profile: str) -> str:
    """Write one local tap recipe and a synthetic, non-executable app payload."""
    if case not in {
        "plain",
        "custom",
        "bridge",
        "trusted",
        "uncertain",
        "proposal",
        "proposal-uncertain",
    } or generation not in {
        1,
        2,
    }:
        raise ValueError("Unsupported inert fixture")
    if profile not in {"plain", "custom", "bridge", "proposal"}:
        raise ValueError("Unsupported fixture profile")
    token = "branespace-lifecycle-rnd-" + case
    control = root / "control" / case
    control.mkdir(mode=0o700, exist_ok=True)
    script = f"""#!/bin/sh
set -eu
test "$#" = 1
control={shlex.quote(str(control))}
generation={generation}
state=missing
if test -f "$control/application"; then state="$(cat "$control/application")"; fi
printf '%s %s %s\\n' "$1" "$generation" "$state" >> "$control/trace"
if test -f "$control/pending"; then
  echo 'fixture retains uncertain application outcome; explicit repair needed' >&2
  exit 77
fi
mode=normal
if test -f "$control/mode"; then mode="$(cat "$control/mode")"; fi
case "$1" in
  install)
    if test "$state" = "$generation"; then exit 0; fi
    if test "$state" != missing && test "$mode" = busy; then
      echo 'fixture active work postpones replacement' >&2
      exit 75
    fi
    printf '%s\\n' "$generation" > "$control/application"
    printf 'installed %s\\n' "$generation" >> "$control/effects"
    if test "$mode" = uncertain; then
      printf '%s\\n' "$generation" > "$control/pending"
      exit 76
    fi
    ;;
  remove)
    if test "$mode" = busy; then
      echo 'fixture active work postpones removal' >&2
      exit 75
    fi
    rm "$control/application"
    printf 'removed %s\\n' "$generation" >> "$control/effects"
    ;;
  *) exit 64 ;;
esac
"""
    archive = root / "inputs" / f"{case}-{generation}.zip"
    with zipfile.ZipFile(archive, "x") as output:
        info = zipfile.ZipInfo("vendor.sh")
        info.external_attr = 0o100755 << 16
        output.writestr(info, script)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if profile == "custom":
        artifacts = """
  adapter = Class.new(::Cask::Artifact::Installer) do
    def self.dsl_key = :installer
    def uninstall_phase(command:, successor: nil, upgrade: false, reinstall: false, **options)
      return if successor || upgrade || reinstall
      command.run!(cask.staged_path/"vendor.sh", args: ["remove"], must_succeed: true)
    end
  end
  artifacts.add(adapter.new(@cask, script: {executable: "vendor.sh", args: ["install"]}))
"""
    elif profile == "proposal":
        artifacts = """
  installer script: {executable: "vendor.sh", args: ["install"]}
  uninstall script: {executable: "vendor.sh", args: ["remove"], must_succeed: true, run_on_upgrade: false}
"""
    else:
        artifacts = """
  installer script: {executable: "vendor.sh", args: ["install"]}
  uninstall script: {executable: "vendor.sh", args: ["remove"], must_succeed: true}
"""
    if profile == "bridge":
        artifacts += """
  # R&D only. This legacy flight keeps the installed Ruby source and checks
  # that its vendor input exists. Homebrew deprecates this third-party feature.
  uninstall_preflight do
    raise "Removal input missing" unless (staged_path/"vendor.sh").file?
  end
  # Adapt only this cask's artifact. Do not patch Homebrew classes or globals.
  removal = artifacts.find { |item| item.is_a?(::Cask::Artifact::Uninstall) }
  raise "Removal hook missing" unless removal
  removal.define_singleton_method(:uninstall_phase) do |successor:, upgrade:, reinstall:, **options|
    unless [true, false].include?(upgrade) && [true, false].include?(reinstall)
      raise "Unsupported lifecycle flags"
    end
    if successor
      raise "Unsupported cask transition" unless successor.token == cask.token
      return
    end
    raise "Missing successor cask" if upgrade || reinstall
    super(successor: successor, upgrade: upgrade, reinstall: reinstall, **options)
  end
"""
    source = f"""cask {ruby_string(token)} do
  version "{generation}.0"
  sha256 "{digest}"
  url {ruby_string(archive.as_uri())}
  name "Branespace inert lifecycle experiment"
  desc "Disposable package-manager observation, not an application release"
  homepage "https://branespace.ai/"
{artifacts}end
"""
    (root / "inputs" / f"{case}-{generation}.rb").write_text(source)
    tap = root / "prefix/Library/Taps/branespace-rnd/homebrew-fixtures/Casks"
    (tap / f"{token}.rb").write_text(source)
    return token
