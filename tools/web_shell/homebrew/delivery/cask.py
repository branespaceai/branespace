"""Render stock Homebrew declarative hooks from exact selected macOS inputs.

This creates a reviewable private cask, not a publication or release receipt.
Homebrew verifies its image download; the root bootstrap independently captures,
pins and authenticates the complete staged application before executing its helper.
"""

from __future__ import annotations

import json
from urllib.parse import urlsplit

from tools.web_shell.delivery.macos_installer import render_package_bootstrap
from tools.web_shell.delivery.macos_release import DeliveryError
from tools.web_shell.homebrew.delivery.production import require_production_inputs


def _ruby(value):
    return json.dumps(value, ensure_ascii=True).replace("#{", r"\#{")


def root_script(bootstrap: str, action: str) -> str:
    if action not in {"detach", "attach"}:
        raise DeliveryError("Unknown Homebrew lifecycle action.")
    start, end = "<<'BRANESPACE_PACKAGE_ROOT' || :\n", "\nBRANESPACE_PACKAGE_ROOT\n"
    if bootstrap.count(start) != 1 or bootstrap.count(end) != 1:
        raise DeliveryError("The privileged bootstrap boundary is ambiguous.")
    body = bootstrap.split(start, 1)[1].split(end, 1)[0]
    body = body.replace(
        'source_image=$1\nsource_app=$2\ncase "$source_image:$source_app" in /*:/*) ;; *) exit 75 ;; esac',
        'source_app=$1\ntemporary=$2\ncase "$source_app:$temporary" in /*:/*) ;; *) exit 75 ;; esac\n'
        "case \"$temporary\" in *'{{'*) printf "
        "'Update Homebrew to 7.0.10 or newer before changing Branespace.\\n' >&2; exit 75 ;; esac",
    )
    body = body.replace(
        '/usr/bin/ditto "$source_app" "$captured_app"',
        '/usr/bin/ditto "$source_app" "$captured_app"\n/usr/sbin/chown -RhP 0:0 "$captured_app"',
    )
    begin = body.index('capture_result=$("$helper" --branespace-macos-package-image ')
    finish = body.index('[[ "$candidate_digest" =~', begin)
    body = (
        body[:begin]
        + (
            'candidate_digest=$("$helper" --branespace-macos-package-stage "$captured_app" '
            '"$coordinate/application" "$TEAM_ID" "$RELEASE_VERSION" "$BUNDLE_BUILD" "$ARCHITECTURE" '
            '"$OS_VERSION" "$OS_MAXIMUM_EXCLUSIVE" "$COMPATIBILITY_SHA256")\n'
        )
        + body[finish:]
    )
    body = body.replace(
        "--branespace-macos-package-apply '/Applications/Branespace.app' "
        '"$coordinate/application" "$candidate_digest"',
        f"--branespace-homebrew-{action} '/Applications/Branespace.app' \"$coordinate/application\" "
        '"$candidate_digest" "$temporary"',
    ).replace(
        'case "$result" in installed|updated)', 'case "$result" in installed|updated|detached)'
    )
    return body + "\n"


def render_cask(
    *, release, image, image_url, team_id, helper, package=None, notary=None, distribution=None
):
    bootstrap = render_package_bootstrap(
        release=release, image=image, image_url=image_url, team_id=team_id, helper=helper
    )
    if urlsplit(image_url).hostname == "branespace.ai" or any((package, notary, distribution)):
        require_production_inputs(
            release,
            image_url,
            team_id,
            bootstrap,
            package=package,
            notary=notary,
            distribution=distribution,
        )
    # The installer renderer already captures and checks immutable input bytes.
    digest_line = next(line for line in bootstrap.splitlines() if "readonly IMAGE_SHA256=" in line)
    image_digest = digest_line.split("=", 1)[1].strip()
    architecture = {"arm64": "arm64", "x86_64": "x86_64"}[release.architecture]
    output = [
        'cask "branespace" do',
        f"  version {_ruby(f'{release.version},{release.bundle_build}')}",
        f"  sha256 {_ruby(image_digest)}",
        f"  url {_ruby(image_url)}",
        '  name "Branespace"',
        '  desc "Local-first workspace with explicit plugin capabilities"',
        '  homepage "https://branespace.ai/"',
        f"  depends_on arch: :{architecture}",
        # Branespace owns the app transaction. An app/pkg artifact would let
        # Brew delete or overwrite it outside the settled native file guard.
        "  stage_only true",
    ]
    for stanza, action, source in (
        ("postflight_steps", "attach", "{{staged_path}}/Branespace.app"),
        ("uninstall_preflight_steps", "detach", "/Applications/Branespace.app"),
    ):
        output += [
            f"  {stanza} do",
            '    run "/bin/bash",',
            f'        args: ["-c", {_ruby(root_script(bootstrap, action))}, '
            f'"branespace-homebrew", {_ruby(source)}, "{{{{temp}}}}"],',
            "        sudo: true, print_stdout: true",
            "  end",
        ]
    output += [
        "  caveats <<~EOS",
        "    This cask requires Homebrew 7.0.10 or newer. Run brew update first.",
        "    Branespace settles work before updates and preserves your local data.",
        "    If an update is interrupted, use the retained Finish update.command",
        "    reported by the installer. Restarting the computer does not clear an",
        "    unfinished database update. Separate uninstall/install commands do not",
        "    automatically re-enable previous background services.",
        "  EOS",
        "end",
        "",
    ]
    return "\n".join(output)
