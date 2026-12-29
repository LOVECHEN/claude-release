import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from archive import Asset, check, newest, parts, publish, report
from mirror import select
from mobile import inspect_apk, links, SIGNERS
from sources import desktop_build, desktop_files, npm_files, binaries, historical_desktop, LEGACY


class MirrorTests(unittest.TestCase):
    def test_order(self):
        self.assertEqual(newest(["2.1.9", "2.1.100", "2.1.98"])[0], "2.1.100")
        with self.assertRaises(ValueError):
            newest(["../bad"])

    def test_queue(self):
        known = {"code-2.1.4": {"draft": False}, "code-2.1.3": {"draft": True}}
        todo = select("code", ["2.1.4", "2.1.5"], ["2.1.2", "2.1.3"], known, 1, "")
        self.assertEqual(todo, ["2.1.5", "2.1.2"])

    def test_full_queue(self):
        hist = [f"1.0.{i}" for i in range(7)]
        known = {"code-1.0.4": {"draft": True}, "code-1.0.3": {"draft": False}}
        todo = select("code", [], hist, known, 20, "")
        self.assertEqual(todo[:3], ["1.0.6", "1.0.4", "1.0.0"])
        self.assertCountEqual(todo, [v for v in hist if v != "1.0.3"])
        self.assertEqual(select("code", [], hist, known, 0, ""), [])

    @patch("sources.fetch")
    def test_legacy_desktop(self, fetch):
        sha = "a" * 40
        fetch.return_value = f'version "0.4.8,{sha}"\nsha256 "{"b"*64}"\nurl "{LEGACY}/nest"'.encode()
        files = list(historical_desktop("0.4.8", False, set(), {"0.4.8": "ref"}, {}))
        self.assertEqual(files[0].url, f"{LEGACY}/release-0.4.8-artifact-{sha}.zip")
        self.assertEqual(len({f.name for f in files}), len(files))

    @patch("archive.gh")
    def test_unverified_draft_not_published(self, gh):
        gh.return_value = '{"assets":[]}'
        with self.assertRaisesRegex(ValueError, "Remote asset verification"):
            publish({}, "code-1.0.0", "Sample", [Asset("sample.bin", "https://example.org", data=b"abc")])
        self.assertFalse(any(c.args[:2] == ("release", "edit") for c in gh.call_args_list))

    def test_incomplete_public_release(self):
        with self.assertRaises(RuntimeError):
            report("code", ["1.0.0"], {"code-1.0.0": {"draft": False, "assets": []}})

    def test_parts(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / "abc"
            p.write_bytes(b"0123456789")
            self.assertEqual([x.read_bytes() for x in parts(p, 4)], [b"0123", b"4567", b"89"])
            self.assertEqual(check(Asset("abc", "", size=10), p), hashlib.sha256(p.read_bytes()).hexdigest())
            with self.assertRaises(ValueError):
                check(Asset("abc", "", sha256="0"*64), p)
            with self.assertRaises(ValueError):
                check(Asset("abc", "", integrity="sha512-AAAA"), p)

    def test_desktop(self):
        sha = "a"*40
        url = f"https://downloads.claude.ai/releases/darwin/universal/2.3.4/Claude-{sha}.dmg"
        self.assertEqual(desktop_build(url), ("2.3.4", sha))
        with self.assertRaises(ValueError):
            desktop_build(url.replace("claude.ai", "example.org"))
        items = list(desktop_files("2.3.4", {"darwin/universal": sha}, True))
        self.assertEqual(len(items), 6)
        self.assertEqual(len({i.name for i in items}), 6)

    def test_bad_package(self):
        with self.assertRaises(ValueError):
            list(npm_files("1.2.3", {"version": "1.2.3", "name": "other", "dist": {}}))

    @patch("sources.fetch", side_effect=[b'{"version":"1.0.1","platforms":{"darwin-arm64":{"size":1,"checksum":"a"}}}', None])
    def test_legacy(self, _):
        self.assertTrue(list(binaries("1.0.1", False))[-1].url.endswith("/darwin-arm64/claude"))

    @patch("mobile.run", return_value=b"Signer #1 certificate SHA-256 digest: 0000")
    def test_unknown_signer(self, _):
        with self.assertRaises(ValueError):
            inspect_apk(Path("sample"), Path("tools"), "cp")

    def test_rotated_android_signers(self):
        lines = "\n".join(SIGNERS) + "\n"
        info = b"package: name='com.anthropic.claude' versionCode='42' split='config.zh'"
        with patch("mobile.run", side_effect=[lines.encode(), info]):
            self.assertEqual(inspect_apk(Path("x"), Path("tools"), "cp"), ("42", SIGNERS, "config.zh"))
        with patch("mobile.run", return_value=(lines + "0000").encode()):
            with self.assertRaises(ValueError):
                inspect_apk(Path("x"), Path("tools"), "cp")

    def test_android_urls(self):
        url = "https://dl.androidpot.net/apk/com.anthropic.claude/26122419/34176531/files/base.apk"
        link = f'href="{url}"'
        self.assertEqual(links(link * 2, "26122419"), [url])
        other = url.replace("34176531", "d2909ab3")
        self.assertEqual(links(f'href="{other}"', "26122419"), [other])
        with self.assertRaises(ValueError):
            links(link, "26122418")
        with self.assertRaises(ValueError):
            links(link.replace("dl.androidpot.net", "other.org"), "26122419")
