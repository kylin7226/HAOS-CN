import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from test_rock5b import ROOT, run, workflow_script


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / ".github/scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


resolver = load_script("resolve-rock5b-release")
synchronizer = load_script("sync-rock5b-upstream")
SHA = "a" * 40


class ReleaseDetectionTests(unittest.TestCase):
    def setUp(self):
        self.upstream = {"tag_name": "18.5", "prerelease": False, "draft": False}
        self.complete = dict(self.upstream, tag_name="rock5b-18.5-r1", assets=[
            {"name": name, "state": "uploaded", "size": 100}
            for name in ("haos_rock5b-18.5.0.1.img.xz", "haos_rock5b-18.5.0.1.raucb",
                         "SHA256SUMS.rock5b", "build-info.txt", "rock5b-ota.json")])

    def resolve(self, releases=(), requested="", revision=1):
        with patch.object(resolver, "api", side_effect=[
                json.dumps(self.upstream), json.dumps({"sha": SHA}),
                "\n".join(json.dumps(release) for release in releases)]) as api:
            result = resolver.resolve("owner/repo", requested, revision)
        return result, api

    def test_latest_stable_builds_even_when_dev_and_history_exist(self):
        releases = [dict(self.complete, tag_name="rock5b-dev"),
                    dict(self.complete, tag_name="v2026.11.20-rock5b.1.1")]
        result, api = self.resolve(releases)
        self.assertEqual(result, {"upstream_ref": "18.5", "upstream_sha": SHA,
                                  "release_tag": "rock5b-18.5-r1", "distribution_version": "18.5.0.1",
                                  "revision": "1", "build": "true"})
        self.assertEqual(api.call_args_list[0].args[0],
                         "repos/home-assistant/operating-system/releases/latest")
        self.assertIn("--paginate", api.call_args_list[-1].args)

    def test_complete_release_skips_but_new_version_builds(self):
        self.assertEqual(self.resolve([self.complete])[0]["build"], "false")
        result, _ = self.resolve([self.complete], revision=2)
        self.assertEqual(result["build"], "true")
        self.assertEqual(result["release_tag"], "rock5b-18.5-r2")
        self.assertEqual(result["distribution_version"], "18.5.0.2")
        self.upstream["tag_name"] = "18.6"
        result, _ = self.resolve([self.complete])
        self.assertEqual(result["build"], "true")
        self.assertEqual(result["release_tag"], "rock5b-18.6-r1")
        self.assertEqual(result["distribution_version"], "18.6.0.1")

    def test_partial_draft_prerelease_or_empty_upload_refuses_overwrite(self):
        cases = [dict(self.complete, assets=self.complete["assets"][:-1]),
                 dict(self.complete, draft=True), dict(self.complete, prerelease=True)]
        for key, value in (("size", 0), ("state", "starter"),
                           ("name", "haos_rock5b-18.5.dev123.raucb")):
            invalid = copy.deepcopy(self.complete)
            invalid["assets"][1][key] = value
            cases.append(invalid)
        for release in cases:
            with self.subTest(release=release):
                with self.assertRaisesRegex(ValueError, "refusing to overwrite"):
                    self.resolve([release])
        self.assertEqual(self.resolve([dict(self.complete, assets=[])])[0]["build"], "true")

    def test_legacy_tag_is_ignored_but_old_asset_names_on_new_tag_are_refused(self):
        legacy = copy.deepcopy(self.complete)
        legacy["tag_name"] = "rock5b-18.5"
        legacy["assets"] = [dict(asset, name=asset["name"].replace("18.5.0.1", "18.5"))
                            for asset in legacy["assets"][:-1]]
        self.assertEqual(self.resolve([legacy])[0]["build"], "true")
        legacy["tag_name"] = "rock5b-18.5-r1"
        with self.assertRaisesRegex(ValueError, "refusing to overwrite"):
            self.resolve([legacy])

    def test_explicit_official_release_and_patch_version(self):
        for version in ("18.5", "18.5.1"):
            self.upstream["tag_name"] = version
            result, api = self.resolve(requested=version)
            self.assertEqual(result["upstream_ref"], version)
            self.assertEqual(result["distribution_version"], "18.5.0.1" if version == "18.5" else "18.5.1.1")
            self.assertEqual(result["release_tag"], f"rock5b-{version}-r1")
            self.assertTrue(api.call_args_list[0].args[0].endswith(f"releases/tags/{version}"))

    def test_revision_and_version_component_boundaries(self):
        for revision in (0, -1, 65536, True, None, 1.0, "01", "1\npublish=true", "1;exit 0"):
            with self.subTest(revision=revision), patch.object(resolver, "api") as api:
                with self.assertRaises(ValueError):
                    resolver.resolve("owner/repo", "18.5", revision)
                api.assert_not_called()
        self.upstream["tag_name"] = "65535.65535.65535"
        result, _ = self.resolve(revision="65535")
        self.assertEqual(result["distribution_version"], "65535.65535.65535.65535")
        for ref in ("65536.5", "18.65536", "18.5.65536", "18.5.0.1", "018.5", "18.05", "18.5.01"):
            with self.subTest(ref=ref), patch.object(resolver, "api") as api:
                with self.assertRaises(ValueError):
                    resolver.resolve("owner/repo", ref, 1)
                api.assert_not_called()

    def test_branches_betas_drafts_and_unexpected_tags_are_rejected(self):
        for ref in ("main", "dev", "18.6.rc1", "18.5\nbuild=true", "18.5;exit 0", "--help"):
            with self.subTest(ref=ref), patch.object(resolver, "api") as api:
                with self.assertRaises(ValueError):
                    resolver.resolve("owner/repo", ref, 1)
                api.assert_not_called()
        for change in ({"draft": True}, {"prerelease": True}, {"tag_name": "18.6.rc1"},
                       {"tag_name": "18.6"}):
            with self.subTest(change=change):
                self.upstream = dict(tag_name="18.5", draft=False, prerelease=False)
                self.upstream.update(change)
                with self.assertRaises(ValueError):
                    self.resolve(requested="18.5")

    def test_upstream_major_must_match_board_branch_target(self):
        self.upstream["tag_name"] = "19.0"
        with patch.object(resolver, "api", side_effect=[json.dumps(self.upstream),
                                                       json.dumps({"sha": SHA}), ""]):
            result = resolver.resolve("owner/repo", "19.0", 1, 19)
        self.assertEqual(result["release_tag"], "rock5b-19.0-r1")
        self.assertEqual(result["distribution_version"], "19.0.0.1")
        for version in ("18.5", "20.0"):
            self.upstream["tag_name"] = version
            with self.subTest(version=version), patch.object(
                    resolver, "api", side_effect=[json.dumps(self.upstream)]) as api:
                with self.assertRaisesRegex(ValueError, "target major 19"):
                    resolver.resolve("owner/repo", version, 1, 19)
                api.assert_called_once()
        with patch.object(resolver, "api") as api:
            for invalid in (0, 65536, True, "019", 19.0):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    resolver.resolve("owner/repo", "19.0", 1, invalid)
            api.assert_not_called()

    def test_api_errors_are_not_treated_as_missing_releases(self):
        for status in (403, 404, 429, 500):
            result = subprocess.CompletedProcess([], 1, stdout="", stderr=f"HTTP {status}")
            with self.subTest(status=status), patch.object(resolver.subprocess, "run", return_value=result):
                with self.assertRaisesRegex(RuntimeError, str(status)):
                    resolver.resolve("owner/repo", "", 1)
        with patch.object(resolver, "api", side_effect=[json.dumps(self.upstream),
                                                       json.dumps({"sha": "bad-sha"})]):
            with self.assertRaises(ValueError):
                resolver.resolve("owner/repo", "", 1)
        with patch.object(resolver, "api", side_effect=[json.dumps(self.upstream),
                                                       json.dumps({"sha": SHA}), RuntimeError("HTTP 403")]):
            with self.assertRaisesRegex(RuntimeError, "403"):
                resolver.resolve("owner/repo", "", 1)

    def test_publication_preserves_complete_releases_and_refuses_partial_assets(self):
        for releases, allowed in (([], True), ([dict(self.complete, assets=[])], True),
                                  ([self.complete], False)):
            with self.subTest(allowed=allowed), patch.object(resolver, "api", return_value=
                    "\n".join(json.dumps(release) for release in releases)) as api:
                self.assertEqual(resolver.publication_allowed("owner/repo", "18.5", 1), allowed)
                api.assert_called_once_with("repos/owner/repo/releases", "--paginate", "--jq", ".[] | @json")
        for change in ({"assets": self.complete["assets"][:-1]}, {"draft": True}, {"prerelease": True}):
            with self.subTest(change=change), patch.object(resolver, "api", return_value=
                    json.dumps(dict(self.complete, **change))):
                with self.assertRaisesRegex(ValueError, "refusing to overwrite"):
                    resolver.publication_allowed("owner/repo", "18.5", 1)
        with patch.object(resolver, "api", side_effect=RuntimeError("HTTP 403")):
            with self.assertRaisesRegex(RuntimeError, "HTTP 403"):
                resolver.publication_allowed("owner/repo", "18.5", 1)
        with patch.object(resolver, "api") as api:
            with self.assertRaises(ValueError):
                resolver.publication_allowed("owner/repo", "18.5\npublish=true", 1)
            api.assert_not_called()

    def test_publication_check_outputs_and_errors_are_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "output"
            env = {"GITHUB_REPOSITORY": "owner/repo", "UPSTREAM_REF": "18.5", "ROCK5B_REVISION": "2",
                   "GITHUB_OUTPUT": str(output)}
            with patch.dict(os.environ, env), patch.object(resolver.sys, "argv", ["resolver", "--publish-check"]):
                for allowed in (True, False):
                    output.write_text("")
                    with patch.object(resolver, "publication_allowed", return_value=allowed) as guard:
                        resolver.main()
                    guard.assert_called_once_with("owner/repo", "18.5", "2")
                    self.assertEqual(output.read_text(), f"publish={str(allowed).lower()}\n")
                output.write_text("")
                with patch.object(resolver, "publication_allowed", side_effect=RuntimeError("HTTP 403")):
                    with self.assertRaises(RuntimeError):
                        resolver.main()
                self.assertEqual(output.read_text(), "")

    def test_malformed_release_and_asset_metadata_fail_closed(self):
        malformed = ["not-json", "null", "[]", "{}",
                     json.dumps(dict(self.complete, assets=None)),
                     json.dumps(dict(self.complete, draft="false")),
                     "\n".join([json.dumps(self.complete)] * 2)]
        for asset in (None, {}, {"name": "x", "state": "uploaded", "size": True},
                      {"name": "x", "state": "uploaded", "size": -1}):
            malformed.append(json.dumps(dict(self.complete, assets=[asset])))
        for response in malformed:
            with self.subTest(response=response), patch.object(resolver, "api", return_value=response):
                with self.assertRaises(ValueError):
                    resolver.publication_allowed("owner/repo", "18.5", 1)
        for upstream in (None, [], {}, dict(self.upstream, draft="false"),
                         dict(self.upstream, tag_name="18.65536")):
            with self.subTest(upstream=upstream), patch.object(resolver, "api", return_value=json.dumps(upstream)):
                with self.assertRaises((ValueError, KeyError)):
                    resolver.resolve("owner/repo", "", 1)

    def test_board_revision_is_literal_required_and_never_executed(self):
        with tempfile.TemporaryDirectory() as tmp:
            meta = Path(tmp) / "meta"
            marker = Path(tmp) / "must-not-exist"
            for literal in ("1", '"1"', "'65535'"):
                meta.write_text(f"# board metadata\nBOARD_NAME=\"Radxa Rock 5B\"\nROCK5B_REVISION={literal}\n")
                self.assertEqual(resolver.read_revision(meta), 65535 if "65535" in literal else 1)
            for text in ("BOARD_ID=rock5b\n", "ROCK5B_REVISION=0\n", "ROCK5B_REVISION=65536\n",
                         "ROCK5B_REVISION=1\nROCK5B_REVISION=2\n", "ROCK5B_REVISION=\"1\n",
                         f'ROCK5B_REVISION="$(touch {marker})"\n',
                         f"ROCK5B_REVISION=1;touch {marker}\n", "source /untrusted/meta\n"):
                meta.write_text(text)
                with self.subTest(text=text), self.assertRaises((ValueError, KeyError)):
                    resolver.read_revision(meta)
                self.assertFalse(marker.exists())
            output = Path(tmp) / "output"
            output.write_text("")
            env = dict(PATH="/usr/bin:/bin", GITHUB_REPOSITORY="owner/repo", GITHUB_OUTPUT=str(output))
            result = run("python3", str(ROOT / ".github/scripts/resolve-rock5b-release.py"),
                         "--board-meta", str(meta), env=env)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(output.read_text(), "")
            result = run("python3", str(ROOT / ".github/scripts/resolve-rock5b-release.py"),
                         "--publish-check", env=env)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(output.read_text(), "")

    def test_board_upstream_major_is_literal_validated(self):
        with tempfile.TemporaryDirectory() as tmp:
            meta = Path(tmp) / "meta"
            for literal, expected in (("19", 19), ('"20"', 20)):
                meta.write_text(f"ROCK5B_UPSTREAM_MAJOR={literal}\n")
                self.assertEqual(resolver.read_upstream_major(meta), expected)
            for text in ("BOARD_ID=rock5b\n", "ROCK5B_UPSTREAM_MAJOR=0\n",
                         "ROCK5B_UPSTREAM_MAJOR=65536\n", "ROCK5B_UPSTREAM_MAJOR=019\n",
                         "ROCK5B_UPSTREAM_MAJOR=19;touch x\n",
                         "ROCK5B_UPSTREAM_MAJOR=19\nROCK5B_UPSTREAM_MAJOR=20\n"):
                meta.write_text(text)
                with self.subTest(text=text), self.assertRaises((ValueError, KeyError)):
                    resolver.read_upstream_major(meta)

    def test_repository_board_meta_targets_haos_19(self):
        self.assertEqual(resolver.read_revision(resolver.BOARD_META), 1)
        self.assertEqual(resolver.read_upstream_major(resolver.BOARD_META), 19)

    def test_main_outputs_and_failure_do_not_mark_a_build_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "output"
            summary = Path(tmp) / "summary"
            env = {"GITHUB_REPOSITORY": "owner/repo", "GITHUB_OUTPUT": str(output),
                   "GITHUB_STEP_SUMMARY": str(summary), "UPSTREAM_REF": ""}
            meta = Path(tmp) / "meta"
            meta.write_text('BOARD_ID=rock5b\nROCK5B_REVISION="2" # literal\nROCK5B_UPSTREAM_MAJOR="18"\n')
            result = {"upstream_ref": "18.5", "upstream_sha": SHA,
                      "release_tag": "rock5b-18.5-r2", "distribution_version": "18.5.0.2",
                      "revision": "2", "build": "true"}
            argv = ["resolver", "--board-meta", str(meta)]
            with patch.dict(os.environ, env), patch.object(resolver.sys, "argv", argv), \
                    patch.object(resolver, "resolve", return_value=result) as resolve:
                resolver.main()
            resolve.assert_called_once_with("owner/repo", "", 2, 18)
            self.assertEqual(dict(line.split("=", 1) for line in output.read_text().splitlines()), result)
            self.assertIn("18.5", summary.read_text())
            output.write_text("")
            with patch.dict(os.environ, env), patch.object(resolver.sys, "argv", argv), \
                    patch.object(resolver, "resolve", side_effect=RuntimeError("API")):
                with self.assertRaises(RuntimeError):
                    resolver.main()
            self.assertEqual(output.read_text(), "")


