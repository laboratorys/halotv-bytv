#!/usr/bin/env python3
"""
检测官方是否发布了比本仓库更新的版本。

输出（GitHub Actions $GITHUB_OUTPUT）：
  has_new=true|false
  version=<官方最新版本号，如 5.0>
  tag=<官方最新 tag，如 v5.0-halo>
  source_asset=<官方 source.zip 资产名>
  source_url=<官方 source.zip 下载直链>
  notes=<release 正文>

逻辑：
  比较官方 latest release 与本仓库 latest release 的版本号。
  官方版本更高 -> has_new=true。
   soc  用 GitHub Token 提高 API 限流。
"""

import argparse
import json
import os
import re
import sys
import urllib.request


def api_get(url: str, token: str = "") -> dict:
    req = urllib.request.Request(url)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "halotv-bytv-ci")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode("utf-8"))


def parse_version(tag: str) -> tuple:
    """从 tag 中抽取数字版本，如 v5.0-halo -> (5,0)。"""
    nums = re.findall(r"\d+", tag)
    return tuple(int(n) for n in nums) if nums else (0,)


def pick_source_asset(release: dict, preferred: str = "") -> dict:
    assets = release.get("assets", [])
    if preferred:
        for a in assets:
            if a["name"] == preferred:
                return a
    # 回退：找 *-source.zip
    for a in assets:
        if a["name"].endswith("-source.zip"):
            return a
    raise RuntimeError("官方 release 中找不到 source.zip 资产")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--token", default=os.environ.get("GITHUB_TOKEN", ""))
    ap.add_argument("--output", default=os.environ.get("GITHUB_OUTPUT", ""))
    ap.add_argument("--notes-out", default="", help="release 正文单独写入文件，避免多行污染 GITHUB_OUTPUT")
    args = ap.parse_args()

    cfg = json.loads(open(args.config, encoding="utf-8").read())
    up = cfg["upstream"]
    fork = cfg["fork"]

    official = api_get(up["release_api"], args.token)
    off_tag = official.get("tag_name", "")
    off_ver = re.match(r"\d+(?:\.\d+)*", off_tag.lstrip("v"))
    off_ver = off_ver.group(0) if off_ver else "0"

    # 本仓库最新 release（可能 404 = 从未发布）
    has_new = True
    try:
        fork_api = f"https://api.github.com/repos/{fork['owner']}/{fork['repo']}/releases/latest"
        current = api_get(fork_api, args.token)
        cur_ver = re.match(r"\d+(?:\.\d+)*", current.get("tag_name", "").lstrip("v"))
        cur_ver = cur_ver.group(0) if cur_ver else "0"
        has_new = parse_version(off_ver) > parse_version(cur_ver)
    except Exception:
        # 本仓库还没有 release -> 视为需要构建
        has_new = True

    asset = pick_source_asset(official, up.get("source_asset", ""))
    notes = (official.get("body") or "").replace("\r", " ")

    out = {
        "has_new": "true" if has_new else "false",
        "version": off_ver,
        "tag": off_tag,
        "source_asset": asset["name"],
        "source_url": asset["browser_download_url"],
    }
    for k, v in out.items():
        print(f"{k}={v}")
        if args.output:
            with open(args.output, "a", encoding="utf-8") as f:
                f.write(f"{k}={v}\n")
    if args.notes_out:
        with open(args.notes_out, "w", encoding="utf-8") as f:
            f.write(official.get("body") or "")
        print(f"notes_written={args.notes_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
