#!/usr/bin/env python3
"""更新《像素庄园》官方模组市场索引（手动 / GitHub Actions 定时）。

用法：
    python3 scripts/update_registry.py [--root DIR] [--dry-run]

仅使用 Python 标准库；读取公开 GitHub 仓库 Topic ``pixel-manor-mod`` 与公开
latest Release，校验后生成 ``candidates.json`` 与经人工审批的 ``index.json``。
不执行、不加载任何模组代码，不落盘解压 ZIP。失败时保留上次索引，不写半成品。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import market_registry as registry  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="更新《像素庄园》官方模组市场注册表")
    parser.add_argument(
        "--root",
        default=str(Path(__file__).resolve().parent.parent),
        help="注册表仓库根目录（默认脚本上级目录）",
    )
    parser.add_argument("--dry-run", action="store_true", help="只校验与计算，不写入文件")
    args = parser.parse_args(argv)

    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or None
    if token is None:
        print(
            "[warn] 未设置 GITHUB_TOKEN/GH_TOKEN：未认证 GitHub API 限流较低"
            "（搜索 10 次/分钟、核心 60 次/小时）",
            file=sys.stderr,
        )
    client = registry.GitHubClient(token=token)
    root = Path(args.root).resolve()
    try:
        summary = registry.run_update(root, client, write=not args.dry_run)
    except registry.RegistryError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1
    for warning in summary.warnings:
        print(f"[warn] {warning}", file=sys.stderr)
    print(
        f"[info] 发现仓库 {summary.discovered_repos} 个，完成校验 {summary.processed_repos} 个；"
        f"index {summary.index_count} 条，candidates {summary.candidate_count} 条"
    )
    if summary.rate_limited:
        print("[warn] 本轮遇到 GitHub API 限流；未完成仓库保留上次数据", file=sys.stderr)
    elif not summary.search_complete:
        print("[warn] 本轮 GitHub 数据不完整；未扫描到的仓库保留上次数据", file=sys.stderr)
    if args.dry_run:
        changed = "、".join(summary.changed_files) if summary.changed_files else "无"
        print(f"[info] dry-run：将变更文件：{changed}")
    else:
        changed = "、".join(summary.changed_files) if summary.changed_files else "无变更"
        print(f"[info] 本轮文件：{changed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
