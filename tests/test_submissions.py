import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import submissions as s
import market_registry as r


class SubmissionTests(unittest.TestCase):
    repo = "example/market"

    def setUp(self):
        self.approvals = {"schema": 1, "approvals": []}
        self.index = {"schema": 1, "mods": []}
        self.author = "PixelMaker"
        self.files = {"publisher.json": b'{"github":"PixelMaker"}', "mod/main.gd": b"extends Node\n"}

    def submission(self, name="demo", version="1.0.0"):
        data = dict(id=name, name="Mod", author="Author", category="Art", version=version,
                    description="Example", api_version=1, dependencies=[], min_game="", max_game="")
        self.files["market.json"] = json.dumps(data).encode()
        self.files["mod/mod.json"] = json.dumps(dict(data, entry="main.gd")).encode()
        return name, version, dict(self.files)

    def upload(self, repo, tag, assets, head):
        return dict(tag_name=tag, draft=False, prerelease=False,
                    assets=[dict(name=n, digest="sha256:" + s.digest(b), download_count=0,
                                 browser_download_url=f"https://github.com/{repo}/releases/download/{tag}/{n}")
                            for n, b in assets.items()])

    def register(self, sub):
        self.approvals, self.index = s.register(self.repo, "head", self.author, sub,
                                                self.approvals, self.index, self.upload)

    def test_review_and_release_are_identical(self):
        sub = self.submission()
        preview = s.register(self.repo, "head", self.author, sub, self.approvals, self.index)
        self.register(sub)
        self.assertEqual(preview, (self.approvals, self.index))
        self.assertEqual(self.index["mods"][0]["review"]["sha256"], self.approvals["approvals"][0]["sha256"])
        self.assertEqual(self.index["mods"][0]["review"]["status"], "reviewed")

    def test_central_downloads(self):
        self.register(self.submission())
        client = r.GitHubClient()
        item = self.index["mods"][0]
        asset = dict(browser_download_url=item["url"], digest="sha256:" + item["sha256"], download_count=12)
        with patch.object(client, "_api_get_json", return_value={"assets": [asset]}):
            self.assertEqual(client.central_downloads(item), 12)
            asset["digest"] = "changed"
            with self.assertRaises(r.RegistryError):
                client.central_downloads(item)

    def test_update_preserves_other_mod_and_history(self):
        self.register(self.submission())
        self.register(self.submission(name="other"))
        self.register(self.submission(version="1.0.1"))
        self.assertEqual(len(self.approvals["approvals"]), 3)
        self.assertEqual([m["version"] for m in self.index["mods"]], ["1.0.1", "1.0.0"])

    def test_duplicate_or_lower_version(self):
        self.register(self.submission())
        for version in ["1.0.0", "0.9.9"]:
            with self.assertRaises(r.RegistryError):
                self.register(self.submission(version=version))

    def test_publisher_not_author(self):
        self.author = "Other"
        with self.assertRaises(r.RegistryError):
            self.register(self.submission())

    def test_id_takeover(self):
        self.register(self.submission())
        self.author = "Other"
        self.files["publisher.json"] = b'{"github":"Other"}'
        with self.assertRaises(r.RegistryError):
            self.register(self.submission(version="2.0.0"))

    def test_external_approval_cannot_be_taken(self):
        self.approvals["approvals"].append(dict(id="demo", repo="Other/market", version="1.0.0", sha256="a"*64))
        with self.assertRaises(r.RegistryError):
            self.register(self.submission(version="2.0.0"))

    def test_changed_digest(self):
        upload = self.upload
        def tamper(*args):
            result = upload(*args)
            result["assets"][0]["digest"] = "sha256:" + "0"*64
            return result
        self.upload = tamper
        with self.assertRaises(r.RegistryError):
            self.register(self.submission())
        self.assertEqual(self.index["mods"], [])

    def test_bad_assets(self):
        for path in ["mod/a.exe", "mod/../missing", "cover.png"]:
            sub = self.submission()
            sub[2][path] = b"invalid"
            with self.assertRaises(r.RegistryError):
                self.register(sub)

    def test_pr_scope(self):
        for changes in [b"A\0.github/workflows/run.yml\0", b"M\0submissions/demo/1.0.0/mod/main.gd\0",
                        b"A\0submissions/demo/1.0.0/mod/a\0A\0submissions/demo/1.0.1/mod/b\0"]:
            with patch.object(s, "git", return_value=changes), self.assertRaises(r.RegistryError):
                s.read_submission("base", "head")

    def test_symlink(self):
        with patch.object(s, "git", side_effect=[b"A\0submissions/demo/1.0.0/mod/a\0", b"",
                b"120000 blob abc 3\tsubmissions/demo/1.0.0/mod/a\0"]), self.assertRaises(r.RegistryError):
            s.read_submission("base", "head")
