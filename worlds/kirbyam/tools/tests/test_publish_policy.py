"""Read-only authorization fixtures; no API calls, credentials or release writes."""
import importlib
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / ".github/scripts"))
policy = importlib.import_module("kirbyam_publish_policy")
metadata = importlib.import_module("kirbyam_release_metadata")
authorize = policy.authorize


def _git_sim(base_tag: str, base_sha: str, target_sha: str, *, base_in_main: bool, target_in_main: bool, descends: bool):
    def fake_run(cmd, check=False, capture_output=False, text=False):
        if cmd[:3] == ["git", "merge-base", "--is-ancestor"]:
            anc, head = cmd[3], cmd[4]
            ok = False
            if anc == target_sha and head == "HEAD":
                ok = target_in_main
            elif anc == base_sha and head == "HEAD":
                ok = base_in_main
            elif anc == base_sha and head == target_sha:
                ok = descends
            if not ok and check:
                raise subprocess.CalledProcessError(1, cmd)
            return SimpleNamespace(returncode=0 if ok else 1, stdout="", stderr="")
        if cmd[:3] == ["git", "rev-parse", "--verify"]:
            ok = cmd[4] == f"refs/tags/{base_tag}^{{commit}}"
            return SimpleNamespace(returncode=0 if ok else 1, stdout=(base_sha + "\n") if ok else "", stderr="")
        raise AssertionError(f"Unexpected git command: {cmd}")
    return fake_run


class PublishPolicyTests(unittest.TestCase):
    def test_event_ref_and_approved_history(self) -> None:
        context = {"GITHUB_REPOSITORY": "hasherwi/Archipelago-kirbyam", "GITHUB_EVENT_NAME": "push",
                   "GITHUB_REF_PROTECTED": "true", "GITHUB_REF": "refs/tags/kirbyam-v0.5.0",
                   "GITHUB_SHA": "a" * 40, "release_enabled": "true"}
        authorize(context, True)
        for key, value in (("GITHUB_EVENT_NAME", "pull_request"), ("GITHUB_EVENT_NAME", "workflow_dispatch"),
                           ("GITHUB_REF", "refs/heads/main"), ("GITHUB_REF", "refs/heads/arbitrary"),
                           ("GITHUB_REF", "refs/tags/kirbyam-vbad"),
                           ("GITHUB_REPOSITORY", "attacker/fork"), ("GITHUB_SHA", "--help")):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                authorize({**context, key: value}, True)
        with self.assertRaisesRegex(ValueError, "approved main"):
            authorize(context, False)
        # A build flag cannot grant or revoke authority; approved platform context does.
        authorize({**context, "release_enabled": "false"}, True)
        # Optional tag protection does not require a second maintainer or a settings change.
        for protected in ("true", "false", ""):
            authorize({**context, "GITHUB_REF_PROTECTED": protected}, True)

    def test_verify_approved_source_allows_only_valid_patch_hotfixes(self) -> None:
        base_sha = "1" * 40
        target_sha = "2" * 40
        for tag in ("kirbyam-v1.0.1", "kirbyam-v1.0.1-rc1", "kirbyam-v1.0.2"):
            release = metadata.build_release_metadata(f"refs/tags/{tag}")
            policy.verify_approved_source(
                release, target_sha, "HEAD",
                run=_git_sim("kirbyam-v1.0.0", base_sha, target_sha, base_in_main=True, target_in_main=False, descends=True),
            )
        # Non-patch releases (X.Y.0 / X.Y.0-rcN) must remain direct ancestors of main.
        for tag in ("kirbyam-v1.1.0", "kirbyam-v1.1.0-rc1"):
            release = metadata.build_release_metadata(f"refs/tags/{tag}")
            with self.assertRaisesRegex(ValueError, "not approved"):
                policy.verify_approved_source(
                    release, target_sha, "HEAD",
                    run=_git_sim("kirbyam-v1.0.0", base_sha, target_sha, base_in_main=True, target_in_main=False, descends=True),
                )
        # Prior tag must itself be in main, target must descend from it, and a matching prior tag must exist.
        hotfix = metadata.build_release_metadata("refs/tags/kirbyam-v1.0.1")
        for kwargs in (
            dict(base_in_main=False, target_in_main=False, descends=True),
            dict(base_in_main=True, target_in_main=False, descends=False),
        ):
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(ValueError, "patch hotfix"):
                policy.verify_approved_source(
                    hotfix, target_sha, "HEAD",
                    run=_git_sim("kirbyam-v1.0.0", base_sha, target_sha, **kwargs),
                )
        with self.assertRaisesRegex(ValueError, "patch hotfix"):
            policy.verify_approved_source(
                hotfix, target_sha, "HEAD",
                run=_git_sim("kirbyam-v0.9.0", base_sha, target_sha, base_in_main=True, target_in_main=False, descends=True),
            )

    def test_main_authorizes_hotfix_via_prior_main_tag(self) -> None:
        base_sha = "1" * 40
        target_sha = "2" * 40
        with patch.dict(
            "os.environ",
            {
                "GITHUB_REPOSITORY": "hasherwi/Archipelago-kirbyam",
                "GITHUB_EVENT_NAME": "push",
                "GITHUB_REF": "refs/tags/kirbyam-v1.0.1",
                "GITHUB_SHA": target_sha,
                "GITHUB_OUTPUT": str(ROOT / "nonexistent-ignored"),
            },
        ):
            import tempfile
            with tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "out"
                out.write_text("", encoding="utf-8")
                with patch.dict("os.environ", {"GITHUB_OUTPUT": str(out)}), \
                     patch.object(policy.subprocess, "run", side_effect=_git_sim(
                         "kirbyam-v1.0.0", base_sha, target_sha, base_in_main=True, target_in_main=False, descends=True
                     )), \
                     patch.object(policy.subprocess, "check_output", side_effect=[
                         '{"world_version": "1.0.1"}',
                         "## v1.0.1\n\n### Bug Fixes\n- Fixed.\n",
                     ]):
                    old = Path.cwd()
                    try:
                        import os
                        os.chdir(tmp)
                        policy.main()
                    finally:
                        os.chdir(old)
                    self.assertIn("release_tag=kirbyam-v1.0.1\n", out.read_text(encoding="utf-8"))

    def test_workflow_boundary_is_wired(self) -> None:
        root = Path(__file__).resolve().parents[4]
        text = (root / ".github/workflows/kirbyam-apworld.yml").read_text()
        publisher = text.split("  release-apworld:", 1)[1]
        self.assertIn("github.event_name == 'push'", publisher)
        self.assertNotIn("github.ref_protected", publisher)
        # Existing environment restrictions must still be honored, not bypassed.
        self.assertIn("environment: kirbyam-release", publisher)
        self.assertIn("group: kirbyam-release-${{ github.ref }}", publisher)
        self.assertIn("cancel-in-progress: false", publisher)
        self.assertNotIn("needs.build-apworld.outputs", publisher)
        self.assertNotIn("pull-requests: write", publisher)
        self.assertIn("ref: main", publisher)
        self.assertIn("persist-credentials: false", publisher)
        self.assertIn("python .github/scripts/kirbyam_publish_policy.py", publisher)


if __name__ == "__main__":
    unittest.main()
