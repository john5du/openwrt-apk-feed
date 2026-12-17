# OpenWrt / ImmortalWrt 25.12 自定义 APK 软件源

基于 GitHub Actions + GitHub Pages 自动聚合上游 GitHub Release 中的 `.apk` 包，使用 `apk-tools 3.x` 生成并经 ECDSA P-256 签名 `packages.adb` 的静态软件源（目标：`x86/64`，仅收录 `x86_64` 与 `noarch`）。

- **在线站点 / 包清单**：https://john5du.github.io/openwrt-apk-feed/
- **公钥地址**：https://john5du.github.io/openwrt-apk-feed/customfeed.pem
- **索引地址**：https://john5du.github.io/openwrt-apk-feed/x86_64/packages.adb

## 收录项目

规则定义在 [`sources.json`](sources.json)（默认仅追踪正式版，每日 UTC 20:17 自动同步；任一包抓取或验签失败则中止发布，不覆盖线上旧源）：

| 上游仓库 | 包名 | 架构 |
| --- | --- | --- |
| [`dl12345/mwan3`](https://github.com/dl12345/mwan3) | `mwan3` | `x86_64` |
| [`dl12345/luci-app-mwan3`](https://github.com/dl12345/luci-app-mwan3) | `luci-app-mwan3` | `noarch` |
| [`stackia/rtp2httpd`](https://github.com/stackia/rtp2httpd) | `rtp2httpd`、`luci-app-rtp2httpd`、`luci-i18n-rtp2httpd-zh-cn` | `x86_64` / `noarch` |
| [`timsaya/openwrt-bandix-plus`](https://github.com/timsaya/openwrt-bandix-plus) | `bandix-plus` | `x86_64` |
| [`timsaya/luci-app-bandix-plus`](https://github.com/timsaya/luci-app-bandix-plus) | `luci-app-bandix-plus`、`luci-i18n-bandix-plus-zh-cn` | `noarch` |
| [`vernette/beszel-agent-openwrt`](https://github.com/vernette/beszel-agent-openwrt) | `beszel-agent` | `x86_64` |

## 路由器端接入（ImmortalWrt 25.12）

```sh
# 1. 下载 ECDSA P-256 公钥
wget -O /etc/apk/keys/customfeed.pem https://john5du.github.io/openwrt-apk-feed/customfeed.pem
chmod 644 /etc/apk/keys/customfeed.pem

# 2. 添加带 @customfeed 标签的软件源
echo "@customfeed https://john5du.github.io/openwrt-apk-feed/x86_64/packages.adb" > /etc/apk/repositories.d/customfeeds.list

# 3. 刷新索引并按需安装
apk update
apk add \
  mwan3@customfeed \
  luci-app-mwan3@customfeed \
  rtp2httpd@customfeed \
  luci-app-rtp2httpd@customfeed \
  luci-i18n-rtp2httpd-zh-cn@customfeed \
  bandix-plus@customfeed \
  luci-app-bandix-plus@customfeed \
  luci-i18n-bandix-plus-zh-cn@customfeed \
  beszel-agent@customfeed
```

## Beszel Agent

单独安装：`apk add beszel-agent@customfeed`。首次安装默认不启用，请在 `/etc/config/beszel-agent` 中设置 Hub 公钥（`public_key`）、监听地址（`port`）和 `enabled '1'`，然后执行 `/etc/init.d/beszel-agent enable` 和 `/etc/init.d/beszel-agent restart`。

从手动安装迁移时，先备份并停用旧服务，移走旧的同名启动脚本，删除旧版专用的自更新任务。固件升级保留配置不等于保留软件包；若新固件未包含 Agent，请在确认软件源和公钥仍有效后重新安装。

## 关于 `luci-app-rtp2httpd` 版本冲突

ImmortalWrt 官方源的 `luci-app-rtp2httpd` / `luci-i18n-rtp2httpd-zh-cn` 使用日期版本号（`26.298.x`），高于上游的 `3.17.x`。

- **推荐（默认）**：按上方使用 `@customfeed` 标签安装。`apk upgrade` 会跟随上游 `3.17.x` 正常升级，不会被官方 `26.298.x` 覆盖，也不影响其他官方包。
- **备选（无标签源）**：若去掉 `@customfeed` 以便 LuCI 软件中心直接展示，对冲突包改用版本上限约束安装：
  ```sh
  apk add rtp2httpd 'luci-app-rtp2httpd<20' 'luci-i18n-rtp2httpd-zh-cn<20'
  ```

## 平滑迁移本地已安装包（`><Q1...` 钉选）

此前通过 `apk add --allow-untrusted ./xxx.apk` 安装的包会在 `/etc/apk/world` 中留下 `pkg><Q1...` 校验钉选。完成上方源配置后，直接原地替换即可（不删除 `/etc/config/*` 配置）：

```sh
cp /etc/apk/world /etc/apk/world.bak
apk update

# 按路由器实际已安装的包增删
apk add -u \
  mwan3@customfeed \
  luci-app-mwan3@customfeed \
  rtp2httpd@customfeed \
  luci-app-rtp2httpd@customfeed \
  luci-i18n-rtp2httpd-zh-cn@customfeed \
  bandix-plus@customfeed \
  luci-app-bandix-plus@customfeed \
  luci-i18n-bandix-plus-zh-cn@customfeed \
  beszel-agent@customfeed

# 确认已迁移包的本地钉选消失，并模拟检查升级
grep '><Q1' /etc/apk/world || true
apk upgrade --simulate
```

## 维护与自建部署

- **新增上游项目**：在 [`sources.json`](sources.json) 的 `architectures.x86_64.sources` 中追加条目（支持 `include_prerelease`、`tag`、`tag_pattern` 及压缩包内提取 `extract_pattern`），推送到 `main` 即自动重建。
- **本地干跑测试**（需 Docker 或本机 `apk-tools 3.x`）：
  ```bash
  ./scripts/build_feed.sh --ephemeral-key
  ```
- **Fork / 重新部署要点**：
  1. 本地生成密钥对：`openssl ecparam -name prime256v1 -genkey -noout -out /tmp/customfeed.key && openssl pkey -in /tmp/customfeed.key -pubout -out keys/customfeed.pem`（切勿提交私钥）。
  2. 在 GitHub 仓库 **Settings → Secrets and variables → Actions** 配置 `APK_SIGN_KEY`（填入私钥 PEM）。
  3. 在 **Settings → Pages** 将 Source 设为 **GitHub Actions**，手动触发 `Build and Deploy APK Feed`。
