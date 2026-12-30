"""Review untrusted Git blobs as data. Never import, execute or extract mod code."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import zipfile

import market_registry as r


def require(test, message):
    if not test:
        raise r.RegistryError(message)


def git(*args):
    return subprocess.check_output(["git", *args])


def read_submission(base, head):
    """One PR may add exactly one version directory, with regular files only."""
    changes = git("diff", "--no-renames", "--name-status", "-z", base, head).split(b"\0")[:-1]
    require(0 < len(changes) <= 2 * (r.MAX_ENTRIES + 3), "Empty or oversized PR")
    prefix = None
    for op, path in zip(changes[::2], changes[1::2]):
        parts = path.decode("utf8").split("/")
        require(op == b"A" and len(parts) >= 4 and parts[0] == "submissions", "Only add submission files")
        mod_id = r.validate_id(parts[1])
        version = r.validate_version(parts[2])
        current = f"submissions/{mod_id}/{version}/"
        require(prefix in (None, current) and path.startswith(current.encode()), "One ID and version per PR")
        prefix = current
    require(not git("ls-tree", "-r", base, "--", prefix), "Version already exists")
    files = {}
    total = 0
    for line in git("ls-tree", "-rlz", head, "--", prefix).split(b"\0")[:-1]:
        attrs, path = line.split(b"\t", 1)
        mode, kind, oid, size = attrs.split()
        require(mode == b"100644" and kind == b"blob", "Links and executable files are forbidden")
        rel = path.decode("utf8")[len(prefix):]
        require(r.is_safe_rel_path(rel) and all(not p.startswith(".") for p in rel.split("/")), "Unsafe path")
        require(rel.startswith("mod/") or rel in {"publisher.json", "market.json", "cover.png"}, "Unexpected file")
        total += int(size)
        require(total <= r.MAX_UNCOMPRESSED_BYTES + 5 * 1024**2, "Submission too large")
        files[rel] = git("cat-file", "blob", oid.decode())
    return mod_id, version, files


def build(mod_id, version, files, login):
    def document(name):
        return r.parse_json_bytes(files.get(name, b""), name, r.MAX_MANIFEST_BYTES)

    require(document("publisher.json") == {"github": login}, "Publisher must match PR author")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", allowZip64=False) as z:
        for name in sorted(files):
            if name.startswith("mod/"):
                info = zipfile.ZipInfo(name[4:], (2020, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                z.writestr(info, files[name], compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
    data = buf.getvalue()
    archive = r.inspect_zip_archive(data)
    manifest = r.validate_mod_manifest(document("mod/mod.json"), archive["files"])
    require((manifest["id"], manifest["version"]) == (mod_id, version), "Directory/manifest mismatch")
    meta = r.validate_market_metadata(document("market.json"), manifest)
    require("cover" not in meta, "Only local cover.png allowed")
    assets = {f"{mod_id}-{version}.zip": data, "market.json": files["market.json"]}
    if "cover.png" in files:
        png = files["cover.png"]
        require(33 <= len(png) <= 4 * 1024**2 and png[:16] == b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
                and all(0 < d <= 1024 for d in struct.unpack(">II", png[16:24])), "Invalid cover")
        assets["cover.png"] = png
    assets["SHA256SUMS.txt"] = "".join(f"{digest(b)}  {n}\n" for n, b in assets.items()).encode()
    return meta, assets


def digest(data):
    return hashlib.sha256(data).hexdigest()


def gh_json(endpoint):
    return json.loads(subprocess.check_output(["gh", "api", endpoint]))


def release(repo, tag, assets, head):
    """Resuming after an interrupted index write may reuse only identical assets."""
    if not git("tag", "--list", tag).strip():
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            for name, data in assets.items():
                path = Path(folder) / name
                path.write_bytes(data)
                paths.append(str(path))
            subprocess.run(["gh", "release", "create", tag, "--repo", repo, "--target", head,
                            "--latest=false", "--title", tag, "--notes", "Reviewed Pixel Manor mod", *paths], check=True)
    return gh_json(f"repos/{repo}/releases/tags/{tag}")


def register(repo, head, login, submission, approvals, index, upload=None):
    mod_id, version, files = submission
    meta, assets = build(mod_id, version, files, login)
    rows, locks = r.load_approvals_document(approvals)
    old = r.load_index_document(index, require_review=True)
    if mod_id in locks:
        require(locks[mod_id] == r.repo_key(repo), "ID already reserved by another repository")
        previous = [a for a in rows if a.id == mod_id]
        require(all(a.note.lower() == "github:" + login.lower() for a in previous), "ID belongs to another publisher")
        require(all(r.version_key(a.version) < r.version_key(version) for a in previous), "Version must increase")
    tag = f"{mod_id}-v{version}"
    name = f"{mod_id}-{version}.zip"
    sha = digest(assets[name])
    print(f"Review: {mod_id} {version} @{login} SHA256 {sha}")
    approval = dict(id=mod_id, version=version, repo=repo, sha256=sha, status="reviewed",
                    revoked=False, note="github:" + login)
    updated = {"schema": 1, "approvals": approvals["approvals"] + [approval]}
    checked, _ = r.load_approvals_document(updated)
    url = f"https://github.com/{repo}/releases/download/{tag}/"
    base = dict(meta, repo=repo, url=url + name, sha256=sha, downloads=0)
    if "cover.png" in assets:
        base["cover"] = url + "cover.png"
    item = r.make_index_item(base, checked[-1])
    if upload:
        live = upload(repo, tag, assets, head)
        actual = {a["name"]: a for a in live["assets"]}
        require(not live["draft"] and not live["prerelease"] and live["tag_name"] == tag
                and len(actual) == len(assets) == len(live["assets"]), "Unexpected Release")
        for filename, data in assets.items():
            require(filename in actual and actual[filename]["digest"] == "sha256:" + digest(data)
                    and actual[filename]["browser_download_url"] == url + filename, "Release asset mismatch")
        item["downloads"] = actual[name]["download_count"]
    mods = [x for x in old if x["id"] != mod_id] + [item]
    new_index = {"schema": 1, "mods": sorted(mods, key=lambda x: x["id"])}
    r.load_index_document(new_index, require_review=True)
    return updated, new_index


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--author")
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    repo = r.validate_repo(os.environ["GITHUB_REPOSITORY"])
    submission = read_submission(args.base, args.head)
    author = args.author
    if args.publish:
        prs = gh_json(f"repos/{repo}/commits/{args.head}/pulls")
        matches = [p for p in prs if p["merged_at"] and p["base"]["ref"] == "main"
                   and p["base"]["repo"]["full_name"] == repo and p["merge_commit_sha"] == args.head]
        require(len(matches) == 1, "Only publish a merged submission PR")
        author = matches[0]["user"]["login"]
    require(bool(author), "Missing PR author")
    paths = [Path("approvals.json"), Path("index.json")]
    updated = register(repo, args.head, author, submission, *(json.loads(p.read_bytes()) for p in paths),
                       upload=release if args.publish else None)
    if args.publish:
        for path, contents in zip(paths, updated):
            path.write_text(json.dumps(contents, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()
