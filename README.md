# WildCode 桌面整理

Windows 桌面图标分区整理工具：把系统桌面图标藏起来，改在桌面层用半透明分区面板显示，按类型自动归类，可拖动、可搜索、可折叠。默认不碰桌面文件；需要时也可以建「映射分区」把某个文件夹当分区显示，或开「收纳分区」把桌面大文件真搬到其他盘，卸载前自动处理还原。

纯本地 Python（PySide6）+ Win32 原生调用，不登录、无广告、没有会员、不收费；除了检查更新和下载升级包会访问 GitHub / 阿里云 OSS 镜像，不主动联网。界面和交互按自己想要的用法设计，代码自己写，没有照搬其他桌面整理软件。当前版本 **v1.2.4.2**。开源协议 **PolyForm Noncommercial 1.0.0**：可以自由使用和修改，不可商用，详见下方[开源协议](#开源协议)。

## 官网

产品官网：<https://organizer.wildcode.cn>（源码在 `site/`，推 `main` 自动经 GitHub Pages 发布，部署流程见 `.github/workflows/deploy-site.yml`）。官网里的图标和演示背景图存在阿里云 OSS `wildcode-img` 的 `organizer/` 前缀下。

## 同类的收费点，这里怎么做

| 其他桌面整理软件的会员权益 | 这里 |
| --- | --- |
| 专属 VIP 皮肤 | 9 套皮肤全部免费：曜石、雾白、暖橙、樱粉、抹茶、海盐、暮紫、线框、纸感；每个分区还可单独调底色、透明度、字号、圆角 |
| 永久关闭广告 | 没有广告位，也不联网拉皮肤或推荐 |
| 更多自定义文件夹 | 分区数量不限：新建、改名、拖动、缩放、折叠、锁定、删除都可以 |
| ¥9.9/月 ～ ¥59 永久 | 免费，无账号，无内购 |

## 功能

- **隐藏系统桌面图标**：只把桌面图标列表视图（SysListView32 `FolderView`）隐藏，不改图标位置、不动桌面文件；关掉整理或退出程序立刻恢复原样。
- **桌面层分区面板**：贴在桌面宿主窗口正上方，低于所有普通窗口，不占任务栏，不进 Alt-Tab。
- **默认 8 个分区**：程序 / 文件夹 / 文档 / 图片 / 影音 / 压缩包 / 系统（此电脑、回收站、控制面板、网络）/ 其他。一键整理发现社交 / 下载 / 游戏类快捷方式时，按需补建对应分区。
- **映射分区（真实文件夹当分区）**：右键分区标题或托盘菜单「映射文件夹为分区…」，任选一个已有文件夹（比如 D 盘的资料目录），它就在桌面上作为一个分区显示，里面的增删改会自动刷新；拖图标进去就是搬进那个文件夹，拖回桌面分区就是搬回桌面。删分区只删入口，不删文件夹。
- **收纳分区（把桌面文件搬到其他盘）**：托盘「把桌面文件收纳到其他盘…」选一个收纳根目录，按「文档 / 图片 / 影音 / 压缩包 / 安装包 / 其他」建子分区。拖进收纳分区会把文件从桌面真实搬到那个盘，打开该分区直接就是搬家后的文件夹。
  - **自动收纳默认关**，首次开启有向导：按类型 + 大小阈值（默认 10MB，0 为不限）、只收稳定两轮巡检后的文件，跳过 `.lnk` / `.bat` / `.exe` 快捷方式类、系统隐藏项、同步盘桌面（OneDrive / 坚果云 / 百度网盘等），锁定分区不自动搬。
  - 跨盘搬家走「流式复制到临时文件 → 回读 SHA-256 校验 → 替换到位 → 删源」；同盘直接改名。目标盘剩余空间不够（少于文件 + 64MB）会拒绝，重名自动编号「文件 (2).txt」，不覆盖。
  - 每次搬家记在收纳根目录的 `收纳记录.json`，托盘「最近收纳（可撤销）」可以一步搬回。
  - **卸载前自动处理**：安装版卸载时先调用 `--uninstall-restore`。桌面所在盘空间够就把收纳的文件搬回桌面原位（重名不覆盖，保留收纳件并放快捷方式）；空间不够（或用户选）就只在桌面放指向收纳目录的快捷方式，文件留在其他盘不挤 C 盘；也可以选什么都不动。选完在桌面生成 `WildCode桌面整理_卸载说明.txt`：感谢使用、软件已卸载干净、官网与反馈邮箱、搬家文件在哪、本次怎么处理、以及别把大文件都放桌面的建议。收纳根目录、文件和记录永远不会被卸载器删。覆盖升级时安装器放升级标记，旧卸载器只清程序，不触发还原。
- **自动归类 + 自动发现**：约 1.5 秒巡检一次，桌面新增文件自动出现并进对应分区，删除后自动消失。
- **手动指派**：把图标拖到别的分区即手动指定；右键「移到分区」同理；放回自动分类的分区即取消手动。
- **分区操作**：拖标题栏移动、拖右下角改大小、标题栏按钮（搜索 / 锁定 / 折叠 / 菜单）、双击标题改名。
- **自动对齐吸附**：拖动或缩放分区靠近屏幕可用区边缘、其他分区的边缘 / 中线时自动吸住（左右上下对齐、中心对齐、贴边相邻），并显示蓝色参考线；按住 Alt 可临时关闭，托盘与桌面右键菜单可永久开关，默认开启。
- **排序**：名称 / 类型 / 修改时间 / 大小，可倒序。**视图**：大图标 / 列表。
- **外观**：分区标题栏菜单 →「外观…」，底色、透明度、字号、圆角实时预览，取消回滚。
- **一键整理**：保留手动指派和自建分组（如 WildCode），其余按类型和快捷方式语义归好（影音 / 社交 / 下载 / 游戏自动分出来），再把全部分区按列排开不重叠；一屏放不下时自动收矮分区高度，不会盖住别的分组。
- **右键菜单**：分区里的图标右键弹系统原版菜单（打开、打开方式、发送到、剪切 / 复制 / 删除 / 属性，以及压缩软件等挂上去的项，全由 Windows Shell 生成和执行），末尾追加本工具的「移到分区 / 放回自动分类 / 刷新图标」；分区标题、桌面空白处是本工具自己的菜单。
- **指针**：分区内鼠标指针始终是系统默认箭头，在标题栏、缩放角、图标上都不改形状（拖动和改大小照常）。
- **主窗口**：深色无边框品牌窗口（左侧导航），分「概览 / 分区 / 皮肤 / 设置 / 关于」五页：概览看当前状态、桌面项与分区数量、皮肤、收纳开关，并可直接一键整理、新建分区、映射文件夹、打开收纳向导；分区页列出全部分区并可打开文件夹或删除；皮肤页用 9 张预览卡片点击切换；设置页开关整理、吸附、显示系统项、自动更新、开机自启、关闭窗口时收进托盘；关于页展示版本、官网、WildCode 主页、GitHub、邮箱和四款桌面工具系列入口。关窗口默认藏到托盘并首次气泡提示，可在设置或托盘菜单改成直接退出。托盘双击或右键「打开主窗口」打开；首次运行会自动弹出一次。
- **托盘**（运行时读取 `assets/app.ico` 的黑金代码框四格图标）：单击开关整理，双击打开主窗口；右键菜单含 打开主窗口、开启桌面整理、新建分区、一键整理桌面、皮肤（全部免费）、开机自动启动、关闭窗口时收进托盘、检查更新、自动检查更新、退出。窗口按钮 26×24、间距 2px、圆角 7px，关闭 hover `#c42b1c`，与壁纸 / 获客雷达悬浮按钮一致（下一版发版带入）。
- **自动更新**：启动后自动查 GitHub Release（默认开了自动检查，每天最多一次），发现新版本弹窗看更新说明，点「立即更新」下载并校验 sha256，装完自动重启；也可以「跳过此版本」。下载安装包优先走阿里云 OSS 国内镜像（`downloads/organizer/`），镜像没有或连不上再回退 GitHub；单次读超时 60 秒，断流保留 `.part` 并带 Range 自动续传重试。托盘「检查更新」随时手动查。
- **多显示器**：目前只铺主屏。**开机自启**：托盘菜单里可开关，默认关。

## 工作原理（分区是怎么来的）

- **桌面分区默认不复制、不移动、不备份桌面文件**。程序每 1.5 秒巡检一次，直接列「当前用户桌面」和「公共桌面」两个真实目录（`os.scandir`），桌面上的东西一直在原来的位置。
- **系统桌面图标只是被藏起来**：把桌面图标列表视图（`SysListView32` / `FolderView`）`ShowWindow(SW_HIDE)`，不删图标、不改排列、不碰壁纸；关掉整理或退出程序立刻恢复显示。
- **桌面分区面板是盖在桌面层上的自绘半透明窗**，不是 Windows 的文件夹。图标归哪个分区：先按扩展名自动分类，拖拽或「移到分区」改过的，在配置里记一条 `assignments[图标路径] = 分区id`，其余什么也不写。
- **只有「映射分区」和「收纳分区」会碰真实文件**，而且都必须由你显式创建或开启：
  - 映射分区只是在面板里实时列某个已存在文件夹的内容，不动它；把桌面图标拖进映射分区才会把该文件搬进那个文件夹。
  - 收纳分区是搬家：拖进收纳分区（或手动开启自动收纳后满足规则）的文件会从桌面移到收纳根目录对应分类目录，跨盘做哈希校验，记录写进收纳根目录 `收纳记录.json`；可以从托盘撤销，或拖回桌面分区搬回。
- **落盘的配置**：分区位置 / 大小 / 名字 / 皮肤、手动指派记录、更新设置、收纳配置（根目录、是否自动、阈值、类型）全在 `%APPDATA%\WildCodeDesktopOrganizer\config.json`；图标图像是运行时从系统图像列表（`SHGetFileInfo` / `SHGetImageList`）现取的，只缓存在内存里。
- 删掉配置目录就回到首次运行状态；收纳根目录里的文件和 `收纳记录.json` 独立存在，删配置也不会删它们。

## 版本号与自动更新

版本号只写一处：`organizer/appinfo.py` 的 `__version__`（四段，如 `1.0.0.0`）。托盘提示、更新比较、安装包文件名都从这里取；exe 文件版本由 `tools/version_info.txt` 决定。改版本别手改两处：

```bat
py -3.12 tools\bump_version.py 1.0.1      :: 自动补成 1.0.1.0，同步 appinfo.py + version_info.txt
```

更新源内置在 `organizer/appinfo.py`：

```python
DEFAULT_UPDATE_REPO = "KBrown102/wildcode-desktop-organizer"
UPDATE_URL = "https://github.com/%s/releases"
```

客户端读的是 `https://api.github.com/repos/KBrown102/wildcode-desktop-organizer/releases/latest`（公开仓库，不带 token），不需要用户在界面里填。配置 `%APPDATA%\WildCodeDesktopOrganizer\config.json` 的 `update` 段还能改行为：

| 键 | 作用 |
| --- | --- |
| `repo` | 覆盖内置更新源；平时留空 |
| `auto` | 是否自动检查（托盘菜单「自动检查更新」同步改这里），默认开 |
| `interval_hours` | 自动检查间隔，1~720，默认 24 |
| `last_check` | 上次检查时间戳 |
| `skipped` | 「跳过此版本」记下的版本号，自动检查不再提示，手动检查仍会显示 |

检查时机：启动 5 秒后查一次；之后每 30 分钟醒一次，距上次检查不满 `interval_hours` 就不查。开发自检环境（设了 `WC_ORGANIZER_*` 环境变量）不自动查。

升级包怎么挑、怎么装：

| 当前形态 | 挑哪个资产 | 装法 |
| --- | --- | --- |
| 安装版（exe 同级有 `unins000.exe`） | 含 `Setup` 的 `.exe` | 先恢复桌面图标退出程序 → 静默运行安装包（`/SILENT /NORESTART /CLOSEAPPLICATIONS`）→ 安装包按 `[Run]` 段重新拉起新版 |
| 便携版（单文件 exe，无 `unins000.exe`） | 文件名含 `portable` 的 `.exe` | 先恢复桌面图标退出程序 → 写一个自替换 bat（等进程退出 → 旧 exe 改名 `.old` → 新 exe 放到位 → 启动新版 → 清理） |
| 源码运行（`py -3.12 main.py`） | 含 `Setup` 的 `.exe` | 只下载并打开发布页，不自动覆盖 |

便携版自替换时，拉起 bat 的环境和 bat 自己都会先清掉 PyInstaller 注入的 `_PYI_*` / `_MEIPASS*` 变量，并带上 `PYINSTALLER_RESET_ENVIRONMENT=1`。不清的话，新 exe 的引导器会以为自己是旧进程解包出来的子进程，去复用旧进程的 `%TEMP%\_MEIxxxx` 解包目录；旧进程一退出那个目录就被删掉，新 exe 启动就弹 `Failed to load Python DLL ... python312.dll`（v1.0.1.0 及更早的便携版踩过这个坑，已在 v1.0.1.1 修复）。

下载：`urllib` 流式写 `.part` 到 `%APPDATA%\WildCodeDesktopOrganizer\cache\updates\`。安装包原始地址在 GitHub 域名下时，优先改从阿里云 OSS 镜像 `https://wildcode-downloads.oss-cn-chengdu.aliyuncs.com/organizer/<文件名>` 下载，镜像不可用再回退 GitHub Release 原地址；单次读超时 60 秒，断流保留 `.part` 并带 `Range` 自动续传重试（镜像最多 2 次、GitHub 最多 5 次）。下完核对文件大小与 release 资产里的 sha256 摘要，两项都对才改成正式文件名；最终失败保留 `.part` 供下次续传。下载过程有进度对话框，可取消。

自测（本地假 GitHub API + 假安装包，不联网）：

```bat
py -3.12 tools\selftest_update.py        :: 77 项：版本比较 / 挑资产 / check 各分支 / 下载续传 / 断流重试 / OSS 镜像优先 / 校验 / 跳过 / 便携自替换（含子进程干净环境）/ 对话框 / 控制器分支
```

## 运行（源码）

要求 Windows 10 / 11，Python 3.12，PySide6 6.x：

```bat
py -3.12 -m pip install -r requirements.txt
run.bat
```

也可以直接 `py -3.12 main.py`。`run.bat` 会挑一个带 PySide6 的解释器用 `pyw` 无窗口启动；缺依赖时会提示安装命令。

首次启动会按当前桌面项目建好 8 个分区、自动整理并隐藏系统桌面图标。之后开关状态、分区位置、皮肤都记在配置里。

## 打包与发版

三种产物，全部由脚本生成，不手敲 PyInstaller：

| 模式 | 产物 | 用途 |
| --- | --- | --- |
| 便携版（PyInstaller `--onefile`） | `dist\WildCode-DesktopOrganizer-<版本>-portable.exe` | 单文件双击即用；也是便携版自动更新要下载的文件 |
| 目录版（PyInstaller `--onedir`） | `dist\WildCodeDesktopOrganizer\WildCodeDesktopOrganizer.exe` | 安装包的原料；启动快，没有 `%TEMP%\_MEIxxxx` 解压目录 |
| 安装包（Inno Setup 6） | `dist\WildCode-DesktopOrganizer-Setup-<版本>.exe` | 正式安装版，免 UAC，默认装到用户程序目录，带开始菜单、可选桌面图标、控制面板卸载项 |

工具与命令：

| 脚本 | 作用 |
| --- | --- |
| `tools\make_icon.py` | 从 `assets\app_icon_1024.png` 生成 `assets\app.ico`（托盘 / exe / 安装包共用；矢量源 `assets\app_icon.svg`） |
| `tools\bump_version.py <版本>` | 同步改 `organizer\appinfo.py` 与 `tools\version_info.txt` |
| `tools\build_exe.py --mode both` | PyInstaller 出便携版 + 目录版，并用 `tools\sign.py` 盖签名 |
| `tools\build_installer.py` | 目录版 → Inno Setup 安装包，并签名（需要 Inno Setup 6 的 `ISCC.exe`） |
| `tools\sign.py` | 盖 `CN=WildCode` 代码签名 + DigiCert 时间戳（找不到证书或 signtool 就跳过，不阻塞） |
| `tools\release.py` | 一键发版：升版本 → 打包 → 签名 → 写 `dist\SHA256SUMS-<版本>.txt` →（加 `--publish`）git 提交打 tag、建 GitHub Release 上传资产并核对 `releases/latest` |
| `release.bat` | `tools\release.py` 的 GBK/CRLF 双击壳（参数原样透传，结束时 pause） |

```bat
release.bat 1.0.1                :: 升到 1.0.1.0 并本地打包（不发布）
release.bat 1.0.1 --publish      :: 打包 + 发布 GitHub Release（tag v1.0.1.0）
release.bat --publish            :: 用当前版本号打包 + 发布
release.bat --skip-build --publish   :: 不重新打包，只发布 dist 里现有产物
```

发布细节（`tools\release.py`）：

- 凭据：环境变量 `GH_TOKEN` / `GITHUB_TOKEN`，没有就找本机 git 凭据（`git credential fill host=github.com`）。
- 仓库不存在时用 token 账号新建公开仓库；提交 `v<版本>`、打同名附注 tag、推送 `main` + tag。
- Release 标题 `WildCode 桌面整理 v<版本>`，正文取 `RELEASE_NOTES.md` 里 `## v<版本>` 那一段（原样显示在客户端更新弹窗里）；先建草稿、传完资产再转正式版。
- 上传资产：`WildCode-DesktopOrganizer-Setup-<版本>.exe`、`WildCode-DesktopOrganizer-<版本>-portable.exe`、`SHA256SUMS-<版本>.txt`。**安装包文件名必须带 `Setup`、便携版必须带 `portable`**，客户端靠这两个词挑资产。
- 同名同版本的 Release 已是最新时默认拒绝重发（旧客户端不会把它当新版本），只能升版本号；补传资产加 `--allow-same-tag`。
- 发布后自动轮询 `releases/latest`，核对 tag 与每个资产的名称 / 大小 / digest 才报成功。
- 国内 OSS 镜像：每次发版把安装包、便携版和 `SHA256SUMS-<版本>.txt` 按同名文件上传到 `wildcode-downloads` 桶的 `organizer/` 并设公共读；自动更新先走镜像，镜像不可用再回退 GitHub。官网下载按钮指向 OSS 镜像，`.github/workflows/check-site-release.yml` 同时接受 GitHub 或 OSS 链接。

### v1.2.4.2 发版记录

| 产物 | 字节 | sha256 |
| --- | --- | --- |
| `dist\WildCode-DesktopOrganizer-Setup-1.2.4.2.exe`（安装包，33.5 MB） | 35,136,112 | `5c42e95dc6bcf3049f0a9836a401ae551faa1c051195f4e5e8b4cbc541e1ad00` |
| `dist\WildCode-DesktopOrganizer-1.2.4.2-portable.exe`（便携版，47.7 MB） | 50,042,936 | `7024781dcd20b5986aebc35ba47e560665f4212a5eba950cc7759dd9ed493c37` |

分组内支持 Ctrl / Shift 多选、左键框选、全选和整组批量拖动；修复系统把有效图标只画在 256 画布左上角时图标缩成一小块的问题，取图标后先裁掉透明留白再显示；监听前台与桌面 Z 序变化，点「显示桌面」或桌面图标时桌面宿主被抬起后立即把分组放回其正上方，不再闪一下消失。源码提交与 GitHub Release 见 <https://github.com/KBrown102/wildcode-desktop-organizer/releases/tag/v1.2.4.2>。

### v1.2.4.1 发版记录

| 产物 | 字节 | sha256 |
| --- | --- | --- |
| `dist\WildCode-DesktopOrganizer-Setup-1.2.4.1.exe`（安装包，33.5 MB） | 35,128,160 | `bb11c5185401067d6993194dbf45591bf8122a0fb51c758ac8820b45128d1e4f` |
| `dist\WildCode-DesktopOrganizer-1.2.4.1-portable.exe`（便携版，47.7 MB） | 50,029,520 | `db789b075c67bb28a7e03a477c6c2d828f26c9748d05909ab2117a7c133d5b92` |

底层重构为「原生桌面 + 映射表」：不再整体隐藏系统桌面图标列表，已分组图标通过显式映射表显示在分区面板里，未分组图标留在 Windows 原生桌面；面板之外的原生左键框选、Ctrl+C / Ctrl+V、右键菜单和拖动照常可用，桌面与分区支持双向拖动。桌面文件不移动，退出或关闭整理时自动还原临时停放的图标，异常退出由守护进程恢复；一键整理保留手动分组，「系统」分区优先放在左上角。源码提交与 GitHub Release 见 <https://github.com/KBrown102/wildcode-desktop-organizer/releases/tag/v1.2.4.1>。

### v1.2.2.1 发版记录

| 产物 | 字节 | sha256 |
| --- | --- | --- |
| `dist\WildCode-DesktopOrganizer-Setup-1.2.2.1.exe`（安装包，33.4 MB） | 35,070,024 | `d6780a63a6eaccc38131b324712dd28fca6d06b26aac3e1a28d9a9eafbe6ed51` |
| `dist\WildCode-DesktopOrganizer-1.2.2.1-portable.exe`（便携版，47.7 MB） | 49,967,008 | `641ccf1cd5bcd52da3a28b623466d5b8dc1d1ae645bba4f4ce985d7bd860f9a1` |

修复一键整理后分区框互相叠加：按期望高度分列排开；列数超出一屏时按每列行数统一收矮分区并保留列间距，不再折回左上角覆盖其他分组。

### v1.2.2.0 发版记录

| 产物 | 字节 | sha256 |
| --- | --- | --- |
| `dist\WildCode-DesktopOrganizer-Setup-1.2.2.0.exe`（安装包，33.5 MB） | 35,075,672 | `03a35a48898ddcfb7f27898904840196fe827009a29ff3a0468382cac11a081a` |
| `dist\WildCode-DesktopOrganizer-1.2.2.0-portable.exe`（便携版，47.7 MB） | 49,966,352 | `98b93f19c05efda881fb9a00e271f5277a3b56fd2b08002ab7e84ef8881e9a5f` |

一键整理保留手动指派和自建分组（WildCode 等），不再清空记录；快捷方式按应用语义识别影音 / 社交 / 下载 / 游戏并归入对应分区，桌面已有同名分类文件夹时按其中快捷方式习惯学习；社交 / 下载 / 游戏分区缺失时按需补建。

### v1.2.1.0 发版记录

| 产物 | 字节 | sha256 |
| --- | --- | --- |
| `dist\WildCode-DesktopOrganizer-Setup-1.2.1.0.exe`（安装包，33.4 MB） | 35,059,616 | `2b53c37f8f80e369dbd05872a7bb5d5c2cce51dbb97b8d32db046235116bb04b` |
| `dist\WildCode-DesktopOrganizer-1.2.1.0-portable.exe`（便携版，47.6 MB） | 49,962,672 | `b40d76820689df66525563cb5ec9875537dfb7583652a971ec14dbccdc87d51c` |

主窗口按钮统一 26×24 / 间距 2px / 圆角 7px；设置页与托盘菜单新增「关闭窗口时收进托盘」开关和首次收起气泡；托盘菜单顺序对齐系列；自动更新镜像切到 `wildcode-downloads/organizer/`；安装包改名 `WildCode-DesktopOrganizer-Setup-<版本>.exe`，便携版 `WildCode-DesktopOrganizer-<版本>-portable.exe`。

### v1.2.0.0 发版记录

| 产物 | 字节 | sha256 |
| --- | --- | --- |
| `dist\WildCode-Desktop-Organizer-Setup-1.2.0.0.exe`（安装包，35.1 MB） | 35,063,368 | `d76cd5625623cbc452d5d85a8d5d2fb320c56c6a8729d8ba1c7408c056c0cd7d` |
| `dist\WildCodeDesktopOrganizer-1.2.0.0-portable.exe`（便携版，50.0 MB） | 49,961,168 | `67977c864ff5b487843bd3162c3fb91d907cf3830f26506d1af31fb7fb84f688` |
| `dist\WildCodeDesktopOrganizer\WildCodeDesktopOrganizer.exe`（目录版主 exe） | 2,202,136 | —（目录整体不进 Release） |

新增品牌主窗口（概览 / 分区 / 皮肤 / 设置 / 关于五页，首次运行自动弹出，关窗收进托盘）；自动更新下载改走阿里云 OSS 国内镜像优先、GitHub 回退，60 秒读超时，断流 `.part` + Range 续传重试，去掉重复的「下载失败：」前缀。

发布地址：<https://github.com/KBrown102/wildcode-desktop-organizer/releases/tag/v1.2.0.0>

### v1.1.1.1 发版记录

| 产物 | 字节 | sha256 |
| --- | --- | --- |
| `dist\WildCode-Desktop-Organizer-Setup-1.1.1.1.exe`（安装包，33.4 MB） | 35,033,120 | `0d84d319994ee33b8282e923b83ebc560124a37650600fbe5f1b96eb6e39569a` |
| `dist\WildCodeDesktopOrganizer-1.1.1.1-portable.exe`（便携版，47.6 MB） | 49,935,104 | `19bebad8736d1f3462769b59f9843033e432f14bfe4df0567550368a8981db64` |
| `dist\WildCodeDesktopOrganizer\WildCodeDesktopOrganizer.exe`（目录版主 exe） | 2,175,664 | —（目录整体不进 Release） |

三份 exe 都盖了 `CN=WildCode` 签名（`Get-AuthenticodeSignature` 为 Valid），`FileVersion` 1.1.1.1。新增桌面图标守护：主程序异常退出或被强杀时，后台守护进程约半秒内把系统桌面图标恢复显示；正常退出时主动停掉守护进程。

发布地址：<https://github.com/KBrown102/wildcode-desktop-organizer/releases/tag/v1.1.1.1>

### v1.1.1.0 发版记录

| 产物 | 字节 | sha256 |
| --- | --- | --- |
| `dist\WildCode-Desktop-Organizer-Setup-1.1.1.0.exe`（安装包，33.4 MB） | 35,027,288 | `e896d8588620739e8b39f99dbe5b6c724449c1097e93ba8e080423bd1d138509` |
| `dist\WildCodeDesktopOrganizer-1.1.1.0-portable.exe`（便携版，47.6 MB） | 49,931,424 | `ac434deda129dc66b72c053cf5cb85e2c744f4dab80f917757051989ac5c2ec7` |
| `dist\WildCodeDesktopOrganizer\WildCodeDesktopOrganizer.exe`（目录版主 exe） | 2,171,904 | —（目录整体不进 Release） |

三份 exe 都盖了 `CN=WildCode` 签名（`Get-AuthenticodeSignature` 为 Valid），`FileVersion` 1.1.1.0。新增分区拖动 / 缩放自动对齐吸附（12px 阈值、横竖参考线、Alt 临时关闭、托盘与桌面右键可开关）。

发布地址：<https://github.com/KBrown102/wildcode-desktop-organizer/releases/tag/v1.1.1.0>

### v1.1.0.0 发版记录

| 产物 | 字节 | sha256 |
| --- | --- | --- |
| `dist\WildCode-Desktop-Organizer-Setup-1.1.0.0.exe`（安装包，33.4 MB） | 35,027,048 | `48815a51b5f5b721d18365d2275b2ba6e4e1ed8dbb041dfb0beee36257193c37` |
| `dist\WildCode-DesktopOrganizer-1.1.0.0-portable.exe`（便携版，47.6 MB） | 49,924,304 | `a44848ad3eb83ea80b4748b0b371ac9bd2ec267599148afff0be93dd43bffd78` |
| `dist\WildCodeDesktopOrganizer\WildCodeDesktopOrganizer.exe`（目录版主 exe） | 2,166,120 | —（目录整体不进 Release） |

三份 exe 都盖了 `CN=WildCode` 签名（`Get-AuthenticodeSignature` 为 Valid），`FileVersion` 1.1.0.0。新增映射分区、收纳分区、收纳记录与撤销、卸载前 `--uninstall-restore` 还原（搬回 / 快捷方式 / 不动 + 桌面说明 txt），Inno `[UninstallRun]` 只留一条，静默与升级跳过由程序自身判断（父进程 `/SILENT` `/VERYSILENT` + 安装器升级标记）。

发布地址：<https://github.com/KBrown102/wildcode-desktop-organizer/releases/tag/v1.1.0.0>

### v1.0.2.1 发版记录

| 产物 | 字节 | sha256 |
| --- | --- | --- |
| `dist\WildCode-Desktop-Organizer-Setup-1.0.2.1.exe`（安装包，33.3 MB） | 34,952,208 | `cfab66a52926a25ba2cd2ab49a4b362ccae641480892bdebe6f8c2c6ec4ec72b` |
| `dist\WildCode-DesktopOrganizer-1.0.2.1-portable.exe`（便携版，47.6 MB） | 49,864,168 | `e19d4efd573f2263c3454c125fa96be522061df4f8ec6c5ce867310748a42f5a` |
| `dist\WildCodeDesktopOrganizer\WildCodeDesktopOrganizer.exe`（目录版主 exe） | 2,104,688 | —（目录整体 124,501,322 字节，不进 Release） |

三份 exe 都盖了 `CN=WildCode` 签名（`Get-AuthenticodeSignature` 为 Valid），`FileVersion` 1.0.2.1。托盘、窗口和任务栏图标不再用代码里画的旧蓝紫四格，改为读取随包的 `assets/app.ico`；`tools\build_exe.py` 通过 `--add-data` 把 `assets/` 一起打进程序。

发布地址：<https://github.com/KBrown102/wildcode-desktop-organizer/releases/tag/v1.0.2.1>

### v1.0.2.0 发版记录

| 产物 | 字节 | sha256 |
| --- | --- | --- |
| `dist\WildCode-Desktop-Organizer-Setup-1.0.2.0.exe`（安装包，32.8 MB） | 34,365,448 | `3be3d9bf37f7300cf67eff8d2e01f14b07b322989233c73e8b5f8829cb5db10c` |
| `dist\WildCodeDesktopOrganizer-1.0.2.0-portable.exe`（便携版，47.0 MB） | 49,278,088 | `8daea692747a8d5f7a07e4313efd36e15adfa07ecacce83ef5bb421fde3b5d88` |
| `dist\WildCodeDesktopOrganizer\WildCodeDesktopOrganizer.exe`（目录版主 exe） | 2,104,128 | —（目录整体 118.2 MB，不进 Release） |

三份 exe 都盖了 `CN=WildCode` 签名（`Get-AuthenticodeSignature` 为 Valid），`FileVersion` 1.0.2.0。

发布地址：<https://github.com/KBrown102/wildcode-desktop-organizer/releases/tag/v1.0.2.0>

### v1.0.1.1 发版记录

| 产物 | 字节 | sha256 |
| --- | --- | --- |
| `dist\WildCode-Desktop-Organizer-Setup-1.0.1.1.exe`（安装包，32.6 MB） | 34,187,808 | `095c9c58fce7860aa9b5c23771858a818c06381f327cea83f0ecfb68fecf3419` |
| `dist\WildCode-DesktopOrganizer-1.0.1.1-portable.exe`（便携版，46.9 MB） | 49,216,336 | `031134f3468a044b4843ae586ee767fa60d9a9a86243478c7f43d04dc8838dbd` |
| `dist\WildCodeDesktopOrganizer\WildCodeDesktopOrganizer.exe`（目录版主 exe） | 2,042,688 | —（目录整体 118.1 MB，不进 Release） |

三份 exe 都盖了 `CN=WildCode` 签名（`Get-AuthenticodeSignature` 为 Valid），`FileVersion` 1.0.1.1。

发布地址：<https://github.com/KBrown102/wildcode-desktop-organizer/releases/tag/v1.0.1.1>

### v1.0.1.0 发版记录

| 产物 | 字节 | sha256 |
| --- | --- | --- |
| `dist\WildCode-Desktop-Organizer-Setup-1.0.1.0.exe`（安装包，32.6 MB） | 34,177,104 | `7531ad203c11d0a91445115e9301000d684087ee27c345ad86897d8fd37d7e2a` |
| `dist\WildCode-DesktopOrganizer-1.0.1.0-portable.exe`（便携版，46.9 MB） | 49,216,032 | `a30a9a1ef54b309863964c9a08e7af0ee46cb710b33065ee5f8aa77fb07170bb` |
| `dist\WildCodeDesktopOrganizer\WildCodeDesktopOrganizer.exe`（目录版主 exe） | 2,041,584 | —（目录整体 118.1 MB，不进 Release） |

三份 exe 都盖了 `CN=WildCode` 签名（`Get-AuthenticodeSignature` 为 Valid），`FileVersion` 1.0.1.0。

发布地址：<https://github.com/KBrown102/wildcode-desktop-organizer/releases/tag/v1.0.1.0>

### v1.0.0.0 发版记录

| 产物 | 字节 | sha256 |
| --- | --- | --- |
| `dist\WildCode-Desktop-Organizer-Setup-1.0.0.0.exe`（安装包，32.6 MB） | 34,158,544 | `2e746df51ebab321c544ff789299df73e1dde4dda1004e907497c0d0c5c57942` |
| `dist\WildCode-DesktopOrganizer-1.0.0.0-portable.exe`（便携版，46.9 MB） | 49,206,136 | `e7442e01a31c38bbb8575f55f28b357199ea53155defb54734600ef6c14f798e` |
| `dist\WildCodeDesktopOrganizer\WildCodeDesktopOrganizer.exe`（目录版主 exe） | 2,032,048 | —（目录整体 118.1 MB，不进 Release） |

三份 exe 都盖了 `CN=WildCode` 签名（`Get-AuthenticodeSignature` 为 Valid），`FileVersion` 1.0.0.0。

发布地址：<https://github.com/KBrown102/wildcode-desktop-organizer/releases/tag/v1.0.0.0>

## 数据位置

`%APPDATA%\WildCodeDesktopOrganizer\`

- `config.json`：分区、手动指派、皮肤、开关状态、update 段、storage 段
- `organizer.log`：运行日志
- `app.lock`：单实例锁
- `cache\updates\`：自动更新下载的升级包和半截 `.part`

收纳根目录（默认在非系统盘，如 `F:\WildCode 桌面收纳\`）里有：按类型分好的文件、`收纳记录.json`、`README_这里是什么.txt`。卸载不会删除收纳根目录、收纳文件和记录。

删掉配置目录即恢复初始状态；程序本身不留注册表项（除非在托盘里开启开机自启，会写 `HKCU\...\Run\WildCodeDesktopOrganizer`）。安装版卸载只删程序目录和 `{app}\*.log`，配置目录、收纳根目录保留。

## 不会动的东西

- 桌面分区不移动、不重命名、不删除桌面文件；只有你显式创建的映射分区 / 开启的收纳分区会把文件搬到指定位置，且可从托盘撤销。
- 不改系统桌面图标的真实排列；退出程序时系统图标原样恢复显示。
- 不碰壁纸、任务栏、其他窗口。
- 除检查更新 / 下载升级包（只访问 GitHub）外不联网，不上传，无账号，无广告。
- 桌面分区只收桌面目录（当前用户桌面 + 公共桌面）里的项目；要收别处的文件，用「映射文件夹为分区」把它作为一个分区收进来。

## 已知边界

- 只做主屏布局，分区位置按主屏可用区域（扣掉任务栏）计算。
- 面板靠「插到桌面宿主 WorkerW/Progman 正上方」保持桌面层；如果同时开了动态壁纸或别的桌面整理层，z 序可能需要在那个软件里关掉它自己的桌面层。
- 虚拟项（此电脑、回收站、控制面板、网络）不可拖走、没有「打开所在位置」。
- 自签证书只在装了 WildCode 根证书的本机显示「有效」，别的机器首次运行 SmartScreen 会提示未知发布者，点「仍要运行」即可；要消掉只能换 OV/EV 代码签名证书后重签。
- 便携版更新是自替换：程序退出后由临时 bat 换文件再启动，换文件那 1~3 秒里别去双击旧 exe。

## 工程结构

```
wildcode-desktop-organizer/
├─ run.bat                    源码启动脚本（GBK + CRLF）
├─ release.bat                发版脚本壳（GBK + CRLF）
├─ LICENSE                    开源协议（PolyForm Noncommercial 1.0.0，不可商用）
├─ RELEASE_NOTES.md           各版本更新说明（发版时取对应段落当 Release 正文）
├─ main.py                    入口：日志、单实例锁、异常弹窗
├─ requirements.txt
├─ assets/
│  ├─ app.ico                 exe / 安装包 / 托盘共用图标（tools/make_icon.py 生成）
│  ├─ app_icon.svg            图标矢量源文件（黑金代码框 + 白色四格）
│  └─ app_icon_1024.png       1024×1024 透明底源图（make_icon.py 读它）
├─ organizer/
│  ├─ appinfo.py              标题、版本号、更新源（版本只写这一处）
│  ├─ shellmenu.py            系统原版右键菜单（ctypes 调 Shell IContextMenu）
│  ├─ updater.py              检查更新、续传下载、sha256 校验、安装/便携自替换
│  ├─ update_ui.py            检查线程、下载线程、发现新版本对话框
│  ├─ theme.py                9 套皮肤 + 分区覆盖合成
│  ├─ store.py                配置读写、分区、指派、布局
│  ├─ items.py                桌面扫描、类型分类、Shell 图标提取、打开
│  ├─ win32desk.py            桌面图标隐藏/恢复、贴桌面层、开机自启
│  ├─ widgets.py              分区面板、图标网格/列表、外观对话框、桌面层窗口
│  ├─ storage.py              映射/收纳分区核心：安全搬家、哈希校验、收纳记录、快捷方式 COM、卸载还原与说明文案
│  ├─ storage_ui.py           收纳设置向导、卸载还原对话框、--uninstall-restore 主流程（含静默/升级标记判断）
│  └─ app.py                  托盘、皮肤、一键整理、菜单、巡检、映射/收纳、更新流程
└─ tools/
   ├─ selftest.py             隔离 APPDATA 的界面/交互自检（出报告 + 各皮肤截图）
   ├─ selftest_update.py      本地假 API 的更新链路自检
   ├─ make_icon.py            生成 assets/app.ico
   ├─ bump_version.py         同步改版本号（appinfo.py + version_info.txt）
   ├─ version_info.txt        PyInstaller 用的 exe 文件版本资源
   ├─ sign.py                 signtool 签名封装
   ├─ build_exe.py            PyInstaller 打包（portable / onedir / both）
   ├─ build_installer.py      调 ISCC 打 Inno 安装包
   ├─ release.py              一键发版（含 GitHub Release 上传与校验）
   └─ installer/
      ├─ WildCodeDesktopOrganizer.iss
      └─ ChineseSimplified.isl
```

## 自检

```bat
py -3.12 tools\selftest.py %TEMP%\wc_org_selftest
py -3.12 tools\selftest_update.py
```

`selftest.py`（当前 101 项断言）在隔离的 `APPDATA` 下跑完整交互（分区、指派、锁、折叠、搜索、改名、拖动、缩放、自动对齐吸附与参考线、Alt 临时关闭、排序、列表视图、图标右键走系统原生菜单、分区内指针为默认箭头、外观对话框、9 套皮肤出图、新建/删除分区、一键整理、桌面新增临时文件自动发现、开关整理、退出恢复系统图标，以及映射分区/收纳分区的搬入搬出、自动收纳两轮稳定判定、撤销、重名不覆盖、同步盘跳过、卸载还原搬回/快捷方式/不动/同名冲突、卸载说明 txt、静默策略与对话框默认项），结果写进 `report.txt`，截图见 `shot_*.png`。自检期间会短暂隐藏/恢复系统桌面图标，并在桌面创建、删除临时文件、在 F 盘临时建自检收纳目录并清理。

`selftest_update.py` 起本地 HTTP 假 GitHub API，跑 69 项更新链路断言（不联网、不动桌面），其中包含便携版自替换脚本的真实执行。

## 开源协议

代码以 **PolyForm Noncommercial License 1.0.0** 开源，英文原文见 [LICENSE](LICENSE)。

- 可以：个人使用、学习研究、业余项目；查看和修改源码；非商业地分发拷贝（要带上 LICENSE 和版权声明）。
- 不可以：拿去卖、打包进收费产品或付费服务、任何商业用途。
- 软件按现状提供，不附带担保。

注意这不是 MIT：MIT 允许商用，这里不允许。下面的中文只是方便理解，以 LICENSE 英文原文为准。