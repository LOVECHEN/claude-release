# Claude 下载镜像

[全部版本](https://github.com/LOVECHEN/claude-release/releases) · [最新桌面版](https://github.com/LOVECHEN/claude-release/releases/latest) · [自动同步](https://github.com/LOVECHEN/claude-release/actions/workflows/mirror.yml)

社区维护的 Claude Desktop、Claude Code 和 Android 安装文件归档，不隶属于 Anthropic。二进制文件存放在 Releases，不进 Git。按版本分批回填，实际覆盖范围以已发布附件为准。

| 下载入口 | 内容 |
| --- | --- |
| [desktop](https://github.com/LOVECHEN/claude-release/releases?q=desktop-) | macOS Universal / Apple Silicon / Intel 的 DMG、ZIP，Windows x64 / ARM64 的 EXE、MSIX，Linux x64 / ARM64 的 DEB，按上游可用性发布 |
| [offline](https://github.com/LOVECHEN/claude-release/releases?q=offline-) | Desktop 离线安装包。历史回填时同版离线文件也可能放在 desktop 标签下 |
| [apt](https://github.com/LOVECHEN/claude-release/releases?q=apt-) | Claude Desktop 的 Debian / Ubuntu APT 历史包 |
| [code](https://github.com/LOVECHEN/claude-release/releases?q=code-) | Claude Code CLI：npm 主包和平台依赖、原生二进制、Zstandard 压缩包、macOS app 归档、上游清单及可用签名 |
| [linux](https://github.com/LOVECHEN/claude-release/releases?q=linux-) | Claude Code 的 DEB、RPM、Alpine APK（不是 Android 应用） |
| [android](https://github.com/LOVECHEN/claude-release/releases?q=android-) | 仅收录通过签名校验的 Android APK，base 和 split 需配套使用；[Google Play](https://play.google.com/store/apps/details?id=com.anthropic.claude) |

## 怎么选

- 桌面端通常下载 desktop 中对应系统的一个文件。需要自带运行组件的版本选 offline。
- CLI 直接使用原生版时，选匹配平台的 `claude-版本-平台`（Windows 以 `.exe` 结尾），Unix 系统需赋予执行权限。Linux 区分 glibc 和 musl。
- npm 归档保留原始 `.tgz`。旧版包含 Node.js 实现，新版还需要对应平台依赖。Bun 或 npm 使用同一个 npm 包时不重复归档；Homebrew 的 stable 和 latest 追踪相应原生版。参见 [Claude Code 安装说明](https://code.claude.com/docs/en/setup)。
- 移动端以商店分发为主。Android 候选包来自 [AndroidPot 历史索引](https://androidpot.net/apps/com.anthropic.claude/versions)，逐个使用 Android SDK 检查 APK 签名、[官网证书指纹](https://claude.ai/.well-known/assetlinks.json)、包名及 versionCode，只发布同一签名的 base 和 splits。iOS 请使用 [App Store](https://apps.apple.com/app/id6473753684)，此处不提供 IPA。

## 校验与分卷

每个版本的 `sources.json` 记录来源、字节数及整包 SHA-256。将下载的文件和对应校验表放在同一空目录：

```sh
shasum -a 256 -c --ignore-missing SHA256SUMS.txt
```

超过单附件限制的文件按字节切为 `.part001`、`.part002` 等。下载同一文件的全部分卷，先校验分卷，再按编号拼接并校验整包。下面将 NAME 替换为去掉分卷后缀的原名：

```sh
NAME='Claude-VERSION-darwin-arm64-offline.dmg'
cat "$NAME".part[0-9][0-9][0-9] > "$NAME"
shasum -a 256 -c --ignore-missing SHA256SUMS.full.txt
```

Windows 命令提示符可用 `copy /b NAME.part001+NAME.part002 NAME`（按实际分卷数追加），再用 PowerShell 的 `Get-FileHash NAME` 对照整包哈希。

## 同步策略

GitHub Actions 每小时检查一次，所有下载、校验和上传均在 GitHub 托管的 runner 上进行。来源包括 [Desktop 官方下载](https://claude.com/download)、[WinGet 历史索引](https://github.com/microsoft/winget-pkgs/tree/master/manifests/a/Anthropic/Claude)、[Homebrew 配方历史](https://github.com/Homebrew/homebrew-cask/commits/HEAD/Casks/c/claude.rb)、macOS 更新清单、[npm](https://www.npmjs.com/package/@anthropic-ai/claude-code)、Claude Code Git 标签、Anthropic 原生清单及 Linux 仓库。

新版本优先，历史从新旧两端分批补齐。按产品限制每轮写入量和时长，下一轮按实际发布状态继续，失败草稿轮转重试。没有缺口时只检查更新。发布前核对 GitHub 附件列表和 SHA-256，不覆盖已发布版本。全程不运行下载的应用。

打开 Actions 的运行摘要查看各产品的已发布数、待补清单、草稿、失败和上游缺失。仅有 Git 标签但没有可下载包的版本不算已归档。历史离线包随对应 desktop 版本发布，不单独重复计数。手动运行时可启用 drain 按自动预算补档，或指定 backfill 数量（0–20）或单个 version（Android 填数字 versionCode）。
