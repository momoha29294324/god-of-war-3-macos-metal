"""Synthetic authority, binding, same-byte and exact signer gates."""
from pathlib import Path
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
import incremental_coverage as inc
import paired_profiles
import pso_seed
from build import info
from test_ios_sign_coverage import archive, executable


class IncrementalCoverage(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.root / "authority"
        self.image = self.root / "shaders.img"
        self.image.write_bytes(b"original image")
        self.required = self.root / "requirements"
        self.required.write_bytes(b"independent")
        self.expected = info(play=True)
        self.paths = {row["directory"] + "/" + n: (row["directory"]+n).encode()
                      for row in paired_profiles.MANIFEST["profiles"].values() for n in inc.NAMES}
        rows = {mode: {**row, **{n: inc.digest(self.paths[row["directory"] + "/" + n]) for n in inc.NAMES}}
                for mode, row in paired_profiles.MANIFEST["profiles"].items()}
        manifest = dict(paired_profiles.MANIFEST, profiles=rows)
        pair = dict(play=True, internal_profiles=manifest, graphics_integrity={"version":1},
                    shader_image_sha256=bytes.fromhex(inc.file_digest(self.image)))
        self.enterContext(patch("paired_profiles.MANIFEST", manifest))
        self.entries = {inc.PREFIX+n: body for n,body in self.paths.items()}
        self.entries.update({inc.EXEC: executable(), inc.PREFIX+"Info.plist": plistlib.dumps(self.expected),
                             inc.PREFIX+"Game/Pair.plist":plistlib.dumps(pair)})
        self.archive = archive(self.root/"unsigned.ipa", self.entries)
        self.signed_entries = self.entries | {inc.EXEC:executable(True), inc.PROVISION:b"fake profile",
                                               inc.CODE_RESOURCES:b"fake signature"}
        self.signed = archive(self.root/"signed.ipa", self.signed_entries)
        self.links = {"diagnostic":False, "prebake_linked":True, "compute_adapters":{"tag":1}}
        self.product = self.links | {"image":inc.file_digest(self.image), "build":"24"}
        self.enterContext(patch("incremental_coverage.tool_identity", return_value="tools-v1"))
        self.enterContext(patch("incremental_coverage._linked", return_value=self.links))

    def start(self, store):
        return inc.Incremental(store,self.image,self.required,self.root,self.root)

    def seed(self):
        with inc.ProofStore(self.store,create=True) as store, self.start(store) as t:
            b=t.prepare(self.archive,self.root/"seed",self.expected)
            t.seed(self.product)
            return b

    def test_separate_process_can_use_private_proof_without_reading_external_report(self):
        b=self.seed()
        module=str(Path(inc.__file__).parent)
        code = """import json,sys; from pathlib import Path
from incremental_coverage import ProofStore
with ProofStore(Path(sys.argv[1])) as p: print(json.dumps(p.get(json.loads(sys.argv[2]))))
"""
        raw=subprocess.check_output([sys.executable,"-B","-c",code,str(self.store),json.dumps(b)],
                                    env=dict(os.environ,PYTHONPATH=module),text=True)
        self.assertEqual(json.loads(raw),self.product)

    def test_copied_authority_and_receipt_and_edited_receipt_fail(self):
        b=self.seed()
        foreign=self.root/"other"
        shutil.copytree(self.store,foreign)
        for target in (foreign, self.store):
            with inc.ProofStore(target) as p:
                if target==self.store:
                    receipt=p.path(b)
                    data=json.loads(receipt.read_text())
                    data["body"]["audit"]["build"]="99"
                    receipt.write_text(json.dumps(data))
                with self.assertRaisesRegex(inc.NeedFullAudit,"authenticated"):
                    p.get(b)

    def test_same_size_mtime_rewrite_and_replacement_by_same_bytes_fail_held_input(self):
        for how in ("write","replace"):
            with self.subTest(how=how), inc.SealedInput(self.image) as held:
                before=self.image.stat()
                checked=held.sha()
                if how=="write":
                    self.image.write_bytes(b"modified image")
                    os.utime(self.image,ns=(before.st_atime_ns,before.st_mtime_ns))
                else:
                    raw=self.image.read_bytes()
                    replacement=self.root/"replacement"
                    replacement.write_bytes(raw)
                    replacement.replace(self.image)
                    self.assertEqual(checked,inc.file_digest(self.image))
                with self.assertRaisesRegex(inc.NeedFullAudit,"input changed"):
                    held.check()

    def test_changed_exact_compiled_binary_invalidates_old_proof(self):
        self.seed()
        exe=bytearray(executable())
        exe[520] ^= 1
        updated=archive(self.root/"different.ipa",self.entries|{inc.EXEC:bytes(exe)})
        with inc.ProofStore(self.store) as store, self.start(store) as t:
            t.prepare(updated,self.root/"fresh",self.expected)
            with self.assertRaisesRegex(inc.NeedFullAudit,"matching"):
                t.require()

    def test_signed_bytes_verified_and_modified_executable_rejected_before_codesign(self):
        self.seed()
        with inc.ProofStore(self.store) as store, self.start(store) as t:
            t.prepare(self.archive,self.root/"fresh",self.expected)
            t.require()
            with patch("incremental_coverage.check_signature") as verify:
                t.finish(self.signed,self.root/"checked",b"fake profile",{})
                verify.assert_called_once()
                wrong=bytearray(executable(True))
                wrong[513] ^= 1
                archive(self.signed,self.signed_entries|{inc.EXEC:wrong})
                with self.assertRaisesRegex(ValueError,"Executable payload changed"):
                    t.finish(self.signed,self.root/"bad",b"fake profile",{})
                verify.assert_called_once()

    def test_duplicate_case_collision_and_crc_rejected_before_extracting(self):
        for name in (inc.EXEC,inc.PREFIX+"gow3"):
            archive(self.signed,self.signed_entries)
            with warnings.catch_warnings(),zipfile.ZipFile(self.signed,"a") as z:
                warnings.simplefilter("ignore")
                z.writestr(name,b"not an executable")
            with self.subTest(name=name), self.assertRaisesRegex(inc.NeedFullAudit,"Duplicate"):
                inc.extract_ipa(self.signed,self.root/"bad",self.expected,signed=True)
        archive(self.signed,self.signed_entries)
        raw=self.signed.read_bytes()
        self.signed.write_bytes(raw.replace(b"fake profile",b"fake PROFILE"))
        with self.assertRaisesRegex(zipfile.BadZipFile,"CRC"):
            inc.extract_ipa(self.signed,self.root/"crc",self.expected,signed=True)

    def bundle_variant(self, leaf, function="compute_ok", **extra_pair):
        shader_id="8"*64
        pair=plistlib.loads(self.entries[inc.PAIR])
        value=pso_seed.encode([pso_seed.canonical("C",[leaf,["C",[0,function]],"C"])],shader_id)
        pair.update(shader_id=shader_id,bundled_pso={"version":1,"bytes":len(value),
                    "sha256":bytes.fromhex(inc.digest(value))})
        pair.update(extra_pair)
        entries=self.entries|{inc.PAIR:plistlib.dumps(pair,fmt=plistlib.FMT_BINARY),inc.APP_SEED:value}
        return archive(self.root/(leaf+".ipa"),entries),entries,pair

    def enroll_bundled(self, picked, pair, entries):
        def real_pair_receipt(_app,_raw,receipt):
            return self.links|{"pair":receipt}
        self.enterContext(patch("incremental_coverage._linked",side_effect=real_pair_receipt))
        prod=self.product|{"pair":inc.digest(entries[inc.PAIR]),"bundled_pso":pso_seed.bundled_bytes(entries[inc.APP_SEED],pair),
                           "pso_exports":[{"compute_ok":"compute","fragment_only":"fragment"},{},{}]}
        with inc.ProofStore(self.store,create=True) as store,self.start(store) as t:
            binding=t.prepare(picked,self.root/"seed-bundle",self.expected)
            t.seed(prod)
        return binding

    def test_seed_only_projection_reuses_review_but_keeps_exact_current_signed_resources(self):
        old,before,pair=self.bundle_variant("seed-old")
        new,after,pair2=self.bundle_variant("seed-new")
        self.assertNotEqual(before[inc.APP_SEED],after[inc.APP_SEED])
        self.assertNotEqual(before[inc.PAIR],after[inc.PAIR])
        self.seed()
        with inc.ProofStore(self.store) as store,self.start(store) as t:
            t.prepare(new,self.root/"before-migration",self.expected)
            with self.assertRaisesRegex(inc.NeedFullAudit,"matching"): t.require()
        binding=self.enroll_bundled(old,pair,before)
        self.assertEqual(binding["pso_policy"],inc.SEED_POLICY)
        self.assertNotIn(inc.APP_SEED,binding["assets"])
        with inc.ProofStore(self.store) as store,self.start(store) as t:
            self.assertEqual(t.prepare(new,self.root/"new-bundle",self.expected),binding)
            proof=t.require()
            self.assertNotEqual(proof["bundled_pso"],pso_seed.bundled_bytes(after[inc.APP_SEED],pair2))
            signed={inc.EXEC:executable(True),inc.PROVISION:b"test profile",inc.CODE_RESOURCES:b"test signature"}
            with patch("incremental_coverage.check_signature") as verified:
                t.finish(archive(self.root/"same-signed.ipa",after|signed),self.root/"signed-seed",b"test profile",{})
                verified.assert_called_once()
                # Replacing both valid new resource pins + TSV with another
                # individually valid pair is still invalid in this transaction.
                with self.assertRaisesRegex(inc.NeedFullAudit,"resources changed"):
                    t.finish(archive(self.root/"stale-signed.ipa",before|signed),self.root/"stale-check",b"test profile",{})
                verified.assert_called_once()

    def test_seed_only_policy_fails_closed_for_unaudited_refs_and_immutable_mutations(self):
        old,before,pair=self.bundle_variant("seed-base")
        self.enroll_bundled(old,pair,before)
        for name in ("not_exported","fragment_only"):
            challenger,_,_=self.bundle_variant("test-"+name,function=name)
            with inc.ProofStore(self.store) as store,self.start(store) as t:
                t.prepare(challenger,self.root/("case-"+name),self.expected)
                with self.assertRaisesRegex(inc.NeedFullAudit,"Unverified bundled PSO"):
                    t.require()
        for field,value in (("graphics_integrity",{"version":1,"recipes":{"x":b"z"}}),
                            ("legacy_graphics",{"sha":b"changed"}),("extra",True)):
            challenger,_,_=self.bundle_variant(field,**{field:value})
            with inc.ProofStore(self.store) as store,self.start(store) as t:
                t.prepare(challenger,self.root/("case-"+field),self.expected)
                with self.assertRaisesRegex(inc.NeedFullAudit,"matching"): t.require()
        for name,mutations,error in (
            ("tsv",{inc.APP_SEED:before[inc.APP_SEED].replace(b"seed-base",b"seed-modf")},"Invalid bundled"),
            ("pair-encoding",{inc.PAIR:plistlib.dumps(pair,fmt=plistlib.FMT_XML)},"canonical Pair"),
            ("profile",{inc.PREFIX+"Game540/patches.bin":b"different"},"sealed loader"),
            ("other-path",{inc.PREFIX+"Game540/pso_manifest.tsv":before[inc.APP_SEED]},"Unexpected bundled"),
        ):
            challenger=archive(self.root/(name+".ipa"),before|mutations)
            with inc.ProofStore(self.store) as store,self.start(store) as t:
                with self.assertRaisesRegex(inc.NeedFullAudit,error):
                    t.prepare(challenger,self.root/("case-"+name),self.expected)

    def test_linker_cohort_changes_only_for_a_required_object(self):
        with inc.ProofStore(self.store,create=True):
            pass
        exe,pad,core=(self.root/name for name in ("linked","TouchPad.m.o","Screen.m.o"))
        exe.write_bytes(b"first link")
        pad.write_bytes(b"first UI")
        core.write_bytes(b"core")
        def record():
            inc.attest_link(self.store,exe,[pad,core],["Metal"])
            with inc.ProofStore(self.store) as p:
                return p.runtime_for(inc.file_digest(exe))
        first=record()
        exe.write_bytes(b"second link")
        pad.write_bytes(b"second UI")
        self.assertEqual(record(),first)
        exe.write_bytes(b"third link")
        core.write_bytes(b"changed core")
        self.assertNotEqual(record(),first)

    def test_different_unproved_version_and_exact_known_cohort(self):
        exe=bytearray(executable())
        exe[520]^=1
        candidate=archive(self.root/"new.ipa",self.entries|{inc.EXEC:bytes(exe)})
        with inc.ProofStore(self.store,create=True) as store:
            # Emulate the trusted local linker for both executable births.
            for data in (executable(),bytes(exe)):
                store._put_verified({"building_binary":inc.digest(data)},{"runtime":{"cohort":"same"}})
        self.seed()
        with inc.ProofStore(self.store) as store, self.start(store) as t:
            t.prepare(candidate,self.root/"cohort",self.expected)
            self.assertEqual(t.require(),self.product)
        changed=archive(self.root/"package.ipa",self.entries|{
            inc.PREFIX+"Info.plist":plistlib.dumps(self.expected|{"CFBundleVersion":"25"})})
        with inc.ProofStore(self.store) as store, self.start(store) as t:
            t.prepare(changed,self.root/"version",self.expected|{"CFBundleVersion":"25"})
            self.assertEqual(t.require(),self.product)
