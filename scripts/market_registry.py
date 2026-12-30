"""《像素庄园》官方模组市场索引维护核心（仅 Python 标准库）。

协议与游戏内 ``scripts/mods/market/market_protocol.gd``、``catalog.gd``、
``archive.gd`` 对齐：只做静态校验与 GitHub API 读取，不执行、不加载任何外来代码，
也不落盘解压任何模组内容。

所有公开函数失败时抛出 :class:`RegistryError`（配置错误为 :class:`ConfigError`）。
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

# --- 协议常量（与客户端协议一致） -------------------------------------------------
SCHEMA_VERSION = 1
API_VERSION = 1
TOPIC = "pixel-manor-mod"
INDEX_FILE = "index.json"
APPROVALS_FILE = "approvals.json"
CANDIDATES_FILE = "candidates.json"

API_BASE = "https://api.github.com"
USER_AGENT = "pixel-manor-market-registry/1"
HTTP_TIMEOUT_SEC = 40.0
MAX_API_JSON_BYTES = 8 * 1024 * 1024
SEARCH_PER_PAGE = 100
SEARCH_MAX_PAGES = 10
ASSET_PER_PAGE = 100
ASSET_MAX_PAGES = 20

RESERVED_IDS = frozenset({"base", "core", "system", "engine"})
RE_ID = re.compile(r"^[a-z0-9_]{1,48}$")
RE_VERSION_BODY = re.compile(r"^\d{1,9}\.\d{1,9}\.\d{1,9}$")
RE_SHA256 = re.compile(r"^[0-9a-f]{64}$")
RE_DIGEST = re.compile(r"^sha256:([0-9a-f]{64})$")

MAX_ITEM_TEXT = 4096
MAX_NAME = 200
MAX_AUTHOR = 200
MAX_CATEGORY = 64
MAX_DESCRIPTION = 4096
MAX_URL = 2048
MAX_DEPS = 128
MAX_MODS = 4096
MAX_NOTE = 500

# ZIP 静态校验上限（与 archive.gd / market_protocol.gd 对齐）
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 128 * 1024 * 1024
MAX_ENTRIES = 4096
MAX_ENTRY_NAME_LENGTH = 1024
MAX_EXTRA_LENGTH = 4096
MAX_COMPRESSION_RATIO = 200
MAX_MANIFEST_BYTES = 65536
FLAG_ENCRYPTED_MASK = 0x2041
FLAG_FORBIDDEN_MASK = 0xF7E1

FORBIDDEN_EXTENSIONS = frozenset({
    "exe", "com", "bat", "cmd", "pif", "scr", "msi", "msp", "mst", "dll", "sys",
    "drv", "ocx", "cpl", "lnk", "url", "reg", "inf", "vbs", "vbe", "js", "jse",
    "wsf", "wsh", "wsc", "msc", "hta", "ps1", "psm1", "psd1", "jar", "apk", "dex",
    "class", "so", "dylib", "elf", "dmg", "pkg", "app", "deb", "rpm", "sh", "bash",
    "zsh", "fish", "command", "iso", "img", "vhd", "vhdx", "cab", "msu",
})

MARKET_REQUIRED_KEYS = (
    "id", "name", "version", "description", "author", "category",
    "dependencies", "api_version", "min_game", "max_game",
)
MARKET_OPTIONAL_KEYS = ("cover",)
MARKET_FORBIDDEN_KEYS = ("repo", "url", "sha256", "downloads", "review")
ITEM_REQUIRED_KEYS = (
    "id", "name", "version", "author", "description", "category", "repo", "url",
    "sha256", "downloads", "dependencies", "min_game", "max_game", "api_version",
)
ITEM_OPTIONAL_KEYS = ("cover",)
APPROVAL_KEYS = ("id", "repo", "version", "sha256", "status", "revoked", "note")
REVIEW_KEYS = ("status", "id", "version", "sha256")
REVIEW_STATUSES = frozenset({"official", "reviewed"})


class RegistryError(Exception):
    """可读的校验 / 网络 / 数据错误。"""


class ConfigError(RegistryError):
    """本地登记文件（approvals/index/candidates）非法；不得写回覆盖。"""


class RateLimitedError(RegistryError):
    """GitHub API 限流。"""


class GitHubError(RegistryError):
    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


class NotFoundError(GitHubError):
    def __init__(self, message: str) -> None:
        super().__init__(message, status=404)


@dataclass(frozen=True)
class Limits:
    max_archive_bytes: int = MAX_ARCHIVE_BYTES
    max_uncompressed_bytes: int = MAX_UNCOMPRESSED_BYTES
    max_entry_bytes: int = 64 * 1024 * 1024
    max_entries: int = MAX_ENTRIES
    max_entry_name_length: int = MAX_ENTRY_NAME_LENGTH
    max_extra_length: int = MAX_EXTRA_LENGTH
    max_compression_ratio: int = MAX_COMPRESSION_RATIO
    max_manifest_bytes: int = MAX_MANIFEST_BYTES


DEFAULT_LIMITS = Limits()


# --- 基础校验 ---------------------------------------------------------------------
def _fail(message: str) -> RegistryError:
    return RegistryError(message)


def _is_int(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return math.isfinite(value) and value.is_integer() and abs(value) <= 9007199254740992.0
    return False


def _to_int(value: Any, field_name: str) -> int:
    if not _is_int(value):
        raise RegistryError(f"{field_name} 必须是整数")
    return int(value)


def _require_str(value: Any, field_name: str, max_len: int) -> str:
    if not isinstance(value, str):
        raise RegistryError(f"{field_name} 必须是字符串")
    if len(value) > max_len:
        raise RegistryError(f"{field_name} 过长（上限 {max_len} 字符）")
    return value


def _required(raw: dict, key: str, label: str) -> Any:
    if key not in raw or raw[key] is None:
        raise RegistryError(f"{label} 缺少必填字段 {key}")
    return raw[key]


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def _clean_line(value: Any, field_name: str, max_len: int) -> str:
    text = _require_str(value, field_name, max_len).strip()
    if not text:
        raise RegistryError(f"{field_name} 不能为空")
    if _has_control_chars(text):
        raise RegistryError(f"{field_name} 含控制字符")
    return text


def _clean_description(value: Any, field_name: str = "description") -> str:
    text = _require_str(value, field_name, MAX_DESCRIPTION).strip()
    if not text:
        raise RegistryError(f"{field_name} 不能为空")
    return text


def validate_version(value: Any, field_name: str = "version", allow_empty: bool = False) -> str:
    """校验 x.y.z（可带 v 前缀）并返回去掉 v 前缀的规范形式。"""
    if not isinstance(value, str):
        raise RegistryError(f"{field_name} 必须是字符串")
    if allow_empty and value == "":
        return ""
    if value == "" or len(value) > 32:
        raise RegistryError(f"{field_name} 必须为 x.y.z（可有 v 前缀）")
    body = value[1:] if value.startswith("v") else value
    if not RE_VERSION_BODY.fullmatch(body):
        raise RegistryError(f"{field_name} 必须为 x.y.z（可有 v 前缀）：{value}")
    return body


def is_valid_version(value: Any) -> bool:
    try:
        validate_version(value)
        return True
    except RegistryError:
        return False


def version_key(version: str) -> tuple[int, int, int]:
    parts = version.split(".")
    return int(parts[0]), int(parts[1]), int(parts[2])


def _compare_versions(a: str, b: str) -> int:
    ka, kb = version_key(a), version_key(b)
    return (ka > kb) - (ka < kb)


def validate_id(value: Any, field_name: str = "id") -> str:
    if not isinstance(value, str) or not RE_ID.fullmatch(value):
        raise RegistryError(f"{field_name} 格式非法：{value!r}（须匹配 ^[a-z0-9_]{{1,48}}$）")
    if value in RESERVED_IDS:
        raise RegistryError(f"{field_name} 不能使用保留 id：{value}")
    return value


def validate_repo(value: Any, field_name: str = "repo") -> str:
    """严格校验 GitHub owner/name（与 catalog.gd 的 rep/slug 规则一致）。"""
    if not isinstance(value, str) or not value or len(value) > 140:
        raise RegistryError(f"{field_name} 必须为 GitHub owner/name")
    for ch in value:
        if ord(ch) <= 32 or ord(ch) == 127 or ch in '\\"\'<>`':
            raise RegistryError(f"{field_name} 含非法字符")
    if "://" in value or value.startswith("/") or value.endswith("/"):
        raise RegistryError(f"{field_name} 必须为 GitHub owner/name")
    if "?" in value or "#" in value:
        raise RegistryError(f"{field_name} 不能包含查询串或片段")
    parts = value.split("/")
    if len(parts) != 2:
        raise RegistryError(f"{field_name} 必须为 GitHub owner/name")
    owner, name = parts
    if not (1 <= len(owner) <= 39) or owner.startswith("-") or owner.endswith("-"):
        raise RegistryError(f"{field_name} 的 owner 非法")
    if any(not (ch.isascii() and (ch.isalnum() or ch == "-")) for ch in owner):
        raise RegistryError(f"{field_name} 的 owner 非法")
    if not (1 <= len(name) <= 100) or name in (".", "..") or name.startswith(".") or name.endswith("."):
        raise RegistryError(f"{field_name} 的仓库名非法")
    if ".." in name:
        raise RegistryError(f"{field_name} 的仓库名非法")
    if any(not (ch.isascii() and (ch.isalnum() or ch in "-_.")) for ch in name):
        raise RegistryError(f"{field_name} 的仓库名非法")
    return value


def repo_key(repo: str) -> str:
    return repo.casefold()


def validate_sha256(value: Any, field_name: str = "sha256") -> str:
    if not isinstance(value, str) or not RE_SHA256.fullmatch(value):
        raise RegistryError(f"{field_name} 必须是 64 位小写十六进制")
    return value


def validate_dependencies(value: Any, owner_id: str, field_name: str = "dependencies") -> list[str]:
    if not isinstance(value, list):
        raise RegistryError(f"{field_name} 必须是字符串数组")
    if len(value) > MAX_DEPS:
        raise RegistryError(f"{field_name} 条目过多（上限 {MAX_DEPS}）")
    out: list[str] = []
    seen: set[str] = set()
    for index, raw in enumerate(value):
        if not isinstance(raw, str):
            raise RegistryError(f"{field_name}[{index}] 必须是字符串")
        dep = validate_id(raw, f"{field_name}[{index}]")
        if dep == owner_id:
            raise RegistryError(f"{field_name} 不能包含自身")
        if dep in seen:
            raise RegistryError(f"{field_name} 含重复 id：{dep}")
        seen.add(dep)
        out.append(dep)
    return out


def _validate_game_range(min_game: Any, max_game: Any, label: str) -> tuple[str, str]:
    if not isinstance(min_game, str) or not isinstance(max_game, str):
        raise RegistryError(f"{label} 的 min_game/max_game 必须是字符串")
    min_norm = validate_version(min_game, f"{label}.min_game", allow_empty=True) if min_game else ""
    max_norm = validate_version(max_game, f"{label}.max_game", allow_empty=True) if max_game else ""
    if min_norm and max_norm and _compare_versions(min_norm, max_norm) > 0:
        raise RegistryError(f"{label} 的 min_game 不能大于 max_game")
    return min_norm, max_norm


def _has_forbidden_url_chars(text: str) -> bool:
    for ch in text:
        code = ord(ch)
        if code <= 32 or code == 127 or ch in '\\"\'<>`':
            return True
    return False


def _has_encoded_traversal(segment: str) -> bool:
    lower = segment.lower()
    return any(token in lower for token in ("%2e", "%2f", "%5c", "%00"))


def _is_valid_hostname(host: str) -> bool:
    if not host or len(host) > 253 or "." not in host or host.startswith("."):
        return False
    if ":" in host or "@" in host:
        return False
    labels = host.split(".")
    if len(labels) < 2:
        return False
    for label in labels:
        if not label or len(label) > 63 or label.startswith("-") or label.endswith("-"):
            return False
        if any(not (("a" <= ch <= "z") or ("0" <= ch <= "9") or ch == "-") for ch in label):
            return False
    return True


def validate_cover_url(value: Any, field_name: str = "cover") -> str:
    """校验 HTTPS PNG 链接（同时满足 catalog.gd 与 market_protocol.gd 规则）。"""
    url = _require_str(value, field_name, MAX_URL)
    if not url or _has_forbidden_url_chars(url):
        raise RegistryError(f"{field_name} 非法：{url!r}")
    if not url.lower().startswith("https://"):
        raise RegistryError(f"{field_name} 必须是 HTTPS 链接")
    rest = url[8:]
    slash = rest.find("/")
    if slash <= 0:
        raise RegistryError(f"{field_name} 缺少主机或路径")
    host = rest[:slash].lower()
    if not _is_valid_hostname(host):
        raise RegistryError(f"{field_name} 主机名非法")
    clean = url.split("?", 1)[0].split("#", 1)[0]
    path = clean[clean.find("://") + 3:]
    path = path[path.find("/") + 1:]
    if not path:
        raise RegistryError(f"{field_name} 缺少图片路径")
    for segment in path.split("/"):
        if segment in ("", ".", "..") or ":" in segment or _has_encoded_traversal(segment):
            raise RegistryError(f"{field_name} 路径非法")
    if not path.lower().endswith(".png") or len(clean) <= 8:
        raise RegistryError(f"{field_name} 必须指向 PNG 图片")
    return url


def _percent_encode_segment(text: str) -> str:
    return urllib.parse.quote(text, safe="-._~")


def is_safe_asset_name(name: str) -> bool:
    if not isinstance(name, str) or not name or len(name) > 255:
        return False
    if name in (".", "..") or name.startswith("."):
        return False
    if any(ch in name for ch in "/\\:") or ".." in name:
        return False
    for ch in name:
        code = ord(ch)
        if code < 32 or code == 127 or ch in '"<>|?*':
            return False
    return True


def validate_release_asset_url(
    url: Any, repo: str, asset_name: str, tag_version: str, require_zip: bool, field_name: str = "url"
) -> str:
    """校验 GitHub Release 资产绝对地址，且 tag 与版本一致、文件名与资产名一致。"""
    text = _require_str(url, field_name, MAX_URL)
    if not text or _has_forbidden_url_chars(text):
        raise RegistryError(f"{field_name} 含非法字符")
    if not text.lower().startswith("https://"):
        raise RegistryError(f"{field_name} 必须是 HTTPS 地址")
    if "?" in text or "#" in text:
        raise RegistryError(f"{field_name} 不能包含查询串或片段")
    rest = text[8:]
    slash = rest.find("/")
    if slash <= 0:
        raise RegistryError(f"{field_name} 缺少路径")
    host = rest[:slash].lower()
    if host != "github.com":
        raise RegistryError(f"{field_name} 必须位于 github.com")
    segments = rest[slash + 1:].split("/")
    if len(segments) != 6:
        raise RegistryError(f"{field_name} 必须是 GitHub Release 资产地址")
    for segment in segments:
        if segment in ("", ".", "..") or ":" in segment or "\\" in segment or _has_encoded_traversal(segment):
            raise RegistryError(f"{field_name} 路径非法")
    owner, repo_name, kind, download, tag, filename = segments
    repo_parts = repo.split("/")
    if len(repo_parts) != 2:
        raise RegistryError(f"{field_name} 的仓库标识非法")
    if owner.lower() != repo_parts[0].lower() or repo_name.lower() != repo_parts[1].lower():
        raise RegistryError(f"{field_name} 与仓库不一致")
    if kind != "releases" or download != "download":
        raise RegistryError(f"{field_name} 不是 GitHub Release 下载地址")
    if not is_valid_version(tag) or validate_version(tag, field_name) != tag_version:
        raise RegistryError(f"{field_name} 中的 release tag 与版本不一致：{tag}")
    if not is_safe_asset_name(asset_name):
        raise RegistryError(f"资产文件名非法：{asset_name}")
    if filename != asset_name and filename != _percent_encode_segment(asset_name):
        raise RegistryError(f"{field_name} 的文件名与资产名不一致：{asset_name}")
    if require_zip and not filename.lower().endswith(".zip"):
        raise RegistryError(f"{field_name} 必须指向 ZIP")
    return text


def validate_item_url(url: Any, repo: str, version: str, field_name: str = "url", *, mod_id: str = "") -> str:
    text = _require_str(url, field_name, MAX_URL)
    if not text or _has_forbidden_url_chars(text):
        raise RegistryError(f"{field_name} 含非法字符")
    if not text.lower().startswith("https://") or "?" in text or "#" in text:
        raise RegistryError(f"{field_name} 必须是 GitHub Release ZIP 绝对地址")
    rest = text[8:]
    slash = rest.find("/")
    if slash <= 0:
        raise RegistryError(f"{field_name} 缺少路径")
    if rest[:slash].lower() != "github.com":
        raise RegistryError(f"{field_name} 必须位于 github.com")
    segments = rest[slash + 1:].split("/")
    if len(segments) != 6:
        raise RegistryError(f"{field_name} 必须是 GitHub Release ZIP 绝对地址")
    for segment in segments:
        if segment in ("", ".", "..") or ":" in segment or "\\" in segment or _has_encoded_traversal(segment):
            raise RegistryError(f"{field_name} 路径非法")
    owner, repo_name, kind, download, tag, filename = segments
    repo_parts = repo.split("/")
    if owner.lower() != repo_parts[0].lower() or repo_name.lower() != repo_parts[1].lower():
        raise RegistryError(f"{field_name} 与仓库不一致")
    if kind != "releases" or download != "download":
        raise RegistryError(f"{field_name} 不是 GitHub Release 下载地址")
    if mod_id and tag == f"{mod_id}-v{version}" and filename == f"{mod_id}-{version}.zip":
        tag = version
    if not is_valid_version(tag) or validate_version(tag, field_name) != version:
        raise RegistryError(f"{field_name} 中的 release tag 与 version 不一致")
    if not filename.lower().endswith(".zip"):
        raise RegistryError(f"{field_name} 必须指向 ZIP")
    decoded = urllib.parse.unquote(filename)
    if not is_safe_asset_name(decoded) or not decoded.lower().endswith(".zip"):
        raise RegistryError(f"{field_name} 的 ZIP 文件名非法")
    return text


# --- JSON 解析 --------------------------------------------------------------------
def _reject_constant(token: str) -> None:
    raise RegistryError(f"JSON 不允许的数值常量：{token}")


def _reject_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise RegistryError(f"JSON 含重复键：{key}")
        out[key] = value
    return out


def parse_json_bytes(data: bytes, label: str, max_bytes: Optional[int] = None) -> Any:
    if max_bytes is not None and len(data) > max_bytes:
        raise RegistryError(f"{label} 超过大小上限（{max_bytes} 字节）")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise RegistryError(f"{label} 不是合法 UTF-8：{exc}") from exc
    try:
        return json.loads(
            text,
            parse_constant=_reject_constant,
            object_pairs_hook=_reject_duplicate_pairs,
        )
    except RegistryError:
        raise
    except (json.JSONDecodeError, ValueError) as exc:
        raise RegistryError(f"{label} 不是合法 JSON：{exc}") from exc


# --- ZIP 静态校验 -----------------------------------------------------------------
def _is_reserved_device_name(part: str) -> bool:
    stem = part.split(".", 1)[0].upper()
    if stem in ("CON", "PRN", "AUX", "NUL"):
        return True
    if len(stem) == 4 and (stem.startswith("COM") or stem.startswith("LPT")):
        return "1" <= stem[3] <= "9"
    return False


def _zip_entry_name_ok(name: str, max_len: int) -> bool:
    if not name or len(name) > max_len:
        return False
    if len(name.encode("utf-8")) > max_len:
        return False
    for ch in name:
        code = ord(ch)
        if code < 32 or code == 127 or ch in '<>:"|?*\\':
            return False
    trimmed = name[:-1] if name.endswith("/") else name
    if not trimmed:
        return False
    for part in trimmed.split("/"):
        if part in ("", ".", ".."):
            return False
        if part.endswith(".") or part.endswith(" "):
            return False
        if _is_reserved_device_name(part):
            return False
    return True


def _has_forbidden_extension(name: str) -> bool:
    trimmed = name[:-1] if name.endswith("/") else name
    base = trimmed.rsplit("/", 1)[-1]
    dot = base.rfind(".")
    if dot < 0 or dot == len(base) - 1:
        return False
    return base[dot + 1:].lower() in FORBIDDEN_EXTENSIONS


def _check_extra_fields(extra: bytes, max_len: int) -> None:
    if len(extra) > max_len:
        raise RegistryError("ZIP 条目扩展字段过长")
    pos = 0
    while pos < len(extra):
        if pos + 4 > len(extra):
            raise RegistryError("ZIP 扩展字段损坏")
        field_id = int.from_bytes(extra[pos:pos + 2], "little")
        field_size = int.from_bytes(extra[pos + 2:pos + 4], "little")
        pos += 4
        if pos + field_size > len(extra):
            raise RegistryError("ZIP 扩展字段损坏")
        if field_id == 0x0001:
            raise RegistryError("不支持 zip64 压缩包")
        if field_id in (0x9901, 0x0017):
            raise RegistryError("不支持加密的 ZIP 压缩包")
        pos += field_size


def inspect_zip_archive(data: bytes, limits: Limits = DEFAULT_LIMITS, label: str = "ZIP") -> dict:
    """只读检查 ZIP 并返回 ``{"files": set[str], "mod_json": bytes}``。不落盘解压。"""
    if len(data) == 0:
        raise RegistryError(f"{label} 为空")
    if len(data) > limits.max_archive_bytes:
        raise RegistryError(f"{label} 超过 {limits.max_archive_bytes} 字节上限")
    if not data.startswith(b"PK\x03\x04"):
        raise RegistryError(f"{label} 不是有效的 ZIP 压缩包")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data), "r")
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError) as exc:
        raise RegistryError(f"{label} 不是有效的 ZIP 压缩包：{exc}") from exc
    with zf:
        infos = zf.infolist()
        if not infos:
            raise RegistryError(f"{label} 为空")
        if len(infos) > limits.max_entries:
            raise RegistryError(f"{label} 条目数超过上限（{limits.max_entries}）")
        seen_keys: set[str] = set()
        file_keys: set[str] = set()
        exact_files: dict[str, zipfile.ZipInfo] = {}
        entries: list[tuple[str, bool]] = []
        total_uncompressed = 0
        for info in infos:
            name = info.filename
            if not _zip_entry_name_ok(name, limits.max_entry_name_length):
                raise RegistryError(f"{label} 含非法条目路径：{name}")
            if info.flag_bits & FLAG_ENCRYPTED_MASK:
                raise RegistryError(f"{label} 不支持加密条目：{name}")
            if info.flag_bits & FLAG_FORBIDDEN_MASK:
                raise RegistryError(f"{label} 条目使用了不支持的标记：{name}")
            if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise RegistryError(f"{label} 条目使用了不支持的压缩方式：{name}")
            if info.extract_version >= 45 or info.file_size == 0xFFFFFFFF or info.compress_size == 0xFFFFFFFF:
                raise RegistryError(f"{label} 不支持 zip64")
            _check_extra_fields(info.extra or b"", limits.max_extra_length)
            external_attr = info.external_attr
            file_type = (external_attr >> 16) & 0xF000
            if file_type in (0xA000, 0x1000, 0x2000, 0x6000, 0xC000) or (external_attr & 0x0400):
                raise RegistryError(f"{label} 条目包含链接或特殊文件：{name}")
            is_dir = name.endswith("/")
            if is_dir:
                if info.file_size != 0:
                    raise RegistryError(f"{label} 目录条目数据异常：{name}")
                if info.compress_type == zipfile.ZIP_STORED and info.compress_size != 0:
                    raise RegistryError(f"{label} 目录条目数据异常：{name}")
                if info.compress_size > 64:
                    raise RegistryError(f"{label} 目录条目数据异常：{name}")
                if file_type == 0x8000:
                    raise RegistryError(f"{label} 目录条目类型异常：{name}")
            else:
                if file_type == 0x4000 or file_type not in (0, 0x8000):
                    raise RegistryError(f"{label} 文件条目类型异常：{name}")
            if _has_forbidden_extension(name):
                raise RegistryError(f"{label} 条目扩展名不允许：{name}")
            path_key = name[:-1] if is_dir else name
            lower_key = path_key.lower()
            if lower_key in seen_keys:
                raise RegistryError(f"{label} 包含重复或大小写冲突条目：{name}")
            seen_keys.add(lower_key)
            size = info.file_size
            if not is_dir:
                file_keys.add(lower_key)
                exact_files[name] = info
            if size > limits.max_uncompressed_bytes:
                raise RegistryError(f"{label} 单条目解压体积超限：{name}")
            if size > limits.max_entry_bytes:
                raise RegistryError(f"{label} 单条目解压体积超限：{name}")
            total_uncompressed += size
            if total_uncompressed > limits.max_uncompressed_bytes:
                raise RegistryError(f"{label} 解压总量超过上限（{limits.max_uncompressed_bytes} 字节）")
            if not is_dir and size > 0:
                if info.compress_size <= 0:
                    raise RegistryError(f"{label} 条目压缩数据异常：{name}")
                if size > info.compress_size * limits.max_compression_ratio:
                    raise RegistryError(f"{label} 条目压缩比异常（疑似压缩炸弹）：{name}")
            if not is_dir and info.compress_type == zipfile.ZIP_STORED and info.compress_size != size:
                raise RegistryError(f"{label} 存储条目大小异常：{name}")
            entries.append((name, is_dir))
        for name, is_dir in entries:
            if is_dir:
                continue
            parts = name.split("/")
            prefix = ""
            for part in parts[:-1]:
                prefix = part if not prefix else prefix + "/" + part
                if prefix.lower() in file_keys:
                    raise RegistryError(f"{label} 条目路径冲突：{name}")
        if "mod.json" not in exact_files:
            raise RegistryError(f"{label} 根目录缺少 mod.json（请直接压缩模组目录内文件）")
        try:
            bad = zf.testzip()
        except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
            raise RegistryError(f"{label} 解压校验失败：{exc}") from exc
        if bad is not None:
            raise RegistryError(f"{label} 条目 CRC/解压校验失败：{bad}")
        manifest_info = exact_files["mod.json"]
        if manifest_info.file_size > limits.max_manifest_bytes:
            raise RegistryError(f"{label} 的 mod.json 超过大小上限（{limits.max_manifest_bytes} 字节）")
        try:
            raw = zf.read(manifest_info)
        except (zipfile.BadZipFile, OSError, RuntimeError, KeyError) as exc:
            raise RegistryError(f"{label} 读取 mod.json 失败：{exc}") from exc
        if len(raw) != manifest_info.file_size:
            raise RegistryError(f"{label} 的 mod.json 大小与条目不一致")
        if len(raw) > limits.max_manifest_bytes:
            raise RegistryError(f"{label} 的 mod.json 超过大小上限")
        return {"files": set(exact_files.keys()), "mod_json": raw}


# --- 元数据校验 -------------------------------------------------------------------
def validate_mod_manifest(raw: Any, files: set[str], label: str = "mod.json") -> dict:
    if not isinstance(raw, dict):
        raise RegistryError(f"{label} 顶层必须是 JSON 对象")
    mod_id = validate_id(_required(raw, "id", label), f"{label}.id")
    name = _clean_line(_required(raw, "name", label), f"{label}.name", MAX_ITEM_TEXT)
    version = validate_version(_required(raw, "version", label), f"{label}.version")
    author = _require_str(raw.get("author", ""), f"{label}.author", MAX_ITEM_TEXT) if raw.get("author") is not None else ""
    description = (
        _require_str(raw.get("description", ""), f"{label}.description", MAX_ITEM_TEXT)
        if raw.get("description") is not None else ""
    )
    api_raw = raw.get("api_version", API_VERSION)
    api_version = API_VERSION if api_raw is None else _to_int(api_raw, f"{label}.api_version")
    if api_version != API_VERSION:
        raise RegistryError(f"{label}.api_version 必须为 {API_VERSION}")

    order = 0
    if raw.get("order") is not None:
        order = _to_int(raw.get("order"), f"{label}.order")

    kind = "standard"
    if raw.get("kind") is not None:
        if not isinstance(raw.get("kind"), str) or raw.get("kind") not in ("standard", "large"):
            raise RegistryError(f'{label}.kind 只能是 "standard" 或 "large"')
        kind = raw["kind"]

    dependencies = []
    if raw.get("dependencies") is not None:
        dependencies = validate_dependencies(raw.get("dependencies"), mod_id, f"{label}.dependencies")

    entry = "main.gd"
    if "entry" in raw and raw.get("entry") is not None:
        if not isinstance(raw.get("entry"), str):
            raise RegistryError(f"{label}.entry 必须是字符串")
        entry = raw["entry"]
        if entry:
            if "\\" in entry or len(entry) > 1024:
                raise RegistryError(f"{label}.entry 路径非法：{entry}")
            if not is_safe_rel_path(entry):
                raise RegistryError(f"{label}.entry 路径越界或非法：{entry}")
            if entry not in files:
                raise RegistryError(f"{label}.entry 指向的入口不存在：{entry}")
    elif entry not in files:
        raise RegistryError(f"{label} 默认入口 main.gd 不存在（纯数据模组请设 \"entry\": \"\"）")

    patches: list[str] = []
    if raw.get("patches") is not None:
        raw_patches = raw.get("patches")
        if not isinstance(raw_patches, list):
            raise RegistryError(f"{label}.patches 必须是相对路径字符串数组")
        seen_patches: set[str] = set()
        for index, raw_path in enumerate(raw_patches):
            if not isinstance(raw_path, str):
                raise RegistryError(f"{label}.patches[{index}] 必须是字符串")
            if "\\" in raw_path or not is_safe_rel_path(raw_path):
                raise RegistryError(f"{label}.patches[{index}] 路径越界或非法：{raw_path}")
            if raw_path in seen_patches:
                raise RegistryError(f"{label}.patches 含重复路径：{raw_path}")
            seen_patches.add(raw_path)
            if raw_path not in files:
                raise RegistryError(f"{label}.patches 文件不存在：{raw_path}")
            patches.append(raw_path)

    min_raw = raw.get("min_game", "")
    max_raw = raw.get("max_game", "")
    if min_raw is None:
        min_raw = ""
    if max_raw is None:
        max_raw = ""
    min_game, max_game = _validate_game_range(min_raw, max_raw, label)
    return {
        "id": mod_id,
        "name": name,
        "version": version,
        "author": author,
        "description": description,
        "api_version": api_version,
        "entry": entry,
        "dependencies": dependencies,
        "order": order,
        "kind": kind,
        "patches": patches,
        "min_game": min_game,
        "max_game": max_game,
    }


def is_safe_rel_path(rel: str) -> bool:
    if not isinstance(rel, str) or not rel or len(rel) > 1024:
        return False
    if "\\" in rel or rel.startswith("/") or ":" in rel:
        return False
    return all(part not in ("", ".", "..") for part in rel.split("/"))


def validate_market_metadata(raw: Any, manifest: dict, label: str = "market.json") -> dict:
    if not isinstance(raw, dict):
        raise RegistryError(f"{label} 顶层必须是 JSON 对象")
    allowed = set(MARKET_REQUIRED_KEYS) | set(MARKET_OPTIONAL_KEYS)
    for key in raw:
        if key in MARKET_FORBIDDEN_KEYS:
            raise RegistryError(f"{label} 不应包含 {key}（由索引仓库从 GitHub 获取）")
        if key not in allowed:
            raise RegistryError(f"{label} 含未知字段：{key}")
    for key in MARKET_REQUIRED_KEYS:
        if key not in raw or raw[key] is None:
            raise RegistryError(f"{label} 缺少必填字段 {key}")
    mod_id = validate_id(raw["id"], f"{label}.id")
    name = _clean_line(raw["name"], f"{label}.name", MAX_NAME)
    version = validate_version(raw["version"], f"{label}.version")
    description = _clean_description(raw["description"], f"{label}.description")
    author = _clean_line(raw["author"], f"{label}.author", MAX_AUTHOR)
    category = _clean_line(raw["category"], f"{label}.category", MAX_CATEGORY)
    dependencies = validate_dependencies(raw["dependencies"], mod_id, f"{label}.dependencies")
    api_version = _to_int(raw["api_version"], f"{label}.api_version")
    if api_version != API_VERSION:
        raise RegistryError(f"{label}.api_version 必须为 {API_VERSION}")
    min_game, max_game = _validate_game_range(raw["min_game"], raw["max_game"], label)
    cover = None
    if "cover" in raw:
        cover = validate_cover_url(raw["cover"], f"{label}.cover")

    if mod_id != manifest["id"]:
        raise RegistryError(f"{label}.id 与 mod.json 不一致")
    if version != manifest["version"]:
        raise RegistryError(f"{label}.version 与 mod.json 不一致")
    if api_version != manifest["api_version"]:
        raise RegistryError(f"{label}.api_version 与 mod.json 不一致")
    if set(dependencies) != set(manifest["dependencies"]):
        raise RegistryError(f"{label}.dependencies 与 mod.json 不一致")
    if min_game != manifest["min_game"] or max_game != manifest["max_game"]:
        raise RegistryError(f"{label} 的 min_game/max_game 与 mod.json 不一致")
    metadata = {
        "id": mod_id,
        "name": name,
        "version": version,
        "author": author,
        "description": description,
        "category": category,
        "dependencies": list(manifest["dependencies"]),
        "api_version": API_VERSION,
        "min_game": min_game,
        "max_game": max_game,
    }
    if cover is not None:
        metadata["cover"] = cover
    return metadata


def fallback_metadata(manifest: dict, repo: str) -> dict:
    """无 market.json 时从真实 mod.json（及仓库 owner）推导条目元数据。"""
    owner = repo.split("/", 1)[0]
    name = _clean_line(manifest["name"], "mod.json.name", MAX_NAME)
    author = manifest["author"].strip() if isinstance(manifest["author"], str) else ""
    if not author:
        author = owner
    author = _clean_line(author, "mod.json.author", MAX_AUTHOR)
    description = _clean_description(manifest["description"], "mod.json.description")
    metadata = {
        "id": manifest["id"],
        "name": name,
        "version": manifest["version"],
        "author": author,
        "description": description,
        "category": "other",
        "dependencies": list(manifest["dependencies"]),
        "api_version": API_VERSION,
        "min_game": manifest["min_game"],
        "max_game": manifest["max_game"],
    }
    return metadata


def _validate_review(raw: Any, item: dict, label: str) -> dict:
    if not isinstance(raw, dict):
        raise RegistryError(f"{label}.review 必须是对象或空对象")
    if not raw:
        return {}
    for key in raw:
        if key not in REVIEW_KEYS:
            raise RegistryError(f"{label}.review 含未知字段：{key}")
    for key in REVIEW_KEYS:
        if key not in raw or raw[key] is None:
            raise RegistryError(f"{label}.review 缺少字段 {key}")
    status = raw["status"]
    if not isinstance(status, str) or status not in REVIEW_STATUSES:
        raise RegistryError(f"{label}.review.status 只能是 official 或 reviewed")
    rev_id = validate_id(raw["id"], f"{label}.review.id")
    rev_version = validate_version(raw["version"], f"{label}.review.version")
    rev_sha = validate_sha256(raw["sha256"], f"{label}.review.sha256")
    if rev_id != item["id"] or rev_version != item["version"] or rev_sha != item["sha256"]:
        raise RegistryError(f"{label}.review 三元组与条目不一致")
    return {"status": status, "id": rev_id, "version": rev_version, "sha256": rev_sha}


def validate_item_base(raw: Any, label: str = "item", allow_review: bool = False, require_review: bool = False) -> dict:
    """校验并规范化 index/candidate 条目字段（固定键顺序）。"""
    if not isinstance(raw, dict):
        raise RegistryError(f"{label} 必须是对象")
    allowed = set(ITEM_REQUIRED_KEYS) | set(ITEM_OPTIONAL_KEYS)
    if allow_review:
        allowed.add("review")
    for key in raw:
        if key not in allowed:
            raise RegistryError(f"{label} 含未知字段：{key}")
    for key in ITEM_REQUIRED_KEYS:
        if key not in raw or raw[key] is None:
            raise RegistryError(f"{label} 缺少必填字段 {key}")

    item_id = validate_id(raw["id"], f"{label}.id")
    name = _clean_line(raw["name"], f"{label}.name", MAX_NAME)
    version = validate_version(raw["version"], f"{label}.version")
    author = _clean_line(raw["author"], f"{label}.author", MAX_AUTHOR)
    description = _clean_description(raw["description"], f"{label}.description")
    category = _clean_line(raw["category"], f"{label}.category", MAX_CATEGORY)
    repo = validate_repo(raw["repo"], f"{label}.repo")
    url = validate_item_url(raw["url"], repo, version, f"{label}.url", mod_id=item_id)
    sha256 = validate_sha256(raw["sha256"], f"{label}.sha256")
    downloads = _to_int(raw["downloads"], f"{label}.downloads")
    if downloads < 0:
        raise RegistryError(f"{label}.downloads 不能为负数")
    dependencies = validate_dependencies(raw["dependencies"], item_id, f"{label}.dependencies")
    min_game, max_game = _validate_game_range(raw["min_game"], raw["max_game"], label)
    api_version = _to_int(raw["api_version"], f"{label}.api_version")
    if api_version != API_VERSION:
        raise RegistryError(f"{label}.api_version 必须为 {API_VERSION}")

    item: dict[str, Any] = {
        "id": item_id,
        "name": name,
        "version": version,
        "author": author,
        "description": description,
        "category": category,
        "repo": repo,
        "url": url,
        "sha256": sha256,
    }
    if "cover" in raw:
        item["cover"] = validate_cover_url(raw["cover"], f"{label}.cover")
    item["downloads"] = downloads
    item["dependencies"] = dependencies
    item["min_game"] = min_game
    item["max_game"] = max_game
    item["api_version"] = API_VERSION

    if allow_review:
        if "review" not in raw or raw["review"] is None:
            raise RegistryError(f"{label} 缺少必填字段 review")
        review = _validate_review(raw["review"], item, label)
        if require_review and not review:
            raise RegistryError(f"{label}.review 不能为空（必须为审查三元组）")
        item["review"] = review
    return item


def make_index_item(base: dict, approval: "Approval") -> dict:
    if base["id"] != approval.id or base["version"] != approval.version or base["sha256"] != approval.sha256:
        raise RegistryError(f"审批三元组与条目不一致：{approval.id}@{approval.version}")
    review = {
        "status": approval.status,
        "id": approval.id,
        "version": approval.version,
        "sha256": approval.sha256,
    }
    raw = {
        "id": base["id"],
        "name": base["name"],
        "version": base["version"],
        "author": base["author"],
        "description": base["description"],
        "category": base["category"],
        "repo": base["repo"],
        "url": base["url"],
        "sha256": base["sha256"],
        "downloads": base["downloads"],
        "dependencies": base["dependencies"],
        "min_game": base["min_game"],
        "max_game": base["max_game"],
        "api_version": base["api_version"],
        "review": review,
    }
    if "cover" in base:
        raw["cover"] = base["cover"]
    return validate_item_base(raw, f"index item {approval.id}", allow_review=True, require_review=True)


# --- 本地登记文件 -----------------------------------------------------------------
@dataclass(frozen=True)
class Approval:
    id: str
    repo: str
    repo_key: str
    version: str
    sha256: str
    status: str = "reviewed"
    revoked: bool = False
    note: str = ""


def load_approvals_document(doc: Any) -> tuple[list[Approval], dict[str, str]]:
    if not isinstance(doc, dict):
        raise ConfigError("approvals.json 顶层必须是对象")
    if set(doc.keys()) != {"schema", "approvals"}:
        raise ConfigError("approvals.json 顶层只能包含 schema 与 approvals")
    try:
        schema = _to_int(doc.get("schema"), "approvals.json.schema")
    except RegistryError as exc:
        raise ConfigError(str(exc)) from exc
    if schema != SCHEMA_VERSION:
        raise ConfigError("approvals.json.schema 必须为 1")
    raw_list = doc.get("approvals")
    if not isinstance(raw_list, list):
        raise ConfigError("approvals.json.approvals 必须是数组")
    approvals: list[Approval] = []
    locks: dict[str, str] = {}
    seen_triples: set[tuple[str, str, str]] = set()
    for index, raw in enumerate(raw_list):
        label = f"approvals[{index}]"
        if not isinstance(raw, dict):
            raise ConfigError(f"{label} 必须是对象")
        for key in raw:
            if key not in APPROVAL_KEYS:
                raise ConfigError(f"{label} 含未知字段：{key}")
        for key in ("id", "repo", "version", "sha256"):
            if key not in raw or raw[key] is None:
                raise ConfigError(f"{label} 缺少必填字段 {key}")
        try:
            mod_id = validate_id(raw["id"], f"{label}.id")
            repo = validate_repo(raw["repo"], f"{label}.repo")
            version = validate_version(raw["version"], f"{label}.version")
            sha256 = validate_sha256(raw["sha256"], f"{label}.sha256")
        except RegistryError as exc:
            raise ConfigError(str(exc)) from exc
        status = raw.get("status", "reviewed")
        if status not in REVIEW_STATUSES:
            raise ConfigError(f"{label}.status 只能是 official 或 reviewed")
        revoked = raw.get("revoked", False)
        if not isinstance(revoked, bool):
            raise ConfigError(f"{label}.revoked 必须是布尔值")
        note = raw.get("note", "")
        if not isinstance(note, str) or len(note) > MAX_NOTE:
            raise ConfigError(f"{label}.note 必须是不超过 {MAX_NOTE} 字符的字符串")
        triple = (mod_id, version, sha256)
        if triple in seen_triples:
            raise ConfigError(f"approvals 存在重复三元组：{mod_id}@{version} {sha256[:12]}…")
        seen_triples.add(triple)
        key = repo_key(repo)
        lock = locks.get(mod_id)
        if lock is not None and lock != key:
            raise ConfigError(f"repo 锁定冲突：id {mod_id} 已锁定到 {lock}，又出现 {repo}")
        locks[mod_id] = key
        approvals.append(Approval(mod_id, repo, key, version, sha256, status, revoked, note))

    # 同一 id/version 不允许存在多个未撤销且 sha 不同的审批（避免歧义）。
    active_by_version: dict[tuple[str, str], str] = {}
    for approval in approvals:
        if approval.revoked:
            continue
        key = (approval.id, approval.version)
        prev_sha = active_by_version.get(key)
        if prev_sha is not None and prev_sha != approval.sha256:
            raise ConfigError(f"审批歧义：{approval.id}@{approval.version} 同时存在多个未撤销的 sha256")
        active_by_version[key] = approval.sha256
    return approvals, locks


def select_active_approvals(approvals: list[Approval]) -> dict[str, Approval]:
    selected: dict[str, Approval] = {}
    for approval in approvals:
        if approval.revoked:
            continue
        current = selected.get(approval.id)
        if current is None or version_key(approval.version) > version_key(current.version):
            selected[approval.id] = approval
    return selected


def load_index_document(doc: Any, require_review: bool = False) -> list[dict]:
    if not isinstance(doc, dict):
        raise ConfigError("index.json 顶层必须是对象")
    if set(doc.keys()) != {"schema", "mods"}:
        raise ConfigError("index.json 顶层只能包含 schema 与 mods")
    try:
        schema = _to_int(doc.get("schema"), "index.json.schema")
    except RegistryError as exc:
        raise ConfigError(str(exc)) from exc
    if schema != SCHEMA_VERSION:
        raise ConfigError("index.json.schema 必须为 1")
    raw_mods = doc.get("mods")
    if not isinstance(raw_mods, list):
        raise ConfigError("index.json.mods 必须是数组")
    if len(raw_mods) > MAX_MODS:
        raise ConfigError(f"index.json mods 条目过多（上限 {MAX_MODS}）")
    items: list[dict] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_mods):
        try:
            item = validate_item_base(raw, f"mods[{index}]", allow_review=True, require_review=require_review)
        except RegistryError as exc:
            raise ConfigError(str(exc)) from exc
        if item["id"] in seen:
            raise ConfigError(f"index.json 存在重复 id：{item['id']}")
        seen.add(item["id"])
        items.append(item)
    return items


def load_candidates_document(doc: Any) -> list[dict]:
    if not isinstance(doc, dict):
        raise ConfigError("candidates.json 顶层必须是对象")
    if set(doc.keys()) != {"schema", "candidates"}:
        raise ConfigError("candidates.json 顶层只能包含 schema 与 candidates")
    try:
        schema = _to_int(doc.get("schema"), "candidates.json.schema")
    except RegistryError as exc:
        raise ConfigError(str(exc)) from exc
    if schema != SCHEMA_VERSION:
        raise ConfigError("candidates.json.schema 必须为 1")
    raw_list = doc.get("candidates")
    if not isinstance(raw_list, list):
        raise ConfigError("candidates.json.candidates 必须是数组")
    if len(raw_list) > MAX_MODS:
        raise ConfigError(f"candidates.json 候选条目过多（上限 {MAX_MODS}）")
    candidates: list[dict] = []
    seen_repos: set[str] = set()
    for index, raw in enumerate(raw_list):
        try:
            item = validate_item_base(raw, f"candidates[{index}]", allow_review=False)
        except RegistryError as exc:
            raise ConfigError(str(exc)) from exc
        key = repo_key(item["repo"])
        if key in seen_repos:
            raise ConfigError(f"candidates.json 同一仓库仅允许一个候选：{item['repo']}")
        seen_repos.add(key)
        candidates.append(item)
    return candidates


def _read_json_file(path: Path, default_doc: dict) -> Any:
    if not path.exists():
        return default_doc
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ConfigError(f"无法读取 {path.name}：{exc}") from exc
    if not data:
        raise ConfigError(f"{path.name} 为空")
    try:
        return parse_json_bytes(data, path.name)
    except RegistryError as exc:
        raise ConfigError(str(exc)) from exc


def _write_json_documents(root: Path, docs: list[tuple[str, dict]], write: bool) -> list[str]:
    pending: list[tuple[Path, str]] = []
    changed: list[str] = []
    for name, doc in docs:
        path = root / name
        text = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
        existing = None
        if path.exists():
            try:
                existing = path.read_text(encoding="utf-8")
            except OSError as exc:
                raise RegistryError(f"读取 {name} 失败：{exc}") from exc
        if existing == text:
            continue
        changed.append(name)
        pending.append((path, text))
    if not write or not pending:
        return changed
    temp_files: list[tuple[Path, Path]] = []
    try:
        for path, text in pending:
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(text, encoding="utf-8", newline="\n")
            temp_files.append((tmp, path))
        for tmp, path in temp_files:
            os.replace(tmp, path)
    except OSError as exc:
        for tmp, _ in temp_files:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
        raise RegistryError(f"写入注册表文件失败：{exc}") from exc
    return changed


# --- GitHub API 客户端 ------------------------------------------------------------
class Response:
    def __init__(self, status: int, headers: Optional[dict[str, str]], body: bytes, final_url: str = "") -> None:
        self.status = int(status)
        self.headers = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
        self.body = bytes(body)
        self.final_url = final_url


def _read_limited(stream: Any, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = stream.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise RegistryError(f"响应体超过大小上限（{max_bytes} 字节）")
        chunks.append(chunk)
    return b"".join(chunks)


def urllib_request(
    method: str, url: str, headers: dict[str, str], timeout: float, max_bytes: int
) -> Response:
    if not url.lower().startswith("https://"):
        raise RegistryError("仅允许 HTTPS 请求")
    request = urllib.request.Request(url, method=method, headers=headers)
    try:
        response = urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        try:
            body = _read_limited(exc, max_bytes)
        finally:
            try:
                exc.close()
            except Exception:
                pass
        return Response(exc.code, dict(exc.headers.items()) if exc.headers else {}, body, exc.geturl() or url)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise GitHubError(f"网络请求失败：{exc}") from exc
    try:
        final_url = response.geturl() or url
        if not final_url.lower().startswith("https://"):
            raise RegistryError("重定向目标必须为 HTTPS")
        body = _read_limited(response, max_bytes)
        status = getattr(response, "status", 200)
        headers_out = dict(response.headers.items()) if response.headers else {}
        return Response(status, headers_out, body, final_url)
    finally:
        try:
            response.close()
        except Exception:
            pass


class GitHubClient:
    """最小 GitHub REST 客户端（公开仓库搜索 / latest release / assets / 下载）。"""

    def __init__(
        self,
        token: Optional[str] = None,
        request_fn: Optional[Callable[[str, str, dict[str, str], float, int], Response]] = None,
        timeout: float = HTTP_TIMEOUT_SEC,
    ) -> None:
        self._token = (token or "").strip() or None
        self._request_fn = request_fn or urllib_request
        self._timeout = timeout
        self.rate_limited = False
        self.search_incomplete = False

    def _api_headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": USER_AGENT,
        }
        if self._token:
            headers["Authorization"] = "Bearer " + self._token
        return headers

    def _handle_rate_limit(self, response: Response) -> None:
        remaining = response.headers.get("x-ratelimit-remaining")
        if response.status == 429 or remaining == "0" or "retry-after" in response.headers:
            self.rate_limited = True
            raise RateLimitedError(f"GitHub API 限流（HTTP {response.status}）")
        if response.status == 403:
            snippet = response.body[:400].decode("utf-8", errors="replace").lower()
            if "rate limit" in snippet or "secondary rate" in snippet:
                self.rate_limited = True
                raise RateLimitedError("GitHub API 限流（HTTP 403）")

    def _api_get_json(self, path: str, params: Optional[dict[str, str]] = None, max_bytes: int = MAX_API_JSON_BYTES) -> Any:
        if self.rate_limited:
            raise RateLimitedError("GitHub API 已限流，本轮停止继续请求")
        url = API_BASE + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        response = self._request_fn("GET", url, self._api_headers(), self._timeout, max_bytes)
        remaining = response.headers.get("x-ratelimit-remaining")
        if remaining is not None:
            try:
                if int(remaining) == 0:
                    self.rate_limited = True
            except ValueError:
                pass
        if response.status in (403, 429):
            self._handle_rate_limit(response)
        if response.status == 404:
            raise NotFoundError(f"GitHub API 404：{path}")
        if response.status < 200 or response.status >= 300:
            snippet = response.body[:300].decode("utf-8", errors="replace").strip()
            raise GitHubError(f"GitHub API HTTP {response.status}：{snippet}", status=response.status)
        if len(response.body) > max_bytes:
            raise RegistryError(f"GitHub API 响应超过大小上限（{max_bytes} 字节）")
        try:
            return parse_json_bytes(response.body, f"GitHub API {path}")
        except RegistryError as exc:
            raise GitHubError(str(exc), status=response.status) from exc

    def iter_topic_repos(self, topic: str = TOPIC) -> Iterator[dict]:
        for page in range(1, SEARCH_MAX_PAGES + 1):
            data = self._api_get_json(
                "/search/repositories",
                {"q": f"topic:{topic}", "per_page": str(SEARCH_PER_PAGE), "page": str(page)},
            )
            if not isinstance(data, dict):
                raise GitHubError("GitHub 搜索响应不是对象")
            if data.get("incomplete_results") is True:
                self.search_incomplete = True
            items = data.get("items")
            if not isinstance(items, list):
                raise GitHubError("GitHub 搜索响应缺少 items 数组")
            if not items:
                break
            for item in items:
                if isinstance(item, dict):
                    yield item
            if len(items) < SEARCH_PER_PAGE:
                break
        else:
            self.search_incomplete = True

    def central_downloads(self, item: dict) -> int:
        tag = f"{item['id']}-v{item['version']}"
        release = self._api_get_json(f"/repos/{item['repo']}/releases/tags/{tag}")
        if isinstance(release, dict) and isinstance(release.get("assets"), list):
            for asset in release["assets"]:
                if isinstance(asset, dict) and asset.get("browser_download_url") == item["url"] and asset.get("digest") == "sha256:" + item["sha256"]:
                    count = _to_int(asset.get("download_count"), "download_count")
                    if count >= 0:
                        return count
        raise RegistryError("No matching central Release asset")

    def latest_release(self, repo: str) -> Optional[dict]:
        path = f"/repos/{urllib.parse.quote(repo, safe='/')}/releases/latest"
        try:
            data = self._api_get_json(path)
        except NotFoundError:
            return None
        if not isinstance(data, dict):
            raise GitHubError("latest release 响应不是对象")
        return data

    def list_release_assets(self, repo: str, release_id: int) -> list[dict]:
        assets: list[dict] = []
        base_path = f"/repos/{urllib.parse.quote(repo, safe='/')}/releases/{int(release_id)}/assets"
        for page in range(1, ASSET_MAX_PAGES + 1):
            data = self._api_get_json(
                base_path,
                {"per_page": str(ASSET_PER_PAGE), "page": str(page)},
            )
            if not isinstance(data, list):
                raise GitHubError("Release 资产响应不是数组")
            if not data:
                break
            assets.extend(data)
            if len(data) < ASSET_PER_PAGE:
                break
        else:
            raise GitHubError("Release 资产分页过多")
        return assets

    def download_asset(self, url: str, max_bytes: int) -> bytes:
        if not isinstance(url, str) or not url.lower().startswith("https://"):
            raise RegistryError("下载地址必须是 HTTPS")
        headers = {"User-Agent": USER_AGENT, "Accept": "application/octet-stream"}
        response = self._request_fn("GET", url, headers, self._timeout, max_bytes)
        if response.status in (403, 429):
            self._handle_rate_limit(response)
        if response.status != 200:
            raise GitHubError(f"下载资产失败：HTTP {response.status}", status=response.status)
        if response.headers.get("x-ratelimit-remaining") == "0":
            self.rate_limited = True
        if response.final_url and not response.final_url.lower().startswith("https://"):
            raise RegistryError("下载重定向目标必须是 HTTPS")
        if len(response.body) > max_bytes:
            raise RegistryError(f"下载内容超过大小上限（{max_bytes} 字节）")
        return response.body


# --- Release 校验 -----------------------------------------------------------------
def _select_release_assets(
    assets: Any, repo: str, tag_version: str, zip_size_limit: int
) -> dict:
    if not isinstance(assets, list) or not assets:
        raise RegistryError("latest release 没有任何资产")
    zips: list[dict] = []
    market_assets: list[dict] = []
    cover_assets: list[dict] = []
    seen_names: set[str] = set()
    for index, raw_asset in enumerate(assets):
        if not isinstance(raw_asset, dict):
            raise RegistryError(f"release assets[{index}] 必须是对象")
        name = raw_asset.get("name")
        if not isinstance(name, str) or not is_safe_asset_name(name):
            raise RegistryError(f"release assets[{index}] 文件名非法：{name!r}")
        lower_name = name.lower()
        if lower_name in seen_names:
            raise RegistryError(f"release 资产文件名重复：{name}")
        seen_names.add(lower_name)
        if lower_name.endswith(".zip"):
            zips.append(raw_asset)
        elif name == "market.json":
            market_assets.append(raw_asset)
        elif name == "cover.png":
            cover_assets.append(raw_asset)
        # 其余附加资产（如作者自带的校验文件）不读取、不下载。
    if len(zips) != 1:
        raise RegistryError(f"release 根资产必须恰有一个 ZIP（当前 {len(zips)} 个）")
    if len(market_assets) > 1 or len(cover_assets) > 1:
        raise RegistryError("release 的 market.json / cover.png 各至多一个")

    def _prepare(asset: dict, kind: str) -> dict:
        name = str(asset["name"])
        size = _to_int(asset.get("size"), f"{kind}.size")
        if size <= 0:
            raise RegistryError(f"{kind} 资产大小非法")
        url = validate_release_asset_url(
            asset.get("browser_download_url"), repo, name, tag_version,
            require_zip=(kind == "zip"), field_name=f"{kind}.browser_download_url",
        )
        download_count = asset.get("download_count", 0)
        if download_count is None:
            download_count = 0
        download_count = _to_int(download_count, f"{kind}.download_count")
        if download_count < 0:
            raise RegistryError(f"{kind}.download_count 不能为负数")
        digest_hex = None
        if asset.get("digest") is not None:
            digest_text = asset.get("digest")
            if not isinstance(digest_text, str):
                raise RegistryError(f"{kind}.digest 必须是字符串")
            match = RE_DIGEST.fullmatch(digest_text)
            if not match:
                raise RegistryError(f"{kind}.digest 必须是 sha256:<64 位小写十六进制>")
            digest_hex = match.group(1)
        return {
            "name": name, "size": size, "url": url, "digest_hex": digest_hex,
            "download_count": download_count,
        }

    zip_asset = _prepare(zips[0], "zip")
    if zip_asset["digest_hex"] is None:
        raise RegistryError("ZIP 资产缺少 sha256 digest")
    if zip_asset["size"] > zip_size_limit:
        raise RegistryError(f"ZIP 资产超过 {zip_size_limit} 字节上限")
    market_asset = None
    if market_assets:
        market_asset = _prepare(market_assets[0], "market.json")
        if market_asset["size"] > MAX_MANIFEST_BYTES:
            raise RegistryError(f"market.json 超过 {MAX_MANIFEST_BYTES} 字节上限")
    cover_url = None
    if cover_assets:
        cover_asset = cover_assets[0]
        cover_size = _to_int(cover_asset.get("size", 0), "cover.png.size")
        if cover_size < 0:
            raise RegistryError("cover.png 资产大小非法")
        cover_url = validate_release_asset_url(
            cover_asset.get("browser_download_url"), repo, "cover.png", tag_version,
            require_zip=False, field_name="cover.png.browser_download_url",
        )
        cover_url = validate_cover_url(cover_url, "cover.png.browser_download_url")
    return {"zip": zip_asset, "market": market_asset, "cover_url": cover_url}


def _download_zip_asset(asset: dict, client: Any, limits: Limits) -> bytes:
    data = client.download_asset(asset["url"], limits.max_archive_bytes)
    if len(data) == 0:
        raise RegistryError("ZIP 资产为空")
    if len(data) > limits.max_archive_bytes:
        raise RegistryError(f"ZIP 超过 {limits.max_archive_bytes} 字节上限")
    if len(data) != asset["size"]:
        raise RegistryError("ZIP 实际大小与 Release 资产元数据不一致")
    actual = hashlib.sha256(data).hexdigest()
    if actual != asset["digest_hex"]:
        raise RegistryError("ZIP 实际 sha256 与 Release digest 不一致")
    return data


def _download_market_asset(asset: dict, client: Any) -> bytes:
    data = client.download_asset(asset["url"], MAX_MANIFEST_BYTES)
    if len(data) == 0:
        raise RegistryError("market.json 资产为空")
    if len(data) > MAX_MANIFEST_BYTES:
        raise RegistryError(f"market.json 超过 {MAX_MANIFEST_BYTES} 字节上限")
    if len(data) != asset["size"]:
        raise RegistryError("market.json 实际大小与 Release 资产元数据不一致")
    if asset["digest_hex"] is not None:
        actual = hashlib.sha256(data).hexdigest()
        if actual != asset["digest_hex"]:
            raise RegistryError("market.json 实际 sha256 与 Release digest 不一致")
    return data


def process_repo(repo: str, client: Any, limits: Limits = DEFAULT_LIMITS) -> dict:
    """读取并校验一个仓库的公开 latest release；失败抛 RegistryError。"""
    release = client.latest_release(repo)
    if release is None:
        return {"status": "no_release"}
    if not isinstance(release, dict):
        raise RegistryError("latest release 响应不是对象")
    draft = release.get("draft", False)
    prerelease = release.get("prerelease", False)
    if not isinstance(draft, bool) or not isinstance(prerelease, bool):
        raise RegistryError("release 的 draft/prerelease 必须是布尔值")
    if draft or prerelease:
        raise RegistryError("latest release 不能是草稿或预发布")
    tag = release.get("tag_name")
    if not isinstance(tag, str):
        raise RegistryError("latest release 缺少字符串 tag_name")
    tag_version = validate_version(tag, "release.tag_name")
    release_id = _to_int(release.get("id"), "release.id")
    if release_id <= 0:
        raise RegistryError("release.id 非法")
    assets = client.list_release_assets(repo, release_id)
    selected = _select_release_assets(assets, repo, tag_version, limits.max_archive_bytes)
    zip_bytes = _download_zip_asset(selected["zip"], client, limits)
    archive = inspect_zip_archive(zip_bytes, limits, "Release ZIP")
    raw_mod = parse_json_bytes(archive["mod_json"], "mod.json", limits.max_manifest_bytes)
    manifest = validate_mod_manifest(raw_mod, archive["files"])
    if manifest["version"] != tag_version:
        raise RegistryError(
            f"release tag 与 mod.json version 不一致：{tag} vs {manifest['version']}"
        )
    if selected["market"] is not None:
        market_bytes = _download_market_asset(selected["market"], client)
        raw_market = parse_json_bytes(market_bytes, "market.json", MAX_MANIFEST_BYTES)
        meta = validate_market_metadata(raw_market, manifest)
    else:
        meta = fallback_metadata(manifest, repo)
    cover = selected["cover_url"] or meta.get("cover")
    item: dict[str, Any] = {
        "id": meta["id"],
        "name": meta["name"],
        "version": meta["version"],
        "author": meta["author"],
        "description": meta["description"],
        "category": meta["category"],
        "repo": repo,
        "url": selected["zip"]["url"],
        "sha256": selected["zip"]["digest_hex"],
    }
    if cover:
        item["cover"] = cover
    item["downloads"] = selected["zip"]["download_count"]
    item["dependencies"] = list(meta["dependencies"])
    item["min_game"] = meta["min_game"]
    item["max_game"] = meta["max_game"]
    item["api_version"] = API_VERSION
    return {"status": "ok", "item": validate_item_base(item, f"{repo} 候选条目")}


# --- 更新流程 ---------------------------------------------------------------------
@dataclass
class UpdateSummary:
    search_complete: bool = True
    rate_limited: bool = False
    discovered_repos: int = 0
    processed_repos: int = 0
    index_count: int = 0
    candidate_count: int = 0
    changed_files: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def run_update(
    root: Path, client: Any, *, write: bool = True, limits: Limits = DEFAULT_LIMITS
) -> UpdateSummary:
    root = Path(root)
    summary = UpdateSummary()

    # 1. 读取并校验本地登记（任何损坏都中止，绝不写回覆盖）
    approvals_doc = _read_json_file(root / APPROVALS_FILE, {"schema": SCHEMA_VERSION, "approvals": []})
    approvals, locks = load_approvals_document(approvals_doc)
    selected = select_active_approvals(approvals)
    prev_index_doc = _read_json_file(root / INDEX_FILE, {"schema": SCHEMA_VERSION, "mods": []})
    prev_index = load_index_document(prev_index_doc, require_review=False)
    prev_candidates_doc = _read_json_file(root / CANDIDATES_FILE, {"schema": SCHEMA_VERSION, "candidates": []})
    prev_candidates = load_candidates_document(prev_candidates_doc)

    # 2. 搜索 Topic 仓库（分页）
    repos: dict[str, str] = {}
    search_complete = True
    api_blocked = bool(getattr(client, "rate_limited", False))
    if api_blocked:
        search_complete = False
        summary.rate_limited = True
        summary.warnings.append("GitHub API 已限流，本轮跳过搜索")
    else:
        try:
            for raw_repo in client.iter_topic_repos(TOPIC):
                if not isinstance(raw_repo, dict):
                    continue
                if raw_repo.get("private") is True:
                    continue
                visibility = raw_repo.get("visibility")
                if visibility is not None and visibility != "public":
                    continue
                full_name = raw_repo.get("full_name")
                try:
                    repo = validate_repo(full_name, "search.full_name")
                except RegistryError as exc:
                    summary.warnings.append(f"忽略仓库搜索结果：{exc}")
                    continue
                repos.setdefault(repo_key(repo), repo)
            if getattr(client, "search_incomplete", False):
                search_complete = False
                summary.warnings.append("GitHub 搜索结果不完整，未扫描到的仓库保留上次数据")
        except RateLimitedError as exc:
            search_complete = False
            api_blocked = True
            summary.rate_limited = True
            summary.warnings.append(str(exc))
        except RegistryError as exc:
            search_complete = False
            summary.warnings.append(f"搜索 Topic 失败：{exc}")
    summary.discovered_repos = len(repos)

    # 3. 逐个处理最新 Release
    live_results: dict[str, dict] = {}
    if api_blocked:
        summary.warnings.append("GitHub API 已限流，本轮跳过仓库处理")
    else:
        for key in sorted(repos):
            if api_blocked or getattr(client, "rate_limited", False):
                search_complete = False
                summary.rate_limited = True
                summary.warnings.append("GitHub API 限流，剩余仓库保留上次数据")
                break
            repo = repos[key]
            try:
                result = process_repo(repo, client, limits)
            except RateLimitedError as exc:
                search_complete = False
                api_blocked = True
                summary.rate_limited = True
                summary.warnings.append(f"{repo}: {exc}")
                break
            except Exception as exc:  # 单仓库失败不得破坏上次索引
                result = {"status": "error", "error": str(exc)}
                summary.warnings.append(f"{repo}: {exc}")
            live_results[key] = result
            summary.processed_repos += 1
    summary.search_complete = search_complete
    summary.rate_limited = summary.rate_limited or bool(getattr(client, "rate_limited", False))

    # 4. 合并待审候选（已审核、已撤销、仓库锁冲突的不进 candidates）
    all_approval_triples = {(a.id, a.version, a.sha256) for a in approvals}
    prev_by_repo = {repo_key(c["repo"]): c for c in prev_candidates}
    by_repo = dict(prev_by_repo)
    if search_complete:
        for key in list(by_repo):
            if key not in repos:
                del by_repo[key]
    for key, result in live_results.items():
        if result["status"] == "ok":
            by_repo[key] = result["item"]
        elif result["status"] == "no_release":
            by_repo.pop(key, None)
    new_candidates: list[dict] = []
    for key, candidate in by_repo.items():
        triple = (candidate["id"], candidate["version"], candidate["sha256"])
        if triple in all_approval_triples:
            continue
        lock = locks.get(candidate["id"])
        if lock is not None and lock != key:
            summary.warnings.append(
                f"{candidate['repo']}: id {candidate['id']} 已锁定到仓库 {lock}，忽略该候选"
            )
            continue
        new_candidates.append(candidate)
    new_candidates.sort(key=lambda c: (c["id"], repo_key(c["repo"]), version_key(c["version"])))

    # 5. 仅由人工审批生成 index：作者未审核新版不覆盖历史已审，撤销即移除
    prev_index_by_id = {item["id"]: item for item in prev_index}
    prev_candidates_by_triple = {
        (repo_key(c["repo"]), c["id"], c["version"], c["sha256"]): c for c in prev_candidates
    }
    live_by_triple = {}
    for key, result in live_results.items():
        if result["status"] == "ok":
            item = result["item"]
            live_by_triple[(key, item["id"], item["version"], item["sha256"])] = item
    new_mods: list[dict] = []
    for mod_id in sorted(selected):
        approval = selected[mod_id]
        lock_key = locks[mod_id]
        live = live_by_triple.get((lock_key, approval.id, approval.version, approval.sha256))
        base = live
        if base is None:
            prev_item = prev_index_by_id.get(mod_id)
            if (
                prev_item is not None
                and repo_key(prev_item["repo"]) == lock_key
                and prev_item["version"] == approval.version
                and prev_item["sha256"] == approval.sha256
            ):
                base = prev_item
        if base is None:
            base = prev_candidates_by_triple.get((lock_key, approval.id, approval.version, approval.sha256))
        if base is None:
            summary.warnings.append(
                f"审批 {mod_id}@{approval.version} 缺少可用元数据（latest release 不匹配且无缓存），暂不收录"
            )
            continue
        if approval.note.startswith("github:") and not getattr(client, "rate_limited", False):
            try:
                base = dict(base, downloads=client.central_downloads(base))
            except RegistryError as exc:
                summary.warnings.append(f"{mod_id}: 保留上次下载数，{exc}")
        new_mods.append(make_index_item(base, approval))
    new_mods.sort(key=lambda item: item["id"])

    new_index_doc = {"schema": SCHEMA_VERSION, "mods": new_mods}
    new_candidates_doc = {"schema": SCHEMA_VERSION, "candidates": new_candidates}
    try:
        validated_mods = load_index_document(new_index_doc, require_review=True)
        validated_candidates = load_candidates_document(new_candidates_doc)
    except ConfigError as exc:
        raise RegistryError(f"生成结果校验失败：{exc}") from exc
    new_index_doc = {"schema": SCHEMA_VERSION, "mods": validated_mods}
    new_candidates_doc = {"schema": SCHEMA_VERSION, "candidates": validated_candidates}

    changed = _write_json_documents(
        root,
        [(INDEX_FILE, new_index_doc), (CANDIDATES_FILE, new_candidates_doc)],
        write,
    )
    summary.changed_files = changed
    summary.index_count = len(validated_mods)
    summary.candidate_count = len(validated_candidates)
    return summary
