#!/usr/bin/env python3
"""
HaloTV -> HaloTV-bytv 源码改造脚本。

职责：
  1. 解压官方 source.zip 到工作目录
  2. 改 applicationId（含 lite），保留 namespace 不变
  3. 改 HALO_CERT 为自有签名证书
  4. 把在线更新地址从官方仓库改到本仓库（GitHub Release 资产 + independent.json）
  5. 生成 independent.json（本仓库 Release 作为更新源）

用法：
  python transform.py --source <官方source.zip> --out <输出源码目录> \
      --config config/repo.json --version 5.0 --repo-owner OWNER --repo-name REPO \
      --tag v5.0-bytv --manifest-out <independent.json 路径>
"""

import argparse
import hashlib
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

# 需要参与文本替换的源码扩展名
TEXT_EXTS = {".kt", ".java", ".kts", ".xml", ".js", ".json", ".pro", ".properties", ".md", ".py"}


def load_config(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def unpack(source_zip: Path, out_dir: Path) -> Path:
    """解压 source.zip，返回源码根目录（自动识别是否带一层顶层目录）。"""
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(source_zip) as z:
        z.extractall(out_dir)
    # 官方 zip 可能直接是文件，也可能包了一层目录
    if (out_dir / "app" / "build.gradle.kts").exists():
        return out_dir
    candidates = [d for d in out_dir.iterdir()
                  if d.is_dir() and (d / "app" / "build.gradle.kts").exists()]
    if not candidates:
        raise RuntimeError("源码包中找不到 app/build.gradle.kts，源码结构异常")
    return candidates[0]


def iter_text_files(root: Path):
    for p in root.rglob("*"):
        if p.is_file() and p.suffix.lower() in TEXT_EXTS:
            # 跳过构建产物与 .gradle 缓存，避免污染
            rel = p.relative_to(root)
            if any(part in {"build", ".gradle", ".kotlin", ".git"} for part in rel.parts):
                continue
            yield p


def read_text(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return p.read_text(encoding="utf-8", errors="ignore")


def apply_replacements(src_root: Path, cfg: dict, owner: str, repo: str) -> dict:
    """对所有源码文件做字符串替换，返回每个文件命中的规则计数汇总。"""
    ident = cfg["identity"]
    old_main = ident["old_app_id"]
    old_lite = ident["old_lite_app_id"]
    new_main = ident["app_id"]
    new_lite = ident["lite_app_id"]
    cert = cfg["signing"]["cert_sha256"]

    gh = f"https://github.com/{owner}/{repo}"
    api = f"https://api.github.com/repos/{owner}/{repo}/releases/latest"
    downloads = f"{gh}/releases/download"          # 带 tag 的精确下载路径
    website = f"{gh}/releases/latest/download"     # 免 tag 的 latest 下载路径（供 independent.json/apk 主路径）

    upstream = cfg["upstream"]
    up_owner, up_repo = upstream["owner"], upstream["repo"]
    up_gh = f"https://github.com/{up_owner}/{up_repo}"
    up_api = f"https://api.github.com/repos/{up_owner}/{up_repo}/releases/latest"
    up_website = "https://halo-tv.pages.dev"

    # 顺序敏感：先长后短，先 lite 后主包名
    rules = [
        # --- 包名 ---
        (old_lite, new_lite),
        (old_main, new_main),
        # --- 签名证书：把官方所有已知证书替换为自有证书 ---
        ("ed28a19770dac5f926e7adf27224f05dd07d1a6dd54af89fc663bbcf102c41dd", cert),
        # --- 更新地址：API ---
        (up_api, api),
        # --- 更新地址：带 tag 的下载前缀（校验用，必须先于通用 releases 替换）---
        (f"{up_gh}/releases/download", downloads),
        # --- 更新地址：网站（independent.json 与 APK 主路径）---
        (up_website, website),
        # --- 更新地址：GitHub releases 页面 ---
        (up_gh, gh),
        # --- lite trustedPackage 里的裸 host/path 校验（无协议头）---
        # 把 pages.dev 分支的 host 改成 github 且路径指向本仓库 releases，
        # 再把官方 github 分支路径也指向本仓库；两行最终一致，可正常编译（重复条件无害）。
        ('u.host == "halo-tv.pages.dev" && u.path.startsWith("/updates/")',
         f'u.host == "github.com" && u.path.startsWith("/{owner}/{repo}/releases/download/")'),
        (f'u.path.startsWith("/{up_owner}/{up_repo}/releases/download/")',
         f'u.path.startsWith("/{owner}/{repo}/releases/download/")'),
        # --- 去掉 /updates/ 路径段：release 资产是平铺的，没有 updates/ 子目录 ---
        ('$WEBSITE/updates/', '$WEBSITE/'),
        ('WEBSITE + "/updates/', 'WEBSITE + "/'),
        (f'{website}/updates/', f'{website}/'),
        # --- 资产名模板变量：HaloTV-$version- / HaloTV-$last- ---
        ('HaloTV-$version-', 'HaloTV-bytv-$version-'),
        ('HaloTV-$last-', 'HaloTV-bytv-$last-'),
    ]

    # 资产名：任何 HaloTV-<具体版本号>-<flavor>.apk 都改成 HaloTV-bytv-<...>-<flavor>.apk
    # 主要覆盖测试文件里的 "HaloTV-3.0-lite.apk" 之类字面量
    asset_patterns = [
        (re.compile(r'HaloTV-(?!(?:bytv| \$|\$))([0-9][0-9.]*-(?:guard|standard|lite)\.apk)'),
         lambda m: f'HaloTV-bytv-{m.group(1)}'),
    ]

    stats = {}
    for p in iter_text_files(src_root):
        text = read_text(p)
        new = text
        for old, repl in rules:
            new = new.replace(old, repl)
        for pat, fn in asset_patterns:
            new = pat.sub(fn, new)
        if new != text:
            p.write_text(new, encoding="utf-8", newline="")
            stats[str(p.relative_to(src_root))] = 1
    return stats


def write_signing(src_root: Path, cfg: dict, keystore_b64: str, store_pw: str,
                  alias: str, key_pw: str) -> None:
    """把 CI Secrets 还原成 local/ 下的 keystore 与签名属性文件。"""
    import base64
    local = src_root / "local"
    local.mkdir(parents=True, exist_ok=True)
    jks = local / "whitelist.jks"
    jks.write_bytes(base64.b64decode(keystore_b64))
    props = (
        f"storeFile=whitelist.jks\n"
        f"storePassword={store_pw}\n"
        f"keyAlias={alias}\n"
        f"keyPassword={key_pw}\n"
    )
    (local / "independent-signing.properties").write_text(props, encoding="utf-8")


def gen_manifest(version: str, flavors: dict, owner: str, repo: str, tag: str,
                 notes: str, out: Path) -> None:
    """生成 independent.json：本仓库 Release 作为更新源。"""
    gh = f"https://github.com/{owner}/{repo}"
    packages = {}
    for flavor, info in flavors.items():
        packages[flavor] = {
            "versionCode": info["versionCode"],
            "minSdk": info["minSdk"],
            "sha256": info["sha256"],
            "github": f"{gh}/releases/download/{tag}/HaloTV-bytv-{version}-{flavor}.apk",
        }
    manifest = {
        "schema": 1,
        "version": version,
        "distribution": "independent",
        "notes": notes[:16000],
        "packages": packages,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True, help="官方 source.zip 路径")
    ap.add_argument("--out", required=True, help="解压并改造后的源码目录")
    ap.add_argument("--config", required=True, help="config/repo.json 路径")
    ap.add_argument("--version", required=True, help="版本号，如 5.0")
    ap.add_argument("--repo-owner", required=True)
    ap.add_argument("--repo-name", required=True)
    ap.add_argument("--tag", required=True, help="本仓库 release tag，如 v5.0-bytv")
    ap.add_argument("--notes", default="", help="release 说明，写入 independent.json")
    ap.add_argument("--manifest-out", default="", help="independent.json 输出路径（可空）")
    ap.add_argument("--keystore-b64", default="")
    ap.add_argument("--store-password", default="")
    ap.add_argument("--key-alias", default="")
    ap.add_argument("--key-password", default="")
    ap.add_argument("--flavor-info", default="",
                    help='JSON: {"guard":{"versionCode":421,"minSdk":21,"sha256":"..."},...}')
    args = ap.parse_args()

    cfg = load_config(Path(args.config))
    src_root = unpack(Path(args.source), Path(args.out))
    stats = apply_replacements(src_root, cfg, args.repo_owner, args.repo_name)

    if args.keystore_b64:
        write_signing(src_root, cfg, args.keystore_b64, args.store_password,
                      args.key_alias, args.key_password)

    print(f"[transform] 改造完成，源码目录: {src_root}")
    print(f"[transform] 命中替换的文件数: {len(stats)}")
    for f in sorted(stats)[:30]:
        print(f"  - {f}")

    if args.manifest_out and args.flavor_info:
        gen_manifest(args.version, json.loads(args.flavor_info), args.repo_owner,
                     args.repo_name, args.tag, args.notes, Path(args.manifest_out))
        print(f"[transform] 已生成 {args.manifest_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
