#!/usr/bin/env python3
"""
一次性生成 CI 签名 keystore，并输出需要配置的 GitHub Secrets / Variables。

用法：
  python scripts/make_keystore.py --out keys/whitelist.jks \
      --store-pass <密码> --alias halo --key-pass <密码> \
      --java <keytool 路径，可选>

生成后：
  - 把 base64 填入 Secret: SIGNING_KEYSTORE_B64
  - 把密码填入 Secret: SIGNING_STORE_PASSWORD / SIGNING_KEY_PASSWORD
  - 把别名填入 Secret: SIGNING_KEY_ALIAS
  - 把证书指纹填入 Variable: SIGNING_CERT_SHA256（同时必须写回 config/repo.json 的 signing.cert_sha256）
  - 把包名填入 Variable: APP_ID / LITE_APP_ID
"""

import argparse
import base64
import hashlib
import subprocess
import sys
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="keys/whitelist.jks")
    ap.add_argument("--store-pass", required=True)
    ap.add_argument("--alias", default="halo")
    ap.add_argument("--key-pass", required=True)
    ap.add_argument("--java", default="keytool")
    args = ap.parse_args()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        print(f"keystore 已存在，跳过生成: {out}", file=sys.stderr)
    else:
        cmd = [
            args.java, "-genkeypair",
            "-alias", args.alias,
            "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
            "-keystore", str(out),
            "-storepass", args.store_pass,
            "-keypass", args.key_pass,
            "-dname", "CN=HaloTV bytv, OU=HaloTV, O=HaloTV, L=NA, ST=NA, C=CN",
        ]
        subprocess.run(cmd, check=True)
        print(f"已生成 keystore: {out}")

    # 读取证书 SHA-256 指纹
    listed = subprocess.run(
        [args.java, "-list", "-v", "-keystore", str(out),
         "-storepass", args.store_pass, "-alias", args.alias],
        check=True, capture_output=True, text=True,
    ).stdout
    fp = ""
    for line in listed.splitlines():
        if "SHA256:" in line:
            fp = line.split("SHA256:")[-1].strip().replace(":", "").lower()
            break
    if not fp:
        print("未能解析证书 SHA-256，请手动运行 keytool -list -v 检查", file=sys.stderr)
        return 1

    b64 = base64.b64encode(out.read_bytes()).decode("ascii")

    print("\n===== 需要配置的 GitHub Secrets =====")
    print(f"SIGNING_KEYSTORE_B64 = <下方 base64 全文>")
    print(f"SIGNING_STORE_PASSWORD = {args.store_pass}")
    print(f"SIGNING_KEY_ALIAS = {args.alias}")
    print(f"SIGNING_KEY_PASSWORD = {args.key_pass}")
    print("\n===== 需要配置的 GitHub Variables =====")
    print(f"SIGNING_CERT_SHA256 = {fp}")
    print(f"APP_ID = com.bytv.launcher")
    print(f"LITE_APP_ID = com.bytv.launcher")
    print("\n===== 同时写回 config/repo.json =====")
    print(f'signing.cert_sha256 = "{fp}"')
    print("\n===== SIGNING_KEYSTORE_B64 全文（复制全部）=====")
    print(b64)
    return 0


if __name__ == "__main__":
    sys.exit(main())
