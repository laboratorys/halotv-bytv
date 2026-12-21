#!/usr/bin/env python3
"""在 CNB 上创建/更新 Release 并上传附件（供 GitHub Actions 调用）。

设计要点：
  - 用 CNB OpenAPI（Bearer TOKEN），不依赖 cnb CLI，CI 里零额外安装。
  - 幂等：同 tag 的 Release 已存在则复用，同名附件按 overwrite 覆盖，
    这样"版本修复重建"能自愈，不会因重复发布失败。
  - 附件走三步：取上传地址 -> PUT 到预签名 URL -> POST verify_url 确认。

API（见 https://api.cnb.cool/swagger.json）：
  POST /{repo}/-/releases                                  创建 Release
  GET  /{repo}/-/releases/tags/{tag}                       按 tag 查 Release
  POST /{repo}/-/releases/{id}/asset-upload-url            取附件上传地址
  PUT  <upload_url>                                        上传字节
  POST /{repo}/-/releases/{id}/asset-upload-confirmation/{token}/{asset_path}?ttl=0

用法：
  python cnb_release.py --repo libs_repo/halotv-bytv --token "$CNB_TOKEN" \
      --tag v5.2-bytv --name "HaloTV-bytv 5.2" --target main \
      --body-file release_notes.txt \
      --asset artifacts/HaloTV-bytv-5.2-standard.apk \
      --asset artifacts/independent.json
"""

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://api.cnb.cool"


def request(method: str, path: str, token: str, body: dict = None,
            raw: bytes = None, headers: dict = None, expect: int = None):
    url = path if path.startswith("http") else API + path
    data = raw
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Accept", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if body is not None:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            payload = r.read()
            status = r.status
    except urllib.error.HTTPError as e:
        payload = e.read()
        status = e.code
    if expect is not None and status != expect:
        raise RuntimeError(f"{method} {url} -> HTTP {status}: {payload[:400]!r}")
    try:
        parsed = json.loads(payload) if payload else {}
    except (ValueError, UnicodeDecodeError):
        parsed = {}
    if status >= 400:
        raise RuntimeError(f"{method} {url} -> HTTP {status}: {str(parsed)[:400]}")
    return status, parsed


def unwrap(data: dict):
    """CNB OpenAPI 常把真正结果放在 data 字段。"""
    if isinstance(data, dict) and "data" in data:
        return data["data"]
    return data


def find_release_by_tag(repo: str, tag: str, token: str):
    status, data = request("GET", f"/{repo}/-/releases/tags/{urllib.parse.quote(tag)}",
                           token, expect=200)
    return unwrap(data)


def create_release(repo: str, tag: str, name: str, body: str, token: str, target: str):
    payload = {
        "tag_name": tag,
        "name": name,
        "body": body[:16000],
        "draft": False,
        "prerelease": False,
        "make_latest": "true",
        # CNB 实际要求必填（swagger 未标注 required），值为目标分支名或 commit hash
        "target_commitish": target,
    }
    status, data = request("POST", f"/{repo}/-/releases", token, body=payload, expect=201)
    return unwrap(data)


def ensure_release(repo: str, tag: str, name: str, body: str, token: str, target: str):
    try:
        rel = find_release_by_tag(repo, tag, token)
        if rel and rel.get("id"):
            print(f"[cnb-release] 复用已有 Release: {tag} (id={rel['id']})")
            return rel
    except RuntimeError as e:
        print(f"[cnb-release] 未找到已有 Release，将创建: {e}")
    rel = create_release(repo, tag, name, body, token, target)
    print(f"[cnb-release] 已创建 Release: {tag} (id={rel.get('id')})")
    return rel


def upload_asset(repo: str, release_id: str, path: Path, token: str, ttl: int = 0):
    size = path.stat().st_size
    status, data = request(
        "POST", f"/{repo}/-/releases/{release_id}/asset-upload-url", token,
        body={"asset_name": path.name, "size": size, "overwrite": True, "ttl": ttl},
        expect=201,
    )
    info = unwrap(data)
    upload_url = info.get("upload_url")
    verify_url = info.get("verify_url")
    if not upload_url or not verify_url:
        raise RuntimeError(f"上传地址响应缺字段: {str(info)[:400]}")

    # 预签名地址上传字节（不带 Bearer，避免预签名 URL 校验头冲突）
    request("PUT", upload_url, "", raw=path.read_bytes(),
            headers={"Content-Type": "application/octet-stream"}, expect=200)

    # verify_url 形如 /{repo}/-/releases/{id}/asset-upload-confirmation/{token}/{asset_path}
    # 用 swagger 定义的确认端点重建，避免依赖 verify_url 是否含 host/查询串。
    marker = "/asset-upload-confirmation/"
    if marker in verify_url:
        tail = verify_url.split(marker, 1)[1].lstrip("/")
        upload_token, _, asset_path = tail.partition("/")
        confirm_path = (
            f"/{repo}/-/releases/{release_id}/asset-upload-confirmation/"
            f"{urllib.parse.quote(upload_token, safe='')}/{urllib.parse.quote(asset_path, safe='')}"
        )
    else:
        confirm_path = verify_url
    request("POST", f"{confirm_path}?ttl={ttl}", token, expect=200)
    print(f"[cnb-release] 已上传附件: {path.name} ({size} bytes)")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True, help="组织/仓库，如 libs_repo/halotv-bytv")
    ap.add_argument("--token", required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--body-file", default="")
    ap.add_argument("--body", default="")
    ap.add_argument("--target", default="main", help="target_commitish，目标分支名或 commit hash（CNB 必填）")
    ap.add_argument("--asset", action="append", default=[], help="可重复指定附件路径")
    ap.add_argument("--ttl", type=int, default=0, help="附件保留天数，0=永久")
    args = ap.parse_args()

    token = args.token.strip()
    body = args.body
    if args.body_file and Path(args.body_file).exists():
        body = Path(args.body_file).read_text(encoding="utf-8")

    rel = ensure_release(args.repo, args.tag, args.name, body, token, args.target)
    release_id = str(rel.get("id") or "")
    if not release_id:
        raise RuntimeError(f"Release 响应无 id: {str(rel)[:400]}")

    for asset in args.asset:
        p = Path(asset)
        if not p.is_file():
            raise RuntimeError(f"附件不存在: {p}")
        upload_asset(args.repo, release_id, p, token, args.ttl)

    print(f"[cnb-release] 完成: https://cnb.cool/{args.repo}/-/releases/tag/{args.tag}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print(f"[cnb-release] 失败: {e}", file=sys.stderr)
        sys.exit(1)
