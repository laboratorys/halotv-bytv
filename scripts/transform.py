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
    """解压 source.zip 到 out_dir，保证 out_dir 本身就是源码根目录。

    官方 source.zip 有时平铺（如 5.x），有时多包一层顶层目录（如 6.0 的
    HaloTV-6.0-498-329/）。workflow 后续步骤写死 work/source 路径，因此这里
    必须把顶层目录内容上移到 out_dir，而不是返回子目录。
    """
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(source_zip) as z:
        z.extractall(out_dir)
    if (out_dir / "app" / "build.gradle.kts").exists():
        return out_dir
    candidates = [d for d in out_dir.iterdir()
                  if d.is_dir() and (d / "app" / "build.gradle.kts").exists()]
    if not candidates:
        raise RuntimeError("源码包中找不到 app/build.gradle.kts，源码结构异常")
    root = candidates[0]
    for item in root.iterdir():
        shutil.move(str(item), str(out_dir / item.name))
    root.rmdir()
    return out_dir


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
    """对所有源码文件做字符串替换，返回每个文件命中的规则计数汇总。

    更新/下载统一走 CNB raw 直链（用户选择「只用 CNB」）：
      WEBSITE = https://{cnb.host}/{cnb.owner}/{cnb.repo}/-/git/raw/{cnb.branch}
    APK 主路径拼成 $WEBSITE/HaloTV-bytv-{version}-{flavor}.apk（去掉了 /updates/）。
    independent.json 下载字段也指向同一 CNB raw 前缀。
    """
    ident = cfg["identity"]
    old_main = ident["old_app_id"]
    old_lite = ident["old_lite_app_id"]
    new_main = ident["app_id"]
    new_lite = ident["lite_app_id"]
    cert = cfg["signing"]["cert_sha256"]

    cnb = cfg["cnb"]
    cnb_host = cnb["host"]
    cnb_owner = cnb["owner"]
    cnb_repo = cnb["repo"]
    cnb_branch = cnb["branch"]
    # TV 端 WEBSITE 常量：CNB raw 基址，仅 independent.json 放此处（更新检测固定入口）
    website = f"https://{cnb_host}/{cnb_owner}/{cnb_repo}/-/git/raw/{cnb_branch}"
    # APK 已全部发布到 CNB Release 附件，下载直链形如：
    #   https://<host>/<owner>/<repo>/-/releases/download/<tag>/<file>
    # 固定 tag 直链可匿名下载（latest 软 tag 不被 CNB 支持）。
    release_download_prefix = (
        f"https://{cnb_host}/{cnb_owner}/{cnb_repo}/-/releases/download/"
    )
    # RELEASES_PAGE 供源码里 mirrors 校验/展示使用。源码原文为 up_gh + "/releases"，
    # 这里给不含 /releases 的仓库基址，替换后自然得到正确的 /-/releases 结尾。
    releases_page = f"https://{cnb_host}/{cnb_owner}/{cnb_repo}/-"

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
        # --- 更新地址：API（GitHub API 备路径）改为 CNB raw 基址 ---
        # 官方 readLatestRelease() 读 JSON 后校验 browser_download_url 前缀为
        # https://github.com/Null9797/halo-tv/releases/download/ —— 这条校验下面会改成 CNB。
        (up_api, f"{website}/independent.json"),
        # --- 更新地址：网站（independent.json 与 APK 主路径）---
        (up_website, website),
        # --- 更新地址：GitHub releases 页面（mirror 校验 / 展示）---
        (up_gh, releases_page),
        # --- mirror 校验：independent.json 的 github 字段现在是 CNB Release
        # 附件直链，把校验前缀从 RELEASES_PAGE/download/ 改成 release 下载前缀，
        # 使该直链能通过校验成为有效下载源 ---
        ('it.startsWith("$RELEASES_PAGE/download/") && it.endsWith("/$file")',
         f'it.startsWith("{release_download_prefix}") && it.endsWith("/$file")'),
        # --- 主下载 URL：原来拼 "$WEBSITE/$file"（指向 raw 的 APK，已不存在），
        # 改为优先用 manifest 的 github 字段（release 直链），校验失败才回退 raw ---
        ('Release(version, "$WEBSITE/updates/$file", json.optString("notes").take(16_000), mirror, sha, code,',
         'Release(version, mirror ?: "$WEBSITE/updates/$file", json.optString("notes").take(16_000), mirror, sha, code,'),
        # lite：主 URL 改由 github(release 直链) 提供，raw 路径降级为兜底放第二位
        ('val urls = arrayListOf(LiteReleasePolicy.WEBSITE + "/updates/HaloTV-$version-lite.apk")\n        asset.optString("github").takeIf(LiteReleasePolicy::trustedPackage)?.let { urls.add(it) }',
         'val urls = arrayListOf<String>()\n        asset.optString("github").takeIf(LiteReleasePolicy::trustedPackage)?.let { urls.add(it) }\n        urls.add(LiteReleasePolicy.WEBSITE + "/updates/HaloTV-$version-lite.apk")'),
        # --- lite trustedPackage 里的裸 host/path 校验（无协议头）---
        # 改成 CNB host + /-/releases/download/ 路径前缀，允许 release 附件直链。
        ('u.host == "halo-tv.pages.dev" && u.path.startsWith("/updates/")',
         f'u.host == "{cnb_host}" && u.path.startsWith("/{cnb_owner}/{cnb_repo}/-/releases/download/")'),
        (f'u.host == "github.com" && u.path.startsWith("/{up_owner}/{up_repo}/releases/download/")',
         f'u.host == "{cnb_host}" && u.path.startsWith("/{cnb_owner}/{cnb_repo}/-/releases/download/")'),
        # --- 去掉 /updates/ 路径段：CNB raw 文件平铺在分支根目录 ---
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
    """把 CI Secrets 还原成 local/ 下的 keystore 与签名属性文件。

    注意：make_keystore.py 用 JDK 21 的 keytool 生成，默认格式是 PKCS12（虽然扩展名
    叫 .jks）。PKCS12 的私钥密码必须与 store 密码相同，否则 AGP 在 :lite:packageRelease
    读私钥时会抛 "Given final block not properly padded"。

    GitHub 上单独配置的 SIGNING_KEY_PASSWORD 一旦与 SIGNING_STORE_PASSWORD 不一致
    （复制时多带空格/换行、手误等），就会触发该错误。这里统一让 keyPassword 跟随
    storePassword——这份 keystore 生成时两者本就相同，因此不影响正确性，同时消除
    Secret 配错导致构建失败的风险。
    """
    import base64
    local = src_root / "local"
    local.mkdir(parents=True, exist_ok=True)
    jks = local / "whitelist.jks"
    jks.write_bytes(base64.b64decode(keystore_b64))

    # PKCS12 要求 key 密码 == store 密码；忽略外部传入的 key_pw，避免其配错。
    effective_key_pw = store_pw
    props = (
        f"storeFile=whitelist.jks\n"
        f"storePassword={store_pw}\n"
        f"keyAlias={alias}\n"
        f"keyPassword={effective_key_pw}\n"
    )
    (local / "independent-signing.properties").write_text(props, encoding="utf-8")


def gen_manifest(version: str, flavors: dict, owner: str, repo: str, tag: str,
                 notes: str, out: Path, cfg: dict = None) -> None:
    """生成 independent.json：manifest 走 raw 固定地址，APK 走 CNB Release 附件直链。"""
    if cfg and "cnb" in cfg:
        cnb = cfg["cnb"]
        base = (f"https://{cnb['host']}/{cnb['owner']}/{cnb['repo']}"
                f"/-/releases/download/{tag}")
    else:
        base = f"https://github.com/{owner}/{repo}/releases/download/{tag}"
    packages = {}
    for flavor, info in flavors.items():
        packages[flavor] = {
            "versionCode": info["versionCode"],
            "minSdk": info["minSdk"],
            "sha256": info["sha256"],
            # 字段名保留 "github"（源码 readWebsiteRelease 读的就是这个 key），
            # 值为 CNB Release 附件直链（可匿名下载）；TV 端已改为优先用此字段下载。
            "github": f"{base}/HaloTV-bytv-{version}-{flavor}.apk",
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
                     args.repo_name, args.tag, args.notes, Path(args.manifest_out), cfg)
        print(f"[transform] 已生成 {args.manifest_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
