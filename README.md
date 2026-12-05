# OpenWrt / ImmortalWrt 25.12 自定义 APK 软件源

基于 **GitHub Actions + GitHub Pages** 自动聚合多个 GitHub 开源项目 Release 中的 `.apk` 包，使用 **apk-tools 3.x** 生成并签名 `packages.adb` 索引的静态软件源模板。

- **目标系统**：ImmortalWrt / OpenWrt 25.12（`x86/64`，仅收录 `x86_64` 与 `noarch` 包）
- **包管理器**：`apk-tools 3.x`（apk v3 `packages.adb` 索引，非 opkg `Packages.gz`，亦非 apk v2 `APKINDEX.tar.gz`）
- **签名算法**：ECDSA P-256（`prime256v1`），私钥仅存于 GitHub Actions Secret，公钥 `.pem` 随 Pages 站点发布
- **安全与容错机制**：
  - 按每个 `.apk` 内部 ADB 元数据校验包名、架构与完整性，自动规范文件名为 `<name>-<version>.apk`（避免因 GitHub Release 资产名带后缀或 `~` 转义导致路由器下载 404）；
  - 每次构建完成后自动在隔离环境用公钥对生成的 `packages.adb` 执行严格验签（不使用 `--allow-untrusted`）及全量 `apk fetch` 校验；
  - 任一上游抓取、校验或签名失败时立即终止构建，不触发 `deploy` Job，确保线上已有 Pages 源不被残缺索引覆盖。

---

## 当前收录的上游项目

规则声明在 [`sources.json`](sources.json) 中，默认仅追踪正式版（`include_prerelease: false`）：