class StableBuildTests(unittest.TestCase):
    def test_channel_selection_forces_full_and_preserves_dev_defaults(self):
        script = workflow_script("rock5b-image-build.yml", "Select build channel")
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "output"
            env = dict(os.environ, GITHUB_OUTPUT=str(output), INPUT_CHANNEL="stable",
                       INPUT_STAGE="config", UPSTREAM_REF="", EVENT_NAME="workflow_call",
                       HEAD_MESSAGE="", COMMITS="null")
            result = run("bash", "-c", script, env=env, cwd=ROOT)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("stage=full\n", output.read_text())
            self.assertNotIn("build=true", output.read_text())
            self.assertIn("overlay_sha=", output.read_text())
            output.write_text("")
            env["INPUT_CHANNEL"] = "dev"
            result = run("bash", "-c", script, env=env, cwd=ROOT)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("upstream_ref=19.0\n", output.read_text())
            self.assertIn("build=true\n", output.read_text())
            for channel, stage, ref in (("invalid", "full", "18.5"), ("dev", "invalid", "18.5"),
                                         ("dev", "full", "18.5\nchannel=stable")):
                env.update(INPUT_CHANNEL=channel, INPUT_STAGE=stage, UPSTREAM_REF=ref)
                self.assertNotEqual(run("bash", "-c", script, env=env, cwd=ROOT).returncode, 0)

    def test_push_markers_are_read_from_every_commit_of_the_push(self):
        script = workflow_script("rock5b-image-build.yml", "Select build channel")
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "output"
            for messages, channel, stage in (
                    (["fix [stage:full]", "docs"], "dev", "full"),
                    (["[stage:kernel]", "[stage:fullish]", "[stage:packages]"], "dev", "kernel"),
                    (["a", "b"], "dev", "config"),
                    (["[release:stable]", "unrelated head"], "stable", "full"),
                    (["[RELEASE:STABLE]", "unrelated head"], "stable", "full"),
                    (["[release:stableish]", "docs"], "dev", "config"),
                    (["it's \"q\" $(id) [release:stable]"], "stable", "full")):
                with self.subTest(messages=messages):
                    output.write_text("")
                    env = dict(os.environ, GITHUB_OUTPUT=str(output), INPUT_CHANNEL="",
                               INPUT_STAGE="", UPSTREAM_REF="", EVENT_NAME="push",
                               HEAD_MESSAGE=messages[-1],
                               COMMITS=json.dumps([{"message": m} for m in messages]))
                    result = run("bash", "-c", script, env=env, cwd=ROOT)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn(f"channel={channel}\nstage={stage}\n", output.read_text())

    def test_concurrency_uses_the_same_all_commit_stable_predicate(self):
        workflow = (ROOT / ".github/workflows/rock5b-image-build.yml").read_text()
        group = next(line for line in workflow.splitlines() if line.startswith("  group: "))
        cancel = next(line for line in workflow.splitlines() if line.startswith("  cancel-in-progress: "))
        predicate = group.split("${{ ", 1)[1].removesuffix(" && 'stable' || github.ref }}")
        self.assertEqual(cancel.split("${{ !", 1)[1].removesuffix(" }}"), predicate)
        for source in ("inputs.channel == 'stable'", "github.event_name == 'push'",
                       "join(github.event.commits.*.message", "github.event.head_commit.message"):
            self.assertIn(source, predicate)
        self.assertEqual(predicate.count("'[release:stable]'"), 2)
        selection = workflow_script("rock5b-image-build.yml", "Select build channel")
        self.assertIn("grep -qiF '[release:stable]'", selection)

    def test_push_can_pin_one_official_version_without_pinning_the_schedule(self):
        script = workflow_script("rock5b-image-build.yml", "Select build channel")
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "output"
            for message, requested, expected in (
                    ("build [release:stable] [upstream:18.5]", "", "18.5"),
                    ("build [release:stable] [upstream:18.5.1]", "", "18.5.1"),
                    ("build [release:stable] [upstream:18.5]", "18.6", "18.6"),
                    ("", "", "")):
                with self.subTest(message=message, requested=requested):
                    output.write_text("")
                    env = dict(os.environ, GITHUB_OUTPUT=str(output), INPUT_CHANNEL="stable",
                               INPUT_STAGE="full", UPSTREAM_REF=requested, EVENT_NAME="push",
                               HEAD_MESSAGE=message,
                               COMMITS=json.dumps([{"message": message}]))
                    result = run("bash", "-c", script, env=env, cwd=ROOT)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn(f"upstream_ref={expected}\n", output.read_text())

    def test_stable_image_version_separates_official_baseline_and_revision(self):
        script = workflow_script("rock5b-image-build.yml", "Set image version and release tags")
        script = 'git() { printf "%s\\n" "$OFFICIAL_META"; }\n' + script
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            meta = base / "buildroot-external/meta"
            meta.parent.mkdir()
            for version, suffix in (("18.5", ""), ("18.5.1", "1")):
                with self.subTest(version=version):
                    meta.write_text('VERSION_MAJOR="99"\nVERSION_MINOR="1"\nVERSION_SUFFIX="dev123"\n')
                    official = f'VERSION_MAJOR="18"\nVERSION_MINOR="5"\nVERSION_SUFFIX="{suffix}"\n'
                    env = dict(os.environ, BUILD_TREE=tmp, GITHUB_ENV=str(base / "env"),
                               GITHUB_OUTPUT=str(base / "output"),
                               CHANNEL="stable", UPSTREAM_REF=version, OFFICIAL_META=official,
                               ROCK5B_REVISION="2", DISTRIBUTION_VERSION=f"18.5.{suffix or '0'}.2",
                               GITHUB_RUN_ID="12", GITHUB_RUN_ATTEMPT="1")
                    result = run("bash", "-c", script, env=env)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(meta.read_text().strip(),
                                     official.replace(f'VERSION_SUFFIX="{suffix}"',
                                                      f'VERSION_SUFFIX="{suffix or "0"}.2"').strip())
                    env["UPSTREAM_REF"] = "18.6"
                    self.assertNotEqual(run("bash", "-c", script, env=env).returncode, 0)

    def test_sync_pinned_kernel_and_uboot_without_overwriting_board_features(self):
        original = (ROOT / "buildroot-external/configs/rock5b_defconfig").read_text()
        cases = (
            (original, 'VALUE="6.18.71"'),
            (original.replace('VALUE="6.18.71"', 'VALUE="6.18.59"'), 'VALUE="6.18.71"'),
            (original.replace('VALUE="6.18.71"', 'VALUE="6.18.72"'), 'VALUE="6.18.72"'),
        )
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp)
            board = tree / "buildroot-external/configs/rock5b_defconfig"
            board.parent.mkdir(parents=True)
            for upstream, kernel in cases:
                upstream = upstream.replace('VALUE="2026.04"', 'VALUE="2026.07"')
                expected = original.replace('VALUE="6.18.71"', kernel).replace(
                    'VALUE="2026.04"', 'VALUE="2026.07"')
                board.write_text(original)
                with patch.object(synchronizer.subprocess, "run", return_value=
                                  subprocess.CompletedProcess([], 0, stdout=upstream)):
                    synchronizer.synchronize(tree)
                self.assertEqual(board.read_text(), expected)
                self.assertIn('BR2_TARGET_UBOOT_BOARD_DEFCONFIG="rock5b-rk3588"', board.read_text())
                self.assertIn("BR2_PACKAGE_LINUX_FIRMWARE_ARM_MALI_CSF=y", board.read_text())

    def test_kernel_series_change_or_missing_pin_fails_without_writing(self):
        original = (ROOT / "buildroot-external/configs/rock5b_defconfig").read_text()
        cases = [original.replace('VALUE="6.18.71"', 'VALUE="7.0.1"'),
                 original.replace('BR2_LINUX_KERNEL_CUSTOM_VERSION_VALUE="6.18.71"\n', ""),
                 original.replace('VALUE="2026.04"', 'VALUE="main"')]
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp)
            board = tree / "buildroot-external/configs/rock5b_defconfig"
            board.parent.mkdir(parents=True)
            for upstream in cases:
                board.write_text(original)
                with patch.object(synchronizer.subprocess, "run", return_value=
                                  subprocess.CompletedProcess([], 0, stdout=upstream)):
                    with self.assertRaises(ValueError):
                        synchronizer.synchronize(tree)
                self.assertEqual(board.read_text(), original)

    def test_workflow_release_order_and_reusable_checkout(self):
        workflow = (ROOT / ".github/workflows/rock5b-image-build.yml").read_text()
        self.assertLess(workflow.index("Preserve a historical release"),
                        workflow.index("Publish the image to the channel release"))
        self.assertLess(workflow.index("Publish the image to the channel release"),
                        workflow.index("Publish the versioned stable release"))
        self.assertIn("ref: ${{ env.OVERLAY_SHA }}", workflow)
        self.assertIn("target_commitish: ${{ env.OVERLAY_SHA }}", workflow)
        self.assertIn("if: needs.prepare.outputs.build == 'true'", workflow)
        self.assertIn("Upstream release tag moved", workflow)
        self.assertIn("name: Report build timeout or failure", workflow)
        self.assertIn("name: Report signing or publication failure", workflow)
        self.assertEqual(workflow.count("if: cancelled() || failure()"), 2)
        scheduler = (ROOT / ".github/workflows/rock5b-stable-release.yml").read_text()
        self.assertNotIn("schedule:", scheduler)
        self.assertNotIn("cron:", scheduler)
        self.assertIn("workflow_dispatch:", scheduler)
        self.assertIn("rock5b-image-build.yml@rock5b-19", scheduler)
        self.assertIn("overlay_ref: rock5b-19", scheduler)
        self.assertIn("channel: stable", scheduler)


if __name__ == "__main__":
    unittest.main()
