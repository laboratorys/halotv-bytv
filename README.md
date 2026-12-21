# HaloTV-bytv 自动构建与发布

从官方 `Null9797/halo-tv` 拉取源码，改成白名单包名 `com.bytv.launcher`，重签名，
把在线更新源指向本仓库 Release，构建 `guard / standard / lite` 三包并发布。

## 解决的问题

小米电视固件按包名白名单拦截 HOME 桌面。`HaloTV` 原包名 `app.halotv.launcher`
不在白名单，即使设为默认桌面也会被系统跳过（落到 FallbackHome 黑屏）。
改成白名单包名 `com.bytv.launcher` 后，`set-home-activity` 生效、开机零闪。

## 目录结构

```
.
├── .github/workflows/build.yml   # 主工作流：检测→构建→发布→清理
├── config/repo.json              # 唯一需要按实际情况修改的配置
├── scripts/
│   ├── transform.py              # 源码改造（包名/更新地址/签名）
│   ├── check_release.py          # 检测官方是否有新版本
│   └── make_keystore.py          # 一次性生成签名 keystore
├── keys/                         # 本地 keystore（已被 .gitignore 排除）
└── README.md
```

## 一次性配置（很重要）

### 1. 决定签名证书并固定下来

**签名证书一旦发布就不能再换**，否则 TV 上的旧版本无法覆盖更新（会报签名不一致）。
沿用现有证书 `a2fa632d…c4398` 的代表已完成第一步；若重新生成：

```bash
python scripts/make_keystore.py \
  --out keys/whitelist.jks \
  --store-pass 你的密码 --alias halo --key-pass 你的密码 \
  --java "C:/Users/ponbo/Desktop/HaloTV-5.0-build-tools/jdk-21/bin/keytool.exe"
```

脚本会输出需要配置的 Secrets/Variables 和证书指纹。

### 2. 编辑 config/repo.json

- `fork.owner` / `fork.repo` 改成你的 GitHub 用户名和仓库名。
- `signing.cert_sha256` 必须与签名证书指纹一致。

### 3. 在 GitHub 仓库配置 Secrets（Settings → Secrets and variables → Actions）

Secrets：
| 名称 | 值 |
|---|---|
| `SIGNING_KEYSTORE_B64` | keystore 文件的 base64 全文 |
| `SIGNING_STORE_PASSWORD` | keystore 密码 |
| `SIGNING_KEY_ALIAS` | 别名（默认 halo） |
| `SIGNING_KEY_PASSWORD` | 私钥密码 |

Variables：
| 名称 | 值 |
|---|---|
| `SIGNING_CERT_SHA256` | 证书 SHA-256（无冒号小写） |
| `APP_ID` | `com.bytv.launcher` |
| `LITE_APP_ID` | `com.bytv.launcher` |

### 4. 推送到 GitHub

```bash
git init
git add .
git commit -m "init halotv-bytv ci"
git remote add origin https://github.com/<你的用户名>/halotv-bytv.git
git push -u origin main
```

## 触发方式

- **自动**：每小时第 17 分钟检测官方 latest release。若版本高于本仓库最新版，
  自动构建并发布；无新版本则跳过（不产生构建）。
- **手动**：Actions → Build HaloTV-bytv → Run workflow
  - 填 `version`（如 `5.0`）可强制指定版本构建；
  - 勾选 `force` 可无视版本比较强制重建。

## 产物

每次发布包含（tag 形如 `v5.0-bytv`）：

| 文件 | 说明 |
|---|---|
| `HaloTV-bytv-5.0-guard.apk` | 守护版（无 HOME 声明，靠无障碍接管） |
| `HaloTV-bytv-5.0-standard.apk` | 标准版（声明 HOME，本场景使用） |
| `HaloTV-bytv-5.0-lite.apk` | 精简版（`com.bytv.launcher`，与标准/守护版互斥安装） |
| `independent.json` | 更新清单，APK 下载字段指向本 Release 的附件直链 |
| `SHA256SUMS.txt` | 所有产物校验和 |
| `HaloTV-5.0-source.zip` | 官方原版源码，方便回溯 |

> 产物发布分两处：**全部产物作为 CNB Release 附件**按 tag 保留（历史版本可回溯），
> 另把 `independent.json` 单独推到 CNB `main` 分支作为 TV 端固定检测入口。
> APK 不再放到 raw 分支。

## TV 端在线更新如何生效

改造后，TV 上的 HaloTV 更新源指向 CNB：

- 固定地址读清单：`https://cnb.cool/libs_repo/halotv-bytv/-/git/raw/main/independent.json`；
- 清单里 `packages.<flavor>.github` 是 CNB Release 附件直链
  （`https://cnb.cool/.../-/releases/download/<tag>/<file>.apk`，可匿名下载）；
  TV 端优先用该直链下载 APK，raw 路径仅作兜底；
- 按 flavor 用清单里的 sha256 / versionCode 校验；versionCode 由 CI **从实际 APK 读取**，不再硬编码，
  避免"有新版却提示无更新"；
- 签名校验要求 APK 与已安装版本同签名（就是上面固定的证书）。

CNB 不支持匿名的 `latest` 软 tag / latest-release API，因此清单必须留在固定 raw 地址；
APK 下载才走带 tag 的 Release 直链。

## Workflow 记录清理

`cleanup` job 在每次构建后删除本仓库超过最近 8 条的旧运行记录，避免积累过多。
依赖 `actions: write` 权限（workflow 已声明）。

> 注意：GitHub 对公开仓库定时工作流长期不活跃（60 天）会自动停用，届时手动 Run 一次即可恢复。

## 改名映射（transform.py 内部规则）

| 官方 | bytv |
|---|---|
| `app.halotv.launcher.lite` | `com.bytv.launcher`（与标准/守护版同名，进白名单） |
| `app.halotv.launcher` | `com.bytv.launcher` |
| `app.orchard.tv`（namespace/类名） | 保持不变 |
| `HaloTV-5.0-guard.apk` | `HaloTV-bytv-5.0-guard.apk` |
| `api.github.com/repos/Null9797/halo-tv` | `api.github.com/repos/<owner>/<repo>` |
| `halo-tv.pages.dev` | `https://github.com/<owner>/<repo>/releases/latest/download` |