| 上游仓库 | 收录包名 | 架构 | 说明 |
| --- | --- | --- | --- |
| [`dl12345/mwan3`](https://github.com/dl12345/mwan3) | `mwan3` | `x86_64` | mwan3 nftables 移植版（OpenWrt 25.12） |
| [`dl12345/luci-app-mwan3`](https://github.com/dl12345/luci-app-mwan3) | `luci-app-mwan3` | `noarch` | mwan3 nftables 移植版 LuCI 界面 |
| [`stackia/rtp2httpd`](https://github.com/stackia/rtp2httpd) | `rtp2httpd`、`luci-app-rtp2httpd`、`luci-i18n-rtp2httpd-zh-cn` | `x86_64` / `noarch` | rtp2httpd 核心、LuCI 界面与简体中文语言包 |
| [`timsaya/openwrt-bandix-plus`](https://github.com/timsaya/openwrt-bandix-plus) | `bandix-plus` | `x86_64` | Bandix Plus 多接口流量监控核心服务 |
| [`timsaya/luci-app-bandix-plus`](https://github.com/timsaya/luci-app-bandix-plus) | `luci-app-bandix-plus`、`luci-i18n-bandix-plus-zh-cn` | `noarch` | Bandix Plus LuCI 界面与简体中文语言包 |

---

## 目录结构

```text
.
├── .github/workflows/build-feed.yml   # 定时 / 手动 / 配置变更触发的构建与 Pages 发布工作流
├── keys/                              # 可选：存放公钥 customfeed.pem（供构建时交叉核对）
├── scripts/
│   ├── fetch_packages.py              # GitHub Releases API 抓取与大小/SHA-256 校验（支持压缩包提取）
│   ├── build_feed.sh                  # 总控构建脚本（自动调用本机或 alpine:edge 容器内的 apk-tools 3.x）
│   └── generate_site.py               # 生成站点 manifest.json 与 index.html
└── sources.json                       # 声明式上游源与资产匹配配置
```

发布到 GitHub Pages 后的静态目录结构如下（便于未来新增 `aarch64_generic/` 等架构）：

```text
https://<OWNER>.github.io/<REPO>/
├── index.html                         # 包列表、上游版本与更新时间展示页
├── manifest.json                      # 机器可读的包清单与 SHA-256 元数据
├── customfeed.pem                     # 路由器用 ECDSA P-256 公钥
└── x86_64/
    ├── packages.adb                   # 已签名的 apk v3 索引
    └── <name>-<version>.apk           # 规范化命名的 .apk 包文件
```

---

## 一、部署前准备：生成密钥并配置 GitHub Secret 与 Pages

### 1. 本地生成 ECDSA P-256 密钥对

在本地终端执行（请勿在仓库目录内直接保留私钥，或生成后立即移走/删除）：

```bash
# 生成 ECDSA P-256 (prime256v1) 私钥
openssl ecparam -name prime256v1 -genkey -noout -out /tmp/customfeed.key
chmod 600 /tmp/customfeed.key

# 导出对应的公钥
openssl pkey -in /tmp/customfeed.key -pubout -out /tmp/customfeed.pem
```

> **安全提示**：绝不要将 `/tmp/customfeed.key` 提交到 Git 仓库（`.gitignore` 已屏蔽 `*.key` 等常见私钥后缀）。

### 2. 配置 GitHub Actions Secret

1. 将本仓库推送到你的 GitHub 账号下（例如 `https://github.com/<OWNER>/<REPO>`）。
2. 打开仓库页面：**Settings → Secrets and variables → Actions → New repository secret**。
3. 创建 Secret：
   - **Name**：`APK_SIGN_KEY`
   - **Secret**：粘贴 `/tmp/customfeed.key` 的完整内容（包含 `-----BEGIN EC PRIVATE KEY-----` 与 `-----END EC PRIVATE KEY-----`）。
4. （可选）如果你希望在仓库内公开留存公钥并在每次构建时自动核对私钥与公钥是否匹配，可将 `/tmp/customfeed.pem` 复制到 `keys/customfeed.pem` 后提交；即便不提交，构建脚本也会自动从 `APK_SIGN_KEY` 导出 `customfeed.pem` 并发布到站点根目录。
5. 妥善备份 `/tmp/customfeed.key` 到密码管理器后，删除本地临时私钥文件。

### 3. 启用 GitHub Pages 并首次构建

1. 打开仓库页面：**Settings → Pages**。
2. 在 **Build and deployment → Source** 中选择 **GitHub Actions**。
3. 打开 **Actions → Build and Deploy APK Feed → Run workflow** 手动触发首次构建。
4. 构建并部署成功后，访问 `https://<OWNER>.github.io/<REPO>/` 即可看到包清单页面、公钥与 `x86_64/packages.adb`。

---

## 二、路由器端配置（ImmortalWrt / OpenWrt 25.12）

将下方命令中的 `<OWNER>` 与 `<REPO>` 替换为你的 GitHub 用户名和仓库名：

### 1. 下载公钥到 `/etc/apk/keys/`

```sh
FEED_URL="https://<OWNER>.github.io/<REPO>"

wget -O /etc/apk/keys/customfeed.pem "${FEED_URL}/customfeed.pem"
chmod 644 /etc/apk/keys/customfeed.pem
```

### 2. 配置自定义软件源

推荐使用 **`@customfeed` 仓库标签**（原因见下一节版本冲突说明）：

```sh
echo "@customfeed ${FEED_URL}/x86_64/packages.adb" > /etc/apk/repositories.d/customfeeds.list
```

### 3. 刷新索引并验证签名

```sh
apk update
```

正常情况下输出会显示自定义源已通过公钥验签加载，无需任何 `--allow-untrusted` 参数。验证包列表：

```sh
apk search -v 'mwan3*' 'rtp2httpd*' 'bandix-plus*'
```

按需安装（使用 `@customfeed` 指定从本源安装并锁定来源）：

```sh
apk add \
  mwan3@customfeed \
  luci-app-mwan3@customfeed \
  rtp2httpd@customfeed \
  luci-app-rtp2httpd@customfeed \
  luci-i18n-rtp2httpd-zh-cn@customfeed \
  bandix-plus@customfeed \
  luci-app-bandix-plus@customfeed \
  luci-i18n-bandix-plus-zh-cn@customfeed
```

---

## 三、处理 `luci-app-rtp2httpd` 版本冲突（`3.17.x` vs 官方 `26.298.x`）

### 冲突原因

ImmortalWrt 25.12 官方 LuCI 源采用日期版本号（如 `26.298.xxxxx`），而 `stackia/rtp2httpd` 上游发布的 `luci-app-rtp2httpd`（`3.17.x-r1`）与 `luci-i18n-rtp2httpd-zh-cn`（`3.17.x`）采用语义化版本号。

在 `apk` 的版本比较规则下，`26.298.x > 3.17.x`：
- 若直接以无标签方式添加本源，执行 `apk add luci-app-rtp2httpd` 或 `apk upgrade` 时，`apk` 会优先选择官方源的 `26.298.x` 覆盖本源的 `3.17.x`；
- （注：`dl12345/luci-app-mwan3` 使用 `26.999.3.6.12-r1`，刻意高于官方日期版本，因此不受此影响。）

### 推荐处理方案（已基于 `apk-tools 3.x` 实测验证）

#### 方案 A（推荐）：使用 `@customfeed` 仓库标签

在 `/etc/apk/repositories.d/customfeeds.list` 中仅写入带标签的地址：

```text
@customfeed https://<OWNER>.github.io/<REPO>/x86_64/packages.adb
```

然后以 `@customfeed` 后缀安装：

```sh
apk add rtp2httpd@customfeed luci-app-rtp2httpd@customfeed luci-i18n-rtp2httpd-zh-cn@customfeed
```

**实测行为**：
- `/etc/apk/world` 会记录 `luci-app-rtp2httpd@customfeed` 和 `luci-i18n-rtp2httpd-zh-cn@customfeed`；
- 即使官方源存在 `26.298.x`，日常执行 `apk upgrade` **不会**跳转到官方 `26.298.x`；
- 当上游 `stackia/rtp2httpd` 发布新版（如 `3.17.2-r1 → 3.17.3-r1`）后，`apk upgrade` 会**自动升级**到 `@customfeed` 中的最新版本；
- 额外收益：未显式加 `@customfeed` 的所有其他系统包完全不受本源干扰，隔离最干净。

#### 方案 B（备选）：无标签源 + 版本上限约束

如果你希望在命令行不写 `@customfeed`（或希望 LuCI 网页「系统 → 软件包」直接可见并默认搜索本源），可以写入无标签地址：

```text
https://<OWNER>.github.io/<REPO>/x86_64/packages.adb
```

并仅对版本号低于官方日期号的两个包加上 `<20` 上限约束（注意单引号防止 shell 解析 `<`）：

```sh
apk add rtp2httpd 'luci-app-rtp2httpd<20' 'luci-i18n-rtp2httpd-zh-cn<20'
```

**实测行为**：`apk` 会排除官方 `26.xxx` 版本，仅在 `<20` 的 `3.x` 系列内正常升级。

#### 方案 C（取舍方案）：仅核心包走自定义源

若不介意官方 LuCI 页面略滞后于上游新增选项，也可只安装 `rtp2httpd@customfeed`，而 `luci-app-rtp2httpd` 与 `luci-i18n-rtp2httpd-zh-cn` 继续跟随 ImmortalWrt 官方源。

---

## 四、将 `/etc/apk/world` 中的本地包钉选（`><Q1...`）平滑迁移到自定义源

此前如果你是通过 `apk add --allow-untrusted ./xxx.apk` 手动安装本地包，`/etc/apk/world` 中会留下类似如下的哈希校验钉选：

```text
mwan3><Q1xxxxxxxxxxxxxxxxxxxxxxxxxxx=
luci-app-mwan3><Q1xxxxxxxxxxxxxxxxxxxxxxxxxxx=
bandix-plus><Q1xxxxxxxxxxxxxxxxxxxxxxxxxxx=
```

带 `><Q1...` 的条目会永久锁定在当时的本地文件校验值，导致 `apk upgrade` 无法自动升级。按以下步骤可在**不卸载软件、不丢失 `/etc/config/*` 配置**的前提下平滑迁移：

```sh
# 1. 备份当前 /etc/apk/world，并查看已有本地钉选条目
cp /etc/apk/world /etc/apk/world.bak
grep '><Q1' /etc/apk/world

# 2. 确保已完成「二、路由器端配置」（下载公钥、写入 customfeeds.list）并刷新索引
apk update

# 3. 对你实际已安装的包执行原地替换（根据你的路由器实际列表增删包名）
#    经 apk-tools 3.x 实测，该命令会自动将 world 中的 pkg><Q1... 替换为 pkg@customfeed，
#    若自定义源有更新版本也会一并升级，且不会删除 /etc/config/ 下的配置文件。
apk add -u \
  mwan3@customfeed \
  luci-app-mwan3@customfeed \
  rtp2httpd@customfeed \
  luci-app-rtp2httpd@customfeed \
  luci-i18n-rtp2httpd-zh-cn@customfeed \
  bandix-plus@customfeed \
  luci-app-bandix-plus@customfeed \
  luci-i18n-bandix-plus-zh-cn@customfeed

# 4. 确认相关包的 ><Q1... 钉选已清除，且模拟升级行为符合预期
grep '><Q1' /etc/apk/world || echo "No local hash pins left"
apk upgrade --simulate
```

> 若第 4 步中 `grep '><Q1' /etc/apk/world` 仍有不想受本源管理的其他本地包（例如 OpenClash），它们不会被上述命令影响。

---

## 五、扩展与维护指南

### 1. 新增上游 GitHub Release 项目

直接编辑 [`sources.json`](sources.json)，在 `architectures.x86_64.sources` 中新增对象即可：

```json
{
  "id": "example-pkg",
  "repo": "owner/repo",
  "include_prerelease": false,
  "tag": null,
  "tag_pattern": null,
  "description": "Example package",
  "assets": [
    {
      "package": "example-pkg",
      "pattern": "^example-pkg-[0-9].*_x86_64\\.apk$",
      "extract_pattern": null
    }
  ]
}
```

字段说明：
- `repo`：上游 GitHub `owner/repo`。
- `include_prerelease`：是否允许抓取 pre-release（默认 `false`）。
- `tag`（可选）：固定抓取某个 Release tag（临时回退或锁版本时使用）。
- `tag_pattern`（可选）：正则表达式，仅匹配符合规则的 Release tag（适合多产品共用仓库）。
- `assets[].package`：期望的 `.apk` 内部包名（构建时会与 `apk adbdump` 读出的真实 `name` 强校验）。
- `assets[].pattern`：匹配 Release 资产文件名的正则，必须**精确匹配 1 个资产**。
- `assets[].extract_pattern`（可选）：若上游把 `.apk` 打包在 `.zip` / `.tar.gz` / `.tar.xz` 压缩包中，设置此正则指定压缩包内目标 `.apk` 的匹配规则。

### 2. 本地测试构建（干跑）

本地安装 Docker（或直接处于 `apk-tools 3.x` 环境）后，可执行临时密钥测试构建：

```bash
# 如遇到 GitHub API 匿名限流，可导出 GITHUB_TOKEN
export GITHUB_TOKEN="$(gh auth token 2>/dev/null || true)"

./scripts/build_feed.sh --ephemeral-key
```

构建产物会生成在 `dist/` 目录中（已被 `.gitignore` 忽略），同时脚本会自动完成 ECDSA P-256 验签与全量 `apk fetch` 自检。
