"""离线测试（仅 Python 标准库；不发网络请求、不执行模组、不启动 Godot）。"""
from __future__ import annotations

import hashlib
import io
import json
import sys
import tempfile
import unittest
import urllib.parse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import market_registry as reg  # noqa: E402


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def zip_bytes(
    entries: dict[str, bytes],
    compression: int = zipfile.ZIP_DEFLATED,
    attrs: dict[str, int] | None = None,
    infos: dict[str, dict] | None = None,
) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=compression) as archive:
        for name, data in entries.items():
            info = zipfile.ZipInfo(name, date_time=(2024, 1, 1, 0, 0, 0))
            info.compress_type = compression
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            if attrs and name in attrs:
                info.external_attr = attrs[name]
            if infos and name in infos:
                for key, value in infos[name].items():
                    setattr(info, key, value)
            archive.writestr(info, data)
    return buffer.getvalue()


def set_zip_flag_bits(data: bytes, bits: int) -> bytes:
    """把通用标志位写入本地文件头与中央目录头（用于测试加密/保留位拒绝）。"""
    buffer = bytearray(data)
    local = buffer.find(b"PK\x03\x04")
    if local < 0:
        raise AssertionError("missing local header")
    flags = int.from_bytes(buffer[local + 6:local + 8], "little") | bits
    buffer[local + 6:local + 8] = flags.to_bytes(2, "little")
    central = buffer.find(b"PK\x01\x02")
    if central < 0:
        raise AssertionError("missing central header")
    buffer[central + 8:central + 10] = flags.to_bytes(2, "little")
    return bytes(buffer)


def mod_doc(**overrides) -> dict:
    base = {
        "id": "demo",
        "name": "演示模组",
        "version": "1.0.0",
        "author": "作者",
        "description": "用于离线测试的模组",
        "api_version": 1,
        "entry": "main.gd",
        "dependencies": [],
        "min_game": "",
        "max_game": "",
    }
    base.update(overrides)
    return base


def market_doc(**overrides) -> dict:
    base = {
        "id": "demo",
        "name": "演示模组",
        "version": "1.0.0",
        "description": "用于离线测试的模组",
        "author": "作者",
        "category": "内容",
        "dependencies": [],
        "api_version": 1,
        "min_game": "",
        "max_game": "",
    }
    base.update(overrides)
    return base


class FakeClient:
    """离线 GitHub 替身（与 GitHubClient 同接口）。"""

    def __init__(self) -> None:
        self.repos: list[dict] = []
        self.releases: dict[str, dict | None] = {}
        self.assets: dict[tuple[str, int], list] = {}
        self.downloads: dict[str, bytes] = {}
        self.errors: dict[tuple, Exception] = {}
        self.search_error: Exception | None = None
        self.rate_limited = False
        self.search_incomplete = False
        self.calls = {"search": 0, "release": 0, "assets": 0, "download": 0}

    def iter_topic_repos(self, topic: str):
        self.calls["search"] += 1
        if topic != reg.TOPIC:
            raise AssertionError(topic)
        for item in self.repos:
            yield item
        if self.search_error is not None:
            if isinstance(self.search_error, reg.RateLimitedError):
                self.rate_limited = True
            raise self.search_error

    def latest_release(self, repo: str):
        self.calls["release"] += 1
        error = self.errors.get(("release", repo))
        if error is not None:
            raise error
        return self.releases.get(repo)

    def list_release_assets(self, repo: str, release_id: int):
        self.calls["assets"] += 1
        error = self.errors.get(("assets", repo))
        if error is not None:
            raise error
        return self.assets.get((repo, release_id), [])

    def download_asset(self, url: str, max_bytes: int) -> bytes:
        self.calls["download"] += 1
        error = self.errors.get(("download", url))
        if error is not None:
            raise error
        data = self.downloads.get(url)
        if data is None:
            raise reg.GitHubError(f"mock 缺少下载：{url}")
        if len(data) > max_bytes:
            raise reg.RegistryError("响应体超过大小上限")
        return data


def add_release(
    client: FakeClient,
    repo: str,
    *,
    version: str = "1.0.0",
    tag: str | None = None,
    mod_id: str | None = None,
    name: str = "演示模组",
    include_market: bool = True,
    market_overrides: dict | None = None,
    mod_overrides: dict | None = None,
    zip_entries: dict[str, bytes] | None = None,
    zip_name: str | None = None,
    downloads: int = 7,
    cover_png: bool = False,
    extra_assets: list | None = None,
    digest: str | None = None,
    size: int | None = None,
    drop_zip: bool = False,
    drop_digest: bool = False,
    tags: list[str] | None = None,
    url_override: str | None = None,
) -> dict:
    mod_id = mod_id or repo.split("/")[1]
    tag = tag if tag is not None else "v" + version
    zip_name = zip_name or f"{mod_id}-{version}.zip"
    if zip_entries is None:
        mod = mod_doc(id=mod_id, version=version, name=name)
        if mod_overrides:
            mod.update(mod_overrides)
        entries = {"mod.json": json.dumps(mod, ensure_ascii=False).encode("utf-8")}
        if mod.get("entry", "main.gd") != "":
            entries["main.gd"] = b"extends RefCounted\n"
    else:
        entries = zip_entries
    zip_data = zip_bytes(entries)
    sha = sha256_hex(zip_data)
    zip_url = url_override or f"https://github.com/{repo}/releases/download/{tag}/{zip_name}"
    zip_asset = {
        "name": zip_name,
        "size": len(zip_data) if size is None else size,
        "browser_download_url": zip_url,
        "download_count": downloads,
        "id": 1,
    }
    if not drop_digest:
        zip_asset["digest"] = digest if digest is not None else "sha256:" + sha
    assets: list[dict] = []
    if not drop_zip:
        assets.append(zip_asset)
    client.downloads[zip_url] = zip_data
    if include_market:
        market = market_doc(id=mod_id, version=version, name=name)
        if mod_overrides:
            for key in ("dependencies", "min_game", "max_game", "api_version"):
                if key in mod_overrides:
                    market[key] = mod_overrides[key]
        if market_overrides:
            market.update(market_overrides)
        market_bytes = json.dumps(market, ensure_ascii=False).encode("utf-8")
        market_url = f"https://github.com/{repo}/releases/download/{tag}/market.json"
        assets.append({
            "name": "market.json",
            "size": len(market_bytes),
            "digest": "sha256:" + sha256_hex(market_bytes),
            "browser_download_url": market_url,
            "download_count": 0,
            "id": 2,
        })
        client.downloads[market_url] = market_bytes
    if cover_png:
        cover_url = f"https://github.com/{repo}/releases/download/{tag}/cover.png"
        assets.append({
            "name": "cover.png",
            "size": 123,
            "digest": "sha256:" + "c" * 64,
            "browser_download_url": cover_url,
            "download_count": 0,
            "id": 3,
        })
    if extra_assets:
        assets.extend(extra_assets)
    release_id = 100 + len(client.releases)
    client.repos.append({"full_name": repo, "private": False, "visibility": "public"})
    client.releases[repo] = {
        "id": release_id,
        "tag_name": tag,
        "draft": False,
        "prerelease": False,
    }
    client.assets[(repo, release_id)] = assets
    return {
        "sha": sha, "url": zip_url, "zip_data": zip_data, "assets": assets,
        "release_id": release_id,
    }


