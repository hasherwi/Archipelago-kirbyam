"""Trusted-main publisher policy. Never import or execute tagged project code."""
import importlib
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Any, Mapping

metadata = importlib.import_module("kirbyam_release_metadata")


def authorize(context: Mapping[str, str], approved_source: bool) -> None:
    if context.get("GITHUB_REPOSITORY") != "hasherwi/Archipelago-kirbyam":
        raise ValueError("wrong repository")
    if context.get("GITHUB_EVENT_NAME") != "push":
        raise ValueError("staging requires a release tag push")
    ref = context.get("GITHUB_REF", "")
    if not ref.startswith("refs/tags/kirbyam-v") or not metadata.build_release_metadata(ref).release_enabled:
        raise ValueError("invalid release ref")
    if not re.fullmatch(r"[0-9a-f]{40}", context.get("GITHUB_SHA", "")) or not approved_source:
        raise ValueError("release source is not approved main history")


def verify_approved_source(
    release: Any,
    sha: str,
    main_ref: str = "HEAD",
    *,
    run: Any = None,
) -> None:
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("release source is not approved main history")
    run_fn = subprocess.run if run is None else run
    try:
        run_fn(["git", "merge-base", "--is-ancestor", sha, main_ref], check=True)
        return
    except subprocess.CalledProcessError as exc:
        main_error = exc

    parts = release.manifest_version.split(".")
    if len(parts) != 3:
        raise ValueError(f"release source {sha} is not approved {main_ref} history") from main_error
    major, minor, patch = (int(part) for part in parts)
    if patch <= 0:
        raise ValueError(f"release source {sha} is not approved {main_ref} history") from main_error

    for prev_patch in range(patch - 1, -1, -1):
        rev = run_fn(
            ["git", "rev-parse", "--verify", "--quiet", f"refs/tags/kirbyam-v{major}.{minor}.{prev_patch}^{{commit}}"],
            check=False,
            capture_output=True,
            text=True,
        )
        if rev.returncode != 0:
            continue
        base_sha = rev.stdout.strip()
        if not re.fullmatch(r"[0-9a-f]{40}", base_sha):
            continue
        in_main = run_fn(["git", "merge-base", "--is-ancestor", base_sha, main_ref], check=False)
        if in_main.returncode != 0:
            continue
        descends = run_fn(["git", "merge-base", "--is-ancestor", base_sha, sha], check=False)
        if descends.returncode == 0:
            return

    raise ValueError(
        f"release source {sha} is not in {main_ref} history or a patch hotfix descending from a "
        f"prior kirbyam-v{major}.{minor}.* release tag on {main_ref}"
    ) from main_error


def main() -> None:
    sha = os.environ.get("GITHUB_SHA", "")
    # Validate untrusted context before passing the SHA as a git argument.
    authorize(os.environ, approved_source=True)
    release = metadata.build_release_metadata(os.environ["GITHUB_REF"])
    verify_approved_source(release, sha, "HEAD")
    manifest = json.loads(subprocess.check_output(
        ["git", "show", f"{sha}:worlds/kirbyam/archipelago.json"], text=True))
    if manifest.get("world_version") != release.manifest_version:
        raise ValueError("tagged manifest version must already match release")
    changelog = subprocess.check_output(["git", "show", f"{sha}:worlds/kirbyam/CHANGELOG.md"], text=True)
    notes = Path("release-source-changelog.md")
    notes.write_text(changelog, encoding="utf-8")
    metadata.check_changelog_has_version(notes, release.version)
    Path("release_notes.md").write_text(metadata.extract_changelog_section(notes, release.version), encoding="utf-8")
    metadata.write_github_output(release, Path(os.environ["GITHUB_OUTPUT"]))


if __name__ == "__main__":
    main()
