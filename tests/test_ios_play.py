"""Device packaging tests with synthetic identities and no local keys or game data."""
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import plistlib
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
from build import IPA, archive, info, ipa_name, launcher_art, stage_launcher
import paired_profiles
import play_deps
from sign_play import PREFIX, check_release_ipa, entitlements, inspect_play_ipa, sign


class PlayBuild(unittest.TestCase):
    def setUp(self):
        self.identity = hashlib.sha1(b"fixture").hexdigest()
        self.profile_files = {(row["directory"], name): (mode + " " + name).encode()
                              for mode, row in paired_profiles.ROWS.items() for name in paired_profiles.NAMES}
        rows = {mode: {**row, **{name: hashlib.sha256(self.profile_files[row["directory"], name]).hexdigest()
                                 for name in paired_profiles.NAMES}}
                for mode, row in paired_profiles.ROWS.items()}
        self.manifest = {**paired_profiles.MANIFEST, "profiles": rows}
        self.enterContext(patch.multiple(paired_profiles, ROWS=rows, MANIFEST=self.manifest))
        self.profile = {
            "Platform": ["iOS"],
            "ProvisionedDevices": ["test-device"],
            "DeveloperCertificates": [b"fixture"],
            "ApplicationIdentifierPrefix": ["EXAMPLE"],
            "Entitlements": {"application-identifier": "EXAMPLE.*",
                             "com.apple.developer.team-identifier": "EXAMPLE",
                             "get-task-allow": True},
            "ExpirationDate": datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=2),
        }

    def test_private_launcher_art_is_complete_and_only_exported_layers_are_staged(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", GOW3_LAUNCHER_ART=tmp):
            root = Path(tmp)
            app = root / "GOW3.app"
            app.mkdir()
            (root / "menu.png").write_bytes(b"private capture")
            layers = {"Backdrop.jpg", "Title.png", "Stroke.png"}
            for name in sorted(layers):
                with self.assertRaisesRegex(ValueError, "Missing launcher artwork"):
                    launcher_art()
                (root / name).write_bytes(name.encode())
            with patch("build.subprocess.check_output", return_value="bade123\n"):
                stage_launcher(app, launcher_art())
            staged = app / "Launcher"
            self.assertEqual({f.name for f in staged.iterdir()}, layers | {"Build.plist"})
            metadata = plistlib.loads((staged / "Build.plist").read_bytes())
            self.assertEqual(metadata["revision"], "bade123")
            datetime.strptime(metadata["date"], "%Y.%m.%d")
            self.assertEqual(datetime.fromisoformat(metadata["built"]).utcoffset(), timedelta(0))

    def test_game_mode_is_available_in_play(self):
        for suffix in (None, "v2-perf"):
            metadata = info(play=True, bundle_suffix=suffix)
            self.assertIs(metadata["LSSupportsGameMode"], True)
        self.assertNotIn("LSSupportsGameMode", info())

    def test_one_container_and_explicit_application_identifier(self):
        bundle = info(play=True)["CFBundleIdentifier"]
        self.assertEqual(info(True, play=True), info(play=True))
        self.assertEqual(bundle, "org.gow3apple.ios")
        self.assertEqual(info()["CFBundleIdentifier"], bundle)
        self.assertEqual(info(True)["CFBundleIdentifier"], "org.gow3apple.ios.part")
        self.assertEqual(info(True, bundle_suffix="opening-2")["CFBundleIdentifier"], bundle + ".opening-2")
        approved = entitlements(self.profile, self.identity, "test-device")
        self.assertEqual(approved["application-identifier"], "EXAMPLE." + bundle)
        self.profile["Entitlements"]["application-identifier"] = "EXAMPLE." + bundle
        self.assertEqual(approved, entitlements(self.profile, self.identity, "test-device"))

    def test_only_authorized_memory_capabilities_are_signed(self):
        memory = "com.apple.developer.kernel.increased-memory-limit"
        address = "com.apple.developer.kernel.extended-virtual-addressing"
        allowed = self.profile["Entitlements"]
        original = entitlements(self.profile, self.identity, "test-device")
        self.assertNotIn(memory, original)
        self.assertNotIn(address, original)
        allowed.update({memory: True, address: False, "unrelated": True})
        self.assertEqual(entitlements(self.profile, self.identity, "test-device"), original | {memory: True})
        allowed.update({memory: "true", address: True})
        self.assertEqual(entitlements(self.profile, self.identity, "test-device"), original | {address: True})

    def test_incompatible_profile(self):
        for identity, device in ((self.identity, "other-device"), ("bad", "test-device")):
            with self.assertRaises(ValueError):
                entitlements(self.profile, identity, device)
        self.profile["Entitlements"]["application-identifier"] = "EXAMPLE.org.other.*"
        with self.assertRaises(ValueError):
            entitlements(self.profile, self.identity, None)
        self.profile["Entitlements"]["application-identifier"] = "EXAMPLE.*"
        self.profile["ExpirationDate"] = datetime(2001, 1, 1)
        with self.assertRaises(ValueError):
            entitlements(self.profile, self.identity, None)

    def test_suffix_format_and_filenames(self):
        for bad in ("", ".perf", "perf.old", "PERF", "a/b", "../x", " 空", "part",
                    "a\n", "-start", "end-", "x" * 33):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                info(play=True, bundle_suffix=bad)
        self.assertEqual(info(play=True, bundle_suffix="v2-perf")["CFBundleIdentifier"],
                         "org.gow3apple.ios.v2-perf")
        self.assertEqual(ipa_name(), IPA)
        self.assertEqual(ipa_name(signed=True), "GOW3-CUSA01740-Device.ipa")
        names = {ipa_name(bundle_suffix=s, signed=signed).lower()
                 for s in (None, "device", "perf", "perf-device") for signed in (False, True)}
        self.assertEqual(len(names), 8)

    def package(self, root, *, suffix=None, signed=False, legacy=False, exe=b"fixture"):
        app = root / "GOW3.app"
        app.mkdir()
        release = root / "iOS-Play"
        release.mkdir(exist_ok=True)
        metadata = info(play=True, bundle_suffix=suffix)
        if legacy:
            metadata["CFBundleIdentifier"] = "org.gow3pc.ios.play"
        (app / "Info.plist").write_bytes(plistlib.dumps(metadata))
        (app / "Game").mkdir()
        (app / "Game/Pair.plist").write_bytes(plistlib.dumps({"play": True, "internal_profiles": self.manifest}))
        for (directory, name), body in self.profile_files.items():
            leaf = app / directory / name
            leaf.parent.mkdir(exist_ok=True)
            leaf.write_bytes(body)
        (app / "GOW3").write_bytes(exe)
        (app / "GOW3").chmod(0o755)
        archive(app, release, bundle_suffix=suffix)
        path = release / ipa_name(bundle_suffix=suffix)
        if signed:  # Metadata preflight fixture, intentionally not a real signature.
            with zipfile.ZipFile(path, "a") as z:
                z.writestr(PREFIX + "embedded.mobileprovision", b"profile fixture")
                z.writestr(PREFIX + "_CodeSignature/CodeResources", b"signature fixture")
        return path

    def test_incomplete_shader_coverage_stops_before_codesign(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.package(root)
            for name in ("profile", "required", "shaders.img"):
                (root / name).write_bytes(b"fixture")
            with patch("sign_play.subprocess.check_output", return_value=plistlib.dumps(self.profile)), \
                 patch("sign_play.subprocess.run") as commands, \
                 patch("air_cache.AirCache.local"), \
                 patch("shader_coverage.verify", side_effect=ValueError("incomplete shader coverage")) as gate:
                with self.assertRaisesRegex(ValueError, "requires --shader-requirements"):
                    sign(root, root / "profile", self.identity, "test-device")
                with self.assertRaisesRegex(ValueError, "incomplete shader coverage"):
                    sign(root, root / "profile", self.identity, "test-device", shader_requirements=root / "required",
                         shaders=root / "shaders.img", touchnx=root)
                gate.assert_called_once()
                self.assertFalse(any(c.args[0][0] in ("codesign", "ditto") for c in commands.call_args_list))
            self.assertFalse((root / "iOS-Play" / ipa_name(signed=True)).exists())

    def test_unsigned_metadata_and_wrong_profile_fail_before_codesign(self):
        test_id = "org.gow3apple.ios.perf"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            ipa = self.package(root, suffix="perf")
            (root / "profile").write_bytes(b"fixture")
            with zipfile.ZipFile(ipa) as z:
                self.assertEqual(inspect_play_ipa(z, bundle_suffix="perf")["CFBundleIdentifier"], test_id)
                with self.assertRaisesRegex(ValueError, "Expected bundle ID org.gow3apple.ios"):
                    inspect_play_ipa(z)
            self.profile["Entitlements"]["application-identifier"] = "EXAMPLE.org.gow3apple.ios"
            with patch("sign_play.subprocess.check_output", return_value=plistlib.dumps(self.profile)) as decode:
                with patch("sign_play.subprocess.run") as commands:
                    with self.assertRaisesRegex(ValueError, "does not cover bundle ID " + test_id):
                        sign(root, root / "profile", self.identity, "test-device", bundle_suffix="perf")
                    commands.assert_not_called()
                self.assertEqual(decode.call_args.args[0][:3], ["security", "cms", "-D"])
            self.profile["Entitlements"]["application-identifier"] = "EXAMPLE.org.gow3pc.ios.play"
            with self.assertRaisesRegex(ValueError, "does not cover bundle ID org.gow3apple.ios"):
                entitlements(self.profile, self.identity, "test-device")
            self.profile["Entitlements"]["application-identifier"] = "EXAMPLE.org.gow3apple.ios.*"
            self.assertEqual(entitlements(self.profile, self.identity, "test-device", test_id)
                             ["application-identifier"], "EXAMPLE." + test_id)

    def test_preflight_rejects_test_legacy_and_unsigned(self):
        for signed, suffix, legacy in ((True, None, False), (True, "perf", False),
                                       (True, None, True), (False, None, False)):
            with self.subTest(signed=signed, suffix=suffix, legacy=legacy), tempfile.TemporaryDirectory() as folder:
                ipa = self.package(Path(folder), suffix=suffix, signed=signed, legacy=legacy)
                if signed and suffix is None and not legacy:
                    self.assertEqual(check_release_ipa(ipa), "org.gow3apple.ios")
                else:
                    with self.assertRaises(ValueError):
                        check_release_ipa(ipa)

    def test_same_id_replay_marker_rejected_even_across_read_boundary(self):
        with tempfile.TemporaryDirectory() as folder:
            data = b"x" * ((1 << 20) - 8) + b"G3_IOS_FIRST_BATTLE_DIAGNOSTIC_V1"
            ipa = self.package(Path(folder), signed=True, exe=data)
            with self.assertRaisesRegex(ValueError, "diagnostic cannot be released"):
                check_release_ipa(ipa)

    def test_corrupt_dependency_never_extracted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "ffmpeg.tar").write_bytes(b"short download")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                play_deps.unpack(root, "ffmpeg")
            self.assertFalse((root / "fmt").exists())