def write_doc(root: Path, name: str, doc: dict) -> None:
    (root / name).write_text(
        json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )


def read_doc(root: Path, name: str) -> dict:
    return json.loads((root / name).read_text(encoding="utf-8"))


def approval(repo: str, mod_id: str, version: str, sha: str, **overrides) -> dict:
    out = {
        "id": mod_id,
        "repo": repo,
        "version": version,
        "sha256": sha,
        "status": "reviewed",
    }
    out.update(overrides)
    return out


class RegistryTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "registry"
        self.root.mkdir()
        write_doc(self.root, "index.json", {"schema": 1, "mods": []})
        write_doc(self.root, "candidates.json", {"schema": 1, "candidates": []})
        write_doc(self.root, "approvals.json", {"schema": 1, "approvals": []})

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def approve(self, *entries: dict) -> None:
        write_doc(self.root, "approvals.json", {"schema": 1, "approvals": list(entries)})

    def run_update(self, client: FakeClient, *, write: bool = True):
        return reg.run_update(self.root, client, write=write)


class TemplateTests(unittest.TestCase):
    def test_template_files_exist_and_are_initialized(self) -> None:
        self.assertTrue((ROOT / ".gdignore").is_file())
        self.assertTrue((ROOT / ".gitignore").is_file())
        self.assertTrue((ROOT / ".github" / "workflows" / "update-registry.yml").is_file())
        self.assertTrue((ROOT / "scripts" / "market_registry.py").is_file())
        self.assertTrue((ROOT / "scripts" / "update_registry.py").is_file())
        # 工程内的发布模板必须为空。独立部署后，审批和候选数据会随时间变化。
        reg.load_index_document(read_doc(ROOT, "index.json"), require_review=True)
        reg.load_approvals_document(read_doc(ROOT, "approvals.json"))
        reg.load_candidates_document(read_doc(ROOT, "candidates.json"))
        if (ROOT.parent.parent / "project.godot").is_file() and ROOT.parent.name == "marketplace":
            self.assertEqual(read_doc(ROOT, "index.json"), {"schema": 1, "mods": []})
            self.assertEqual(read_doc(ROOT, "approvals.json"), {"schema": 1, "approvals": []})
            self.assertEqual(read_doc(ROOT, "candidates.json"), {"schema": 1, "candidates": []})
        workflow = (ROOT / ".github" / "workflows" / "update-registry.yml").read_text(encoding="utf-8")
        self.assertIn("schedule", workflow)
        self.assertIn("workflow_dispatch", workflow)
        self.assertIn("contents: write", workflow)
        self.assertIn("pixel-manor-mod", (ROOT / "README.md").read_text(encoding="utf-8"))


class VersionAndIdTests(unittest.TestCase):
    def test_version_rules(self) -> None:
        self.assertEqual(reg.validate_version("1.2.3"), "1.2.3")
        self.assertEqual(reg.validate_version("v1.2.3"), "1.2.3")
        self.assertEqual(reg.validate_version("v01.02.03"), "01.02.03")
        self.assertEqual(reg.validate_version("", allow_empty=True), "")
        for bad in ("", "1.2", "1.2.3.4", "1.2.x", "vv1.2.3", "1.2.3-beta", "V1.2.3", " 1.2.3"):
            with self.subTest(bad=bad):
                with self.assertRaises(reg.RegistryError):
                    reg.validate_version(bad)
        self.assertLess(reg.version_key("1.2.3"), reg.version_key("1.10.0"))

    def test_id_and_repo_rules(self) -> None:
        self.assertEqual(reg.validate_id("demo_mod"), "demo_mod")
        for bad in ("", "Demo", "a-b", "x" * 49, "base", "core", "system", "engine"):
            with self.subTest(bad=bad):
                with self.assertRaises(reg.RegistryError):
                    reg.validate_id(bad)
        self.assertEqual(reg.validate_repo("Alice/demo-mod"), "Alice/demo-mod")
        for bad in (
            "", "alice", "alice/demo/x", "alice/.demo", "alice/demo.", "alice/de..mo",
            "alice/demo?x", "-alice/demo", "alice/bad name",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(reg.RegistryError):
                    reg.validate_repo(bad)

    def test_cover_and_url_rules(self) -> None:
        self.assertEqual(
            reg.validate_cover_url("https://raw.githubusercontent.com/a/b/main/cover.png?raw=1"),
            "https://raw.githubusercontent.com/a/b/main/cover.png?raw=1",
        )
        for bad in (
            "http://example.com/a.png", "https://example.com/a.jpg",
            "https://example.com/a.png/../b.png", "https://localhost/a.png",
            "https://example.com/a.png space", "https://user@example.com/a.png",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(reg.RegistryError):
                    reg.validate_cover_url(bad)


class ZipValidationTests(unittest.TestCase):
    def test_valid_zip_and_root_mod_json(self) -> None:
        mod = mod_doc()
        data = zip_bytes({
            "mod.json": json.dumps(mod).encode(),
            "main.gd": b"extends RefCounted\n",
            "data/patches/crops.json": b"{}",
        })
        archive = reg.inspect_zip_archive(data)
        self.assertEqual(archive["mod_json"], json.dumps(mod).encode())
        self.assertIn("data/patches/crops.json", archive["files"])

    def test_zip_rejects_unsafe_paths_and_bad_names(self) -> None:
        for name in (
            "../evil.txt", "/abs.txt", "C:/win.txt", "a//b.txt",
            "a/./b.txt", "mod.json/child.txt", "trailing./x.txt", "space /x.txt",
            "CON.txt", "data/", "a:b.txt", "bad<name.txt",
        ):
            body = zip_bytes({"mod.json": b"{}", name: b"x"})
            with self.subTest(name=name):
                with self.assertRaises(reg.RegistryError):
                    reg.inspect_zip_archive(body)

    def test_zip_requires_mod_json_at_root(self) -> None:
        body = zip_bytes({"mod/mod.json": b"{}"})
        with self.assertRaises(reg.RegistryError):
            reg.inspect_zip_archive(body)

    def test_zip_rejects_symlink_and_encrypted_and_bad_ext(self) -> None:
        symlink = zip_bytes(
            {"mod.json": b"{}", "link": b"target"},
            attrs={"link": 0o120777 << 16},
        )
        with self.assertRaises(reg.RegistryError):
            reg.inspect_zip_archive(symlink)
        exe = zip_bytes({"mod.json": b"{}", "tool.EXE": b"MZ"})
        with self.assertRaises(reg.RegistryError):
            reg.inspect_zip_archive(exe)
        encrypted = set_zip_flag_bits(zip_bytes({"mod.json": b"{}"}), 0x1)
        with self.assertRaises(reg.RegistryError):
            reg.inspect_zip_archive(encrypted)
        zip64 = zip_bytes({"mod.json": b"{}"}, infos={"mod.json": {"extract_version": 45}})
        with self.assertRaises(reg.RegistryError):
            reg.inspect_zip_archive(zip64)

    def test_zip_rejects_casefold_duplicates_and_file_dir_conflict(self) -> None:
        with self.assertRaises(reg.RegistryError):
            reg.inspect_zip_archive(zip_bytes({"mod.json": b"{}", "MOD.JSON": b"{}"}))
        with self.assertRaises(reg.RegistryError):
            reg.inspect_zip_archive(zip_bytes({"mod.json": b"{}", "foo": b"x", "foo/bar": b"y"}))

    def test_zip_limits_and_bomb_ratio(self) -> None:
        entries = {"mod.json": json.dumps(mod_doc()).encode(), "main.gd": b"extends RefCounted\n"}
        data = zip_bytes(entries)
        with self.assertRaises(reg.RegistryError):
            reg.inspect_zip_archive(data, reg.Limits(max_archive_bytes=16))
        with self.assertRaises(reg.RegistryError):
            reg.inspect_zip_archive(data, reg.Limits(max_entries=1))
        with self.assertRaises(reg.RegistryError):
            reg.inspect_zip_archive(data, reg.Limits(max_uncompressed_bytes=32))
        with self.assertRaises(reg.RegistryError):
            reg.inspect_zip_archive(data, reg.Limits(max_entry_bytes=8))
        with self.assertRaises(reg.RegistryError):
            reg.inspect_zip_archive(data, reg.Limits(max_manifest_bytes=8))
        bomb = zip_bytes({"mod.json": b"{}", "bomb.txt": b"0" * 100000})
        with self.assertRaises(reg.RegistryError):
            reg.inspect_zip_archive(bomb)


class ManifestTests(unittest.TestCase):
    def test_mod_manifest_requires_identity_and_safe_entry(self) -> None:
        files = {"mod.json", "main.gd", "data/patches/crops.json"}
        self.assertEqual(reg.validate_mod_manifest(mod_doc(), files)["version"], "1.0.0")
        self.assertEqual(
            reg.validate_mod_manifest(mod_doc(version="v1.2.3", entry=""), files)["version"],
            "1.2.3",
        )
        self.assertEqual(
            reg.validate_mod_manifest(mod_doc(patches=["data/patches/crops.json"]), files)["patches"],
            ["data/patches/crops.json"],
        )
        cases = [
            mod_doc(id="bad-id"),
            mod_doc(id="base"),
            mod_doc(name="  "),
            mod_doc(version="1.2"),
            mod_doc(version=None),
            mod_doc(api_version=2),
            mod_doc(entry="../main.gd"),
            mod_doc(entry="missing.gd"),
            mod_doc(entry="a\\main.gd"),
            mod_doc(entry="main.gd", patches=["data/missing.json"]),
            mod_doc(dependencies=["demo"]),
            mod_doc(dependencies=["x", "x"]),
            mod_doc(dependencies=["Bad"]),
            mod_doc(dependencies="x"),
            mod_doc(kind="huge"),
            mod_doc(order=True),
            mod_doc(min_game="2.0.0", max_game="1.0.0"),
            mod_doc(min_game="not-a-version"),
        ]
        for bad in cases:
            with self.subTest(bad=bad):
                with self.assertRaises(reg.RegistryError):
                    reg.validate_mod_manifest(bad, files)
        with self.assertRaises(reg.RegistryError):
            reg.validate_mod_manifest(mod_doc(entry="main.gd"), {"mod.json"})

    def test_market_metadata_strict_schema(self) -> None:
        manifest = reg.validate_mod_manifest(
            mod_doc(min_game="0.1.42", dependencies=["dep_a"]),
            {"mod.json", "main.gd"},
        )
        raw = market_doc(min_game="0.1.42", dependencies=["dep_a"])
        meta = reg.validate_market_metadata(raw, manifest)
        self.assertEqual(meta["min_game"], "0.1.42")
        self.assertNotIn("cover", meta)
        bad_cases = [
            {k: v for k, v in raw.items() if k != "min_game"},
            dict(raw, repo="alice/demo"),
            dict(raw, url="https://github.com/alice/demo/releases/download/v1.0.0/x.zip"),
            dict(raw, sha256="a" * 64),
            dict(raw, downloads=1),
            dict(raw, review={}),
            dict(raw, unknown=1),
            dict(raw, id="other"),
            dict(raw, version="2.0.0"),
            dict(raw, api_version=2),
            dict(raw, dependencies=[]),
            dict(raw, min_game="0.2.0"),
            dict(raw, description=" "),
            dict(raw, author=" "),
            dict(raw, category=" "),
            dict(raw, cover="http://example.com/a.png"),
            dict(raw, cover="https://example.com/a.jpg"),
            dict(raw, name="x" * 201),
        ]
        for bad in bad_cases:
            with self.subTest(bad=bad):
                with self.assertRaises(reg.RegistryError):
                    reg.validate_market_metadata(bad, manifest)

    def test_price_of_version_compat_min_max(self) -> None:
        manifest = reg.validate_mod_manifest(mod_doc(min_game="v0.1.42"), {"mod.json", "main.gd"})
        self.assertEqual(manifest["min_game"], "0.1.42")
        market = market_doc(min_game="0.1.42")
        self.assertEqual(reg.validate_market_metadata(market, manifest)["min_game"], "0.1.42")
        with self.assertRaises(reg.RegistryError):
            reg.validate_market_metadata(market_doc(min_game="0.1.43"), manifest)


class ReleaseProcessTests(RegistryTestBase):
    def test_unapproved_release_is_candidate_only(self) -> None:
        client = FakeClient()
        info = add_release(client, "alice/demo", downloads=7)
        summary = self.run_update(client)
        self.assertEqual(summary.index_count, 0)
        self.assertEqual(summary.candidate_count, 1)
        self.assertEqual(summary.changed_files, ["candidates.json"])
        index = read_doc(self.root, "index.json")
        self.assertEqual(index["mods"], [])
        candidates = read_doc(self.root, "candidates.json")["candidates"]
        self.assertEqual(len(candidates), 1)
        cand = candidates[0]
        self.assertEqual(
            set(cand.keys()),
            {
                "id", "name", "version", "author", "description", "category", "repo",
                "url", "sha256", "downloads", "dependencies", "min_game", "max_game",
                "api_version",
            },
        )
        self.assertEqual(cand["repo"], "alice/demo")
        self.assertEqual(cand["url"], info["url"])
        self.assertEqual(cand["sha256"], info["sha"])
        self.assertEqual(cand["downloads"], 7)
        self.assertEqual(cand["version"], "1.0.0")
        self.assertEqual(client.calls["download"], 2)  # ZIP + market.json

    def test_approval_publishes_index_with_matching_review_triple(self) -> None:
        client = FakeClient()
        info = add_release(client, "alice/demo", downloads=11)
        self.approve(approval("alice/demo", "demo", "1.0.0", info["sha"], status="official"))
        self.run_update(client)
        mods = read_doc(self.root, "index.json")["mods"]
        self.assertEqual(len(mods), 1)
        item = mods[0]
        self.assertEqual(item["id"], "demo")
        self.assertEqual(item["downloads"], 11)
        self.assertEqual(
            item["review"],
            {"status": "official", "id": "demo", "version": "1.0.0", "sha256": info["sha"]},
        )
        self.assertEqual(read_doc(self.root, "candidates.json")["candidates"], [])
        # 条目顺序与字段完整（含 min_game/max_game 空串、无 cover 键）
        self.assertNotIn("cover", item)
        self.assertEqual(item["min_game"], "")
        self.assertEqual(item["max_game"], "")
        self.assertEqual(item["api_version"], 1)

    def test_cover_png_asset_wins_over_market_cover(self) -> None:
        client = FakeClient()
        info = add_release(
            client, "alice/demo", cover_png=True,
            market_overrides={"cover": "https://example.com/market-cover.png"},
        )
        self.approve(approval("alice/demo", "demo", "1.0.0", info["sha"]))
        self.run_update(client)
        item = read_doc(self.root, "index.json")["mods"][0]
        self.assertEqual(
            item["cover"],
            "https://github.com/alice/demo/releases/download/v1.0.0/cover.png",
        )

    def test_market_cover_used_without_release_cover(self) -> None:
        client = FakeClient()
        info = add_release(
            client, "alice/demo",
            market_overrides={"cover": "https://example.com/market-cover.png"},
        )
        self.run_update(client)
        cand = read_doc(self.root, "candidates.json")["candidates"][0]
        self.assertEqual(cand["cover"], "https://example.com/market-cover.png")

    def test_fallback_without_market_json(self) -> None:
        client = FakeClient()
        info = add_release(
            client, "alice/demo", include_market=False,
            mod_overrides={
                "author": "", "description": "来自 mod.json 的简介",
                "min_game": "0.1.42", "dependencies": ["dep_x"],
            },
        )
        self.run_update(client)
        cand = read_doc(self.root, "candidates.json")["candidates"][0]
        self.assertEqual(cand["author"], "alice")
        self.assertEqual(cand["category"], "other")
        self.assertEqual(cand["description"], "来自 mod.json 的简介")
        self.assertEqual(cand["min_game"], "0.1.42")
        self.assertEqual(cand["dependencies"], ["dep_x"])
        self.assertNotIn("cover", cand)
        self.assertEqual(cand["sha256"], info["sha"])

    def test_fallback_without_market_json_requires_description(self) -> None:
        client = FakeClient()
        add_release(client, "alice/demo", include_market=False, mod_overrides={"description": ""})
        summary = self.run_update(client)
        self.assertEqual(summary.candidate_count, 0)
        self.assertTrue(summary.warnings)

    def test_extra_release_asset_is_ignored(self) -> None:
        client = FakeClient()
        info = add_release(
            client, "alice/demo",
            extra_assets=[{
                "name": "SHA256SUMS.txt", "size": 10,
                "browser_download_url": "https://github.com/alice/demo/releases/download/v1.0.0/SHA256SUMS.txt",
                "download_count": 0, "id": 4,
            }],
        )
        self.run_update(client)
        cand = read_doc(self.root, "candidates.json")["candidates"][0]
        self.assertEqual(cand["sha256"], info["sha"])

    def test_release_asset_shape_and_digest_failures(self) -> None:
        cases = [
            ("two_zip", lambda c: (add_release(c, "alice/demo"), add_extra_zip(c, "alice/demo"))),
            ("no_zip", lambda c: add_release(c, "alice/demo", drop_zip=True)),
            ("no_digest", lambda c: add_release(c, "alice/demo", drop_digest=True)),
            ("bad_digest", lambda c: add_release(c, "alice/demo", digest="sha256:" + "A" * 64)),
            ("digest_mismatch", lambda c: add_release(c, "alice/demo", digest="sha256:" + "0" * 64)),
            ("size_mismatch", lambda c: add_release(c, "alice/demo", size=999)),
            ("too_large", lambda c: add_release(c, "alice/demo", size=64 * 1024 * 1024 + 1)),
            ("bad_url_host", lambda c: add_release(
                c, "alice/demo", url_override="https://evil.example/alice/demo/releases/download/v1.0.0/demo-1.0.0.zip")),
            ("bad_url_tag", lambda c: add_release(
                c, "alice/demo", url_override="https://github.com/alice/demo/releases/download/v2.0.0/demo-1.0.0.zip")),
            ("bad_tag", lambda c: add_release(c, "alice/demo", tag="not-a-tag")),
            ("bad_market_json", lambda c: add_release(c, "alice/demo")),
            ("bad_sha_bytes", lambda c: add_release(c, "alice/demo")),
        ]
        # 单独测试实际字节与 digest 不一致
        for name, setup in cases:
            with self.subTest(name=name):
                client = FakeClient()
                setup(client)
                if name == "bad_market_json":
                    # 把 market.json 内容改成非法 JSON
                    for url, data in list(client.downloads.items()):
                        if url.endswith("/market.json"):
                            client.downloads[url] = b"{not json"
                            for asset in client.assets[("alice/demo", client.releases["alice/demo"]["id"])]:
                                if asset["name"] == "market.json":
                                    asset["size"] = len(client.downloads[url])
                                    asset["digest"] = "sha256:" + sha256_hex(client.downloads[url])
                if name == "bad_sha_bytes":
                    # 改动下载内容：长度相同但 digest 不符
                    for url, data in list(client.downloads.items()):
                        if url.endswith("/demo-1.0.0.zip"):
                            client.downloads[url] = data[:-1] + bytes([data[-1] ^ 0x01])
                summary = self.run_update(client)
                self.assertEqual(summary.candidate_count, 0, name)
                self.assertTrue(summary.warnings, name)
                self.assertEqual(read_doc(self.root, "candidates.json")["candidates"], [])

    def test_tag_version_and_market_consistency(self) -> None:
        cases = [
            ("tag_mismatch", dict(tag="v2.0.0")),
            ("market_version_mismatch", dict(market_overrides={"version": "2.0.0"})),
            ("market_id_mismatch", dict(market_overrides={"id": "other"})),
            ("market_deps_mismatch", dict(market_overrides={"dependencies": ["dep_a"]})),
            ("market_api_mismatch", dict(market_overrides={"api_version": 2})),
            ("market_min_game_mismatch", dict(
                zip_entries={
                    "mod.json": json.dumps(mod_doc(min_game="0.1.42")).encode(),
                    "main.gd": b"extends RefCounted\n",
                },
                market_overrides={"min_game": "0.1.43"},
            )),
        ]
        for name, kwargs in cases:
            with self.subTest(name=name):
                client = FakeClient()
                add_release(client, "alice/demo", **kwargs)
                summary = self.run_update(client)
                self.assertEqual(summary.candidate_count, 0, name)
                self.assertTrue(summary.warnings, name)


def add_extra_zip(client: FakeClient, repo: str) -> None:
    release = client.releases[repo]
    assets = client.assets[(repo, release["id"])]
    assets.append({
        "name": "extra.zip", "size": 1, "digest": "sha256:" + "0" * 64,
        "browser_download_url": f"https://github.com/{repo}/releases/download/{release['tag_name']}/extra.zip",
        "download_count": 0, "id": 9,
    })


class ApprovalWorkflowTests(RegistryTestBase):
    def test_unreviewed_new_version_keeps_approved_index(self) -> None:
        client = FakeClient()
        v1 = add_release(client, "alice/demo", version="1.0.0", downloads=7)
        self.approve(approval("alice/demo", "demo", "1.0.0", v1["sha"]))
        self.run_update(client)
        self.assertEqual(read_doc(self.root, "index.json")["mods"][0]["version"], "1.0.0")

        # 作者发布 v2 但未审核：index 保留 v1，candidates 出现 v2
        v2 = add_release(client, "alice/demo", version="2.0.0", downloads=99)
        self.run_update(client)
        index = read_doc(self.root, "index.json")["mods"]
        self.assertEqual(len(index), 1)
        self.assertEqual(index[0]["version"], "1.0.0")
        self.assertEqual(index[0]["sha256"], v1["sha"])
        self.assertEqual(index[0]["downloads"], 7)
        candidates = read_doc(self.root, "candidates.json")["candidates"]
        self.assertEqual([(c["version"], c["sha256"]) for c in candidates], [("2.0.0", v2["sha"])])

        # 审核 v2 后同步到 index，candidates 清空
        self.approve(
            approval("alice/demo", "demo", "1.0.0", v1["sha"]),
            approval("alice/demo", "demo", "2.0.0", v2["sha"]),
        )
        self.run_update(client)
        index = read_doc(self.root, "index.json")["mods"]
        self.assertEqual([(i["version"], i["downloads"]) for i in index], [("2.0.0", 99)])
        self.assertEqual(index[0]["review"]["version"], "2.0.0")
        self.assertEqual(read_doc(self.root, "candidates.json")["candidates"], [])

    def test_approval_uses_cached_candidate_when_latest_moved(self) -> None:
        client = FakeClient()
        v1 = add_release(client, "alice/demo", version="1.0.0")
        self.run_update(client)
        self.assertEqual(read_doc(self.root, "candidates.json")["candidates"][0]["version"], "1.0.0")
        self.approve(approval("alice/demo", "demo", "1.0.0", v1["sha"]))
        v2 = add_release(client, "alice/demo", version="2.0.0")
        self.run_update(client)
        index = read_doc(self.root, "index.json")["mods"]
        self.assertEqual([(i["version"], i["sha256"]) for i in index], [("1.0.0", v1["sha"])])
        candidates = read_doc(self.root, "candidates.json")["candidates"]
        self.assertEqual([(c["version"], c["sha256"]) for c in candidates], [("2.0.0", v2["sha"])])

    def test_revoked_approval_removes_index_and_is_not_candidate(self) -> None:
        client = FakeClient()
        info = add_release(client, "alice/demo")
        self.approve(approval("alice/demo", "demo", "1.0.0", info["sha"]))
        self.run_update(client)
        self.assertEqual(len(read_doc(self.root, "index.json")["mods"]), 1)
        self.approve(approval("alice/demo", "demo", "1.0.0", info["sha"], revoked=True))
        self.run_update(client)
        self.assertEqual(read_doc(self.root, "index.json")["mods"], [])
        self.assertEqual(read_doc(self.root, "candidates.json")["candidates"], [])
        # 之后每轮仍不会重新进入候选
        self.run_update(client)
        self.assertEqual(read_doc(self.root, "candidates.json")["candidates"], [])

    def test_older_approved_entry_remains_history(self) -> None:
        client = FakeClient()
        v1 = add_release(client, "alice/demo", version="1.0.0")
        self.approve(approval("alice/demo", "demo", "1.0.0", v1["sha"]))
        self.run_update(client)
        v2 = add_release(client, "alice/demo", version="1.1.0")
        self.approve(
            approval("alice/demo", "demo", "1.0.0", v1["sha"]),
            approval("alice/demo", "demo", "1.1.0", v2["sha"]),
        )
        self.run_update(client)
        self.assertEqual(read_doc(self.root, "index.json")["mods"][0]["version"], "1.1.0")

    def test_repo_lock_blocks_candidate_from_other_repo(self) -> None:
        client = FakeClient()
        v1 = add_release(client, "alice/demo", mod_id="demo")
        self.approve(approval("alice/demo", "demo", "1.0.0", v1["sha"]))
        self.run_update(client)
        v_other = add_release(
            client, "bob/demo", mod_id="demo", downloads=50,
            mod_overrides={"description": "另一个仓库的同名模组"},
        )
        summary = self.run_update(client)
        index = read_doc(self.root, "index.json")["mods"]
        self.assertEqual([(i["repo"], i["sha256"]) for i in index], [("alice/demo", v1["sha"])])
        candidates = read_doc(self.root, "candidates.json")["candidates"]
        self.assertEqual(candidates, [])
        self.assertTrue(any("锁定" in w for w in summary.warnings))
        self.assertTrue(v_other)

    def test_approval_status_change_updates_review(self) -> None:
        client = FakeClient()
        info = add_release(client, "alice/demo")
        self.approve(approval("alice/demo", "demo", "1.0.0", info["sha"], status="reviewed"))
        self.run_update(client)
        self.assertEqual(read_doc(self.root, "index.json")["mods"][0]["review"]["status"], "reviewed")
        self.approve(approval("alice/demo", "demo", "1.0.0", info["sha"], status="official"))
        self.run_update(client)
        self.assertEqual(read_doc(self.root, "index.json")["mods"][0]["review"]["status"], "official")

    def test_download_count_refresh_and_idempotent_write(self) -> None:
        client = FakeClient()
        info = add_release(client, "alice/demo", downloads=3)
        self.approve(approval("alice/demo", "demo", "1.0.0", info["sha"]))
        self.run_update(client)
        self.assertEqual(read_doc(self.root, "index.json")["mods"][0]["downloads"], 3)
        # 同样输入第二次运行不产生文件变更
        summary = self.run_update(client)
        self.assertEqual(summary.changed_files, [])
        # GitHub 下载量增加后刷新
        add_release(client, "alice/demo", downloads=42)
        self.run_update(client)
        self.assertEqual(read_doc(self.root, "index.json")["mods"][0]["downloads"], 42)


class FailureAndLimitTests(RegistryTestBase):
    def test_repo_failure_preserves_previous_index_and_candidates(self) -> None:
        client = FakeClient()
        info = add_release(client, "alice/demo")
        self.approve(approval("alice/demo", "demo", "1.0.0", info["sha"]))
        self.run_update(client)
        add_release(client, "bob/other")
        client.errors[("release", "alice/demo")] = reg.GitHubError("boom")
        summary = self.run_update(client)
        index = read_doc(self.root, "index.json")["mods"]
        self.assertEqual([(i["id"], i["sha256"]) for i in index], [("demo", info["sha"])])
        candidates = read_doc(self.root, "candidates.json")["candidates"]
        self.assertEqual([c["id"] for c in candidates], ["other"])
        self.assertTrue(summary.warnings)

    def test_corrupt_local_index_aborts_without_overwrite(self) -> None:
        raw = b'{broken json'
        (self.root / "index.json").write_bytes(raw)
        client = FakeClient()
        add_release(client, "alice/demo")
        with self.assertRaises(reg.ConfigError):
            self.run_update(client)
        self.assertEqual((self.root / "index.json").read_bytes(), raw)
        self.assertEqual(client.calls["search"], 0)

    def test_corrupt_approvals_aborts_without_overwrite(self) -> None:
        write_doc(self.root, "approvals.json", {"schema": 1, "approvals": "bad"})
        client = FakeClient()
        add_release(client, "alice/demo")
        before = (self.root / "candidates.json").read_text(encoding="utf-8")
        with self.assertRaises(reg.ConfigError):
            self.run_update(client)
        self.assertEqual((self.root / "candidates.json").read_text(encoding="utf-8"), before)
        self.assertEqual(client.calls["search"], 0)

    def test_rate_limit_during_search_preserves_data(self) -> None:
        client = FakeClient()
        info = add_release(client, "alice/demo")
        self.approve(approval("alice/demo", "demo", "1.0.0", info["sha"]))
        self.run_update(client)
        before = {
            "index": read_doc(self.root, "index.json"),
            "candidates": read_doc(self.root, "candidates.json"),
        }
        client.search_error = reg.RateLimitedError("API rate limit exceeded")
        summary = self.run_update(client)
        self.assertTrue(summary.rate_limited)
        self.assertFalse(summary.search_complete)
        self.assertEqual(read_doc(self.root, "index.json"), before["index"])
        self.assertEqual(read_doc(self.root, "candidates.json"), before["candidates"])
        self.assertEqual(client.calls["release"], 1)  # 本轮不再请求后续接口

    def test_rate_limit_during_processing_preserves_remaining(self) -> None:
        client = FakeClient()
        a = add_release(client, "alice/aaa")
        self.run_update(client)
        self.approve(approval("alice/aaa", "aaa", "1.0.0", a["sha"]))
        self.run_update(client)
        b = add_release(client, "bob/bbb")
        self.approve(
            approval("alice/aaa", "aaa", "1.0.0", a["sha"]),
            approval("bob/bbb", "bbb", "1.0.0", b["sha"]),
        )
        client.errors[("release", "bob/bbb")] = reg.RateLimitedError("rate limited")
        summary = self.run_update(client)
        self.assertTrue(summary.rate_limited)
        index = read_doc(self.root, "index.json")["mods"]
        self.assertEqual([i["id"] for i in index], ["aaa"])
        self.assertTrue(any("bob/bbb" in w for w in summary.warnings))

    def test_dry_run_reports_changes_without_writing(self) -> None:
        client = FakeClient()
        add_release(client, "alice/demo")
        before = (self.root / "candidates.json").read_text(encoding="utf-8")
        summary = self.run_update(client, write=False)
        self.assertEqual(summary.changed_files, ["candidates.json"])
        self.assertEqual((self.root / "candidates.json").read_text(encoding="utf-8"), before)

    def test_no_release_skips_repo_cleanly(self) -> None:
        client = FakeClient()
        client.repos.append({"full_name": "alice/empty", "private": False, "visibility": "public"})
        client.releases["alice/empty"] = None
        summary = self.run_update(client)
        self.assertEqual(summary.candidate_count, 0)
        self.assertEqual(summary.warnings, [])
        self.assertTrue(summary.search_complete)

    def test_private_repo_and_incomplete_search(self) -> None:
        client = FakeClient()
        add_release(client, "alice/demo")
        client.repos.append({"full_name": "alice/secret", "private": True, "visibility": "private"})
        client.search_incomplete = True
        summary = self.run_update(client)
        self.assertEqual(summary.discovered_repos, 1)
        self.assertFalse(summary.search_complete)
        self.assertEqual(read_doc(self.root, "candidates.json")["candidates"][0]["repo"], "alice/demo")


class ApprovalValidationTests(RegistryTestBase):
    def load(self, doc) -> tuple[list, dict]:
        return reg.load_approvals_document(doc)

    def test_defaults_and_valid_history(self) -> None:
        approvals, locks = self.load({
            "schema": 1,
            "approvals": [
                {"id": "demo", "repo": "Alice/demo", "version": "v1.0.0", "sha256": "a" * 64},
                {"id": "demo", "repo": "alice/demo", "version": "1.0.0", "sha256": "b" * 64, "revoked": True},
                {"id": "demo", "repo": "alice/demo", "version": "1.1.0", "sha256": "c" * 64, "status": "official"},
            ],
        })
        self.assertEqual(len(approvals), 3)
        self.assertEqual(approvals[0].status, "reviewed")
        self.assertEqual(approvals[0].version, "1.0.0")
        self.assertEqual(locks["demo"], "alice/demo")
        selected = reg.select_active_approvals(approvals)
        self.assertEqual(selected["demo"].version, "1.1.0")

    def test_invalid_approvals_documents(self) -> None:
        good = {"id": "demo", "repo": "alice/demo", "version": "1.0.0", "sha256": "a" * 64}
        cases = [
            {"schema": 2, "approvals": []},
            {"schema": True, "approvals": []},
            {"schema": 1, "approvals": {}, "extra": 1},
            {"schema": 1, "approvals": [dict(good, id="base")]},
            {"schema": 1, "approvals": [dict(good, repo="bad")]},
            {"schema": 1, "approvals": [dict(good, version="1.0")]},
            {"schema": 1, "approvals": [dict(good, sha256="A" * 64)]},
            {"schema": 1, "approvals": [dict(good, status="unreviewed")]},
            {"schema": 1, "approvals": [dict(good, revoked="no")]},
            {"schema": 1, "approvals": [dict(good, note="x" * 501)]},
            {"schema": 1, "approvals": [dict(good, unknown=1)]},
            {"schema": 1, "approvals": [good, good]},
            {"schema": 1, "approvals": [good, dict(good, repo="bob/demo")]},
            {"schema": 1, "approvals": [
                good,
                dict(good, sha256="b" * 64),
            ]},
        ]
        for doc in cases:
            with self.subTest(doc=doc):
                with self.assertRaises(reg.ConfigError):
                    self.load(doc)

    def test_item_validation_rejects_bad_fields(self) -> None:
        base = {
            "id": "demo", "name": "演示", "version": "1.0.0", "author": "作者",
            "description": "简介", "category": "内容", "repo": "alice/demo",
            "url": "https://github.com/alice/demo/releases/download/v1.0.0/demo.zip",
            "sha256": "a" * 64, "downloads": 1, "dependencies": [],
            "min_game": "", "max_game": "", "api_version": 1,
        }
        item = reg.validate_item_base(base)
        self.assertEqual(item["id"], "demo")
        with self.assertRaises(reg.RegistryError):
            reg.validate_item_base(dict(base, cover=""))
        with self.assertRaises(reg.RegistryError):
            reg.validate_item_base(dict(base, sha256="A" * 64))
        with self.assertRaises(reg.RegistryError):
            reg.validate_item_base(dict(base, dependencies=["demo"]))
        with self.assertRaises(reg.RegistryError):
            reg.validate_item_base(dict(base, min_game="2.0.0", max_game="1.0.0"))
        with self.assertRaises(reg.RegistryError):
            reg.validate_item_base(dict(base, api_version=True))
        with self.assertRaises(reg.RegistryError):
            reg.validate_item_base(dict(base, url="https://github.com/alice/demo/releases/download/v2.0.0/demo.zip"))
        with self.assertRaises(reg.RegistryError):
            reg.validate_item_base(dict(base, unknown=1))
        with self.assertRaises(reg.RegistryError):
            reg.validate_item_base(dict(base, review={"status": "reviewed", "id": "demo",
                                                       "version": "1.0.0", "sha256": "b" * 64}),
                                    allow_review=True, require_review=True)
        with self.assertRaises(reg.RegistryError):
            reg.validate_item_base(dict(base, review={}), allow_review=True, require_review=True)


def make_response(status: int, body: bytes, headers: dict | None = None, url: str = "") -> reg.Response:
    return reg.Response(status, headers or {}, body, url)


class GitHubClientTests(unittest.TestCase):
    def test_search_pagination_and_auth_header(self) -> None:
        calls: list[tuple[str, dict, int]] = []

        def request_fn(method, url, headers, timeout, max_bytes):
            parsed = urllib.parse.urlsplit(url)
            query = urllib.parse.parse_qs(parsed.query)
            calls.append((url, query, len(headers)))
            self.assertEqual(method, "GET")
            self.assertEqual(headers.get("Authorization"), "Bearer tok")
            page = int(query["page"][0])
            self.assertEqual(query["per_page"][0], "100")
            self.assertEqual(query["q"][0], "topic:pixel-manor-mod")
            items = [
                {"full_name": f"owner/repo{index}", "private": False}
                for index in range(100 if page == 1 else 1)
            ]
            body = json.dumps({"items": items, "incomplete_results": False}).encode()
            return make_response(200, body, {"X-RateLimit-Remaining": "50"})

        client = reg.GitHubClient(token="tok", request_fn=request_fn)
        repos = list(client.iter_topic_repos())
        self.assertEqual(len(repos), 101)
        self.assertEqual(len(calls), 2)
        self.assertFalse(client.rate_limited)
        self.assertFalse(client.search_incomplete)

    def test_search_stops_on_short_page_and_flags_incomplete(self) -> None:
        calls = []

        def request_fn(method, url, headers, timeout, max_bytes):
            calls.append(url)
            body = json.dumps({"items": [{"full_name": "a/b"}], "incomplete_results": True}).encode()
            return make_response(200, body, {"X-RateLimit-Remaining": "5"})

        client = reg.GitHubClient(request_fn=request_fn)
        items = list(client.iter_topic_repos())
        self.assertEqual(len(items), 1)
        self.assertEqual(len(calls), 1)
        self.assertTrue(client.search_incomplete)

    def test_release_and_assets_pagination_and_404(self) -> None:
        requests: list[str] = []

        def request_fn(method, url, headers, timeout, max_bytes):
            requests.append(url)
            if "/repos/missing/releases/latest" in url:
                return make_response(404, b'{"message":"Not Found"}')
            if url.endswith("/releases/latest"):
                return make_response(200, json.dumps({"id": 77, "tag_name": "v1.0.0"}).encode())
            if "/releases/77/assets" in url:
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
                page = int(query["page"][0])
                data = [{"name": f"a{page}_{i}"} for i in range(100 if page == 1 else 1)]
                return make_response(200, json.dumps(data).encode())
            raise AssertionError(url)

        client = reg.GitHubClient(request_fn=request_fn)
        release = client.latest_release("alice/demo")
        self.assertEqual(release["id"], 77)
        assets = client.list_release_assets("alice/demo", 77)
        self.assertEqual(len(assets), 101)
        self.assertEqual(len([u for u in requests if "assets" in u]), 2)
        self.assertIsNone(client.latest_release("missing"))

    def test_rate_limit_and_http_errors(self) -> None:
        calls = []

        def request_fn(method, url, headers, timeout, max_bytes):
            calls.append(url)
            return make_response(403, b'{"message":"API rate limit exceeded"}',
                                 {"X-RateLimit-Remaining": "0"})

        client = reg.GitHubClient(request_fn=request_fn)
        with self.assertRaises(reg.RateLimitedError):
            list(client.iter_topic_repos())
        self.assertTrue(client.rate_limited)
        with self.assertRaises(reg.RateLimitedError):
            client.latest_release("alice/demo")
        self.assertEqual(len(calls), 1)

        def request_fn_429(method, url, headers, timeout, max_bytes):
            return make_response(429, b"secondary rate limit", {"Retry-After": "60"})

        client = reg.GitHubClient(request_fn=request_fn_429)
        with self.assertRaises(reg.RateLimitedError):
            client.latest_release("alice/demo")

        def request_fn_403_plain(method, url, headers, timeout, max_bytes):
            return make_response(403, b'{"message":"Repository access blocked"}')

        client = reg.GitHubClient(request_fn=request_fn_403_plain)
        with self.assertRaises(reg.GitHubError) as ctx:
            client.latest_release("alice/demo")
        self.assertNotIsInstance(ctx.exception, reg.RateLimitedError)

    def test_download_cap_and_https_only(self) -> None:
        def request_fn(method, url, headers, timeout, max_bytes):
            return make_response(200, b"x" * 20, {}, url)

        client = reg.GitHubClient(request_fn=request_fn)
        self.assertEqual(
            client.download_asset("https://github.com/a/b/releases/download/v1.0.0/a.zip", 20),
            b"x" * 20,
        )
        with self.assertRaises(reg.RegistryError):
            client.download_asset("https://github.com/a/b/releases/download/v1.0.0/a.zip", 10)
        with self.assertRaises(reg.RegistryError):
            client.download_asset("http://github.com/a/b/a.zip", 10)

    def test_successful_last_quota_response_is_processed(self) -> None:
        def request_fn(method, url, headers, timeout, max_bytes):
            if "/releases/latest" in url:
                return make_response(
                    200, json.dumps({"id": 5, "tag_name": "v1.0.0"}).encode(),
                    {"X-RateLimit-Remaining": "0"},
                )
            return make_response(200, b"data", {"X-RateLimit-Remaining": "0"}, url)

        client = reg.GitHubClient(request_fn=request_fn)
        release = client.latest_release("alice/demo")
        self.assertEqual(release["id"], 5)
        self.assertTrue(client.rate_limited)
        # 已取得的成功响应不丢弃；下一次 API 调用被限流拦截
        with self.assertRaises(reg.RateLimitedError):
            client.list_release_assets("alice/demo", 5)
        # 资产下载地址不消耗 API 配额，剩余为 0 时仍可下载
        self.assertEqual(
            client.download_asset("https://github.com/a/b/releases/download/v1.0.0/a.zip", 10),
            b"data",
        )


if __name__ == "__main__":
    unittest.main()
