# -*- coding: utf-8 -*-
"""版本检测与自动更新（数据源：GitHub Releases 的 latest 接口，公开仓库不需要 token）。

流程：
    1. check(store)              读 releases/latest，按当前形态挑资产（安装版挑 Setup，便携版挑 portable）
    2. is_newer(latest, current) 四段版本号逐段比较
    3. download(asset)           流式写 .part（支持 Range 续传），核对体积和 sha256 后才改名
    4. install(path)             安装版：调起 Inno 安装包（/SILENT /NORESTART /CLOSEAPPLICATIONS），装完自动重启
       apply_portable(new, exe)  便携版：写一个自替换 bat，等本进程退出后换掉 exe 再启动

配置在 %APPDATA%\\WildCodeDesktopOrganizer\\config.json 的 update 段：
    repo             覆盖内置更新源（一般留空，用 appinfo.DEFAULT_UPDATE_REPO）
    auto             启动后自动检查 + 运行期定时检查（默认开）
    interval_hours   自动检查间隔，1~720，默认 24
    last_check       上次检查时间戳
    skipped          跳过此版本的版本号（自动检查不再提示，手动检查仍会显示）
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from . import appinfo
from . import store as store_mod

API_URL = "https://api.github.com/repos/%s/releases/latest"
RELEASE_PAGE = appinfo.UPDATE_URL
USER_AGENT = "%s-Updater/%s" % (appinfo.APP_ID, appinfo.version_text())
CHUNK = 64 * 1024
TICK_SECONDS = 30 * 60
# 国内访问 api.github.com 偶尔会卡在读取阶段；单次 8 秒太短，重试一次也没机会
CHECK_TIMEOUT = 15
CHECK_RETRIES = 2
DOWNLOAD_TIMEOUT = 60
DOWNLOAD_RETRIES = 4
RETRY_BACKOFF = 0.8
# 国内下载镜像：安装包与便携版按同名文件放 OSS downloads/organizer/；镜像 404 或连不上时自动回退 GitHub
DOWNLOAD_MIRROR = "https://wildcode-img.oss-cn-chengdu.aliyuncs.com/downloads/organizer/%s"

# 内置源；测试或不带内置源的环境可以置空
DEFAULT_REPO = appinfo.DEFAULT_UPDATE_REPO


# ---------------------------------------------------------------- 配置
def _conf(store):
    return store.data.setdefault("update", {})


def state(store):
    """当前更新配置（副本，改完用 save_state 落盘）。"""
    return dict(_conf(store))


def save_state(store, **changes):
    _conf(store).update(changes)
    return store.save()


def repo_name(store=None):
    override = ""
    if store is not None:
        override = str(state(store).get("repo") or "").strip().strip("/")
    return override or str(DEFAULT_REPO or "").strip().strip("/")


def should_auto_check(store, now=None):
    conf = state(store)
    if not conf.get("auto", True):
        return False, "自动检查已关闭"
    if not repo_name(store):
        return False, "没有可用的更新源"
    last = int(conf.get("last_check") or 0)
    interval = max(1, min(720, int(conf.get("interval_hours") or 24))) * 3600
    now = int(now or time.time())
    if last and now - last < interval:
        return False, "距上次检查不到 %d 小时" % (interval // 3600)
    return True, ""


def needs_attention(store, info):
    """自动检查时，这个结果值不值得打扰用户。"""
    if not info or not info.get("ok") or not info.get("has_update"):
        return False
    return str(state(store).get("skipped") or "") != str(info.get("version") or "")


def skip_version(store, version):
    return save_state(store, skipped=str(version or ""))


def mark_checked(store):
    return save_state(store, last_check=int(time.time()))


def last_check_text(store):
    stamp = int(state(store).get("last_check") or 0)
    if not stamp:
        return "从未检查"
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(stamp))


# ---------------------------------------------------------------- 版本
def parse_version(text):
    return appinfo.version_tuple(text)


def is_newer(latest, current=None):
    """latest 是否比 current 新。四段对齐后逐段比较，缺的补 0。"""
    left = list(parse_version(latest))
    right = list(parse_version(current or appinfo.__version__))
    width = max(len(left), len(right))
    left += [0] * (width - len(left))
    right += [0] * (width - len(right))
    return tuple(left) > tuple(right)


# ---------------------------------------------------------------- 运行形态
def is_frozen():
    return bool(getattr(sys, "frozen", False))


def installed_by_setup():
    """安装包装出来的：exe 同级有 unins000.exe。"""
    if not is_frozen():
        return False
    folder = os.path.dirname(os.path.abspath(sys.executable))
    return os.path.isfile(os.path.join(folder, "unins000.exe"))


def wanted_asset_kind():
    """当前形态该用哪种升级包：setup / portable / installer（源码模式只提示，不装）。"""
    if not is_frozen():
        return "installer"
    return "installer" if installed_by_setup() else "portable"


# ---------------------------------------------------------------- 网络
def _opener():
    return urllib.request.build_opener()


def _fetch_latest(repo, timeout):
    """单次请求 releases/latest，返回解析后的 JSON。"""
    request = urllib.request.Request(
        API_URL % repo,
        headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
    )
    with _opener().open(request, timeout=timeout) as response:
        raw = response.read().decode("utf-8")
    return json.loads(raw)


def check(repo=None, timeout=CHECK_TIMEOUT, kind=None, retries=CHECK_RETRIES):
    """读 GitHub 最新 release。

    国内网络访问 GitHub 偶尔会读超时或代理返回半截内容，默认单次 15 秒、
    最多试 3 次（第 2、3 次前短暂退避），避免一次抖动就把「检查更新」判死刑。

    返回 dict：
        ok / error           是否成功、失败原因
        version / tag / name 版本号与标题
        notes / html_url     发布说明、发布页地址
        published_at         发布时间
        has_update           是否比本机新
        asset                {name, size, url, digest}：安装版要的 Setup
        portable             {name, size, url, digest}：便携版要的自替换文件
        target               当前形态实际要下载的那个资产（挑不到为 None）
    """
    repo = (repo or repo_name()).strip().strip("/")
    if not repo:
        return {"ok": False, "error": "没有可用的更新源（内置源为空且配置里也没写）"}
    if not re.match(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$", repo):
        return {"ok": False, "error": "更新源格式不对，应该是 账号/仓库"}

    attempts = max(1, int(retries) + 1)
    payload = None
    last_timeout = ""
    last_connect = ""
    last_parse = ""
    for attempt in range(attempts):
        try:
            payload = _fetch_latest(repo, timeout)
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return {"ok": False, "error": "仓库或 release 不存在：%s" % repo}
            if exc.code == 403:
                return {"ok": False, "error": "GitHub 限流了（未登录每小时 60 次），过一会儿再试"}
            if (exc.code == 429 or 500 <= exc.code < 600) and attempt < attempts - 1:
                time.sleep(RETRY_BACKOFF * (attempt + 1))
                continue
            return {"ok": False, "error": "GitHub 返回 HTTP %s" % exc.code}
        except urllib.error.URLError as exc:
            reason = exc.reason
            if isinstance(reason, TimeoutError) or "timed out" in str(reason).lower():
                last_timeout = str(reason) or "timed out"
            else:
                last_connect = str(reason) or "未知网络错误"
        except TimeoutError as exc:
            last_timeout = str(exc) or "timed out"
        except OSError as exc:
            if isinstance(exc, TimeoutError) or "timed out" in str(exc).lower():
                last_timeout = str(exc) or "timed out"
            else:
                last_connect = str(exc) or "未知网络错误"
        except ValueError as exc:
            # 代理或网络抖动时可能返回半截 JSON / HTML
            last_parse = str(exc)
        if attempt < attempts - 1:
            time.sleep(RETRY_BACKOFF * (attempt + 1))

    if payload is None:
        if last_timeout:
            return {
                "ok": False,
                "error": "连接 GitHub 超时（单次 %s 秒，已尝试 %d 次），请检查网络或代理后再试"
                         % (timeout, attempts),
            }
        if last_parse:
            return {"ok": False, "error": "解析发布信息失败：%s" % last_parse}
        return {
            "ok": False,
            "error": "连不上 GitHub：%s（已尝试 %d 次）" % (last_connect or "网络异常", attempts),
        }

    tag = str(payload.get("tag_name") or "").strip()
    version = ".".join(str(part) for part in parse_version(tag))
    assets = payload.get("assets") or []
    installer = pick_installer(assets)
    portable = pick_portable(assets)
    kind = kind or wanted_asset_kind()
    target = portable if kind == "portable" else installer
    info = {
        "ok": True,
        "error": "",
        "repo": repo,
        "tag": tag,
        "version": version,
        "name": str(payload.get("name") or tag),
        "notes": str(payload.get("body") or "").strip(),
        "html_url": str(payload.get("html_url") or (RELEASE_PAGE % repo)),
        "published_at": str(payload.get("published_at") or ""),
        "asset": installer,
        "portable": portable,
        "target": target,
        "assets": [
            {"name": str(item.get("name") or ""),
             "size": int(item.get("size") or 0),
             "url": str(item.get("browser_download_url") or item.get("url") or "")}
            for item in assets
        ],
        "has_update": is_newer(tag),
    }
    if info["has_update"] and target is None:
        want = "便携版（文件名带 portable）" if kind == "portable" else "安装包（文件名带 Setup）"
        info["error"] = "新版本里没找到%s" % want
        info["ok"] = False
    return info


def _asset_view(item):
    return {
        "name": str(item.get("name") or ""),
        "size": int(item.get("size") or 0),
        "url": str(item.get("browser_download_url") or item.get("url") or ""),
        "digest": str(item.get("digest") or ""),
    }


def pick_installer(assets):
    """挑安装包：优先带 Setup 的，排除便携版、校验文件、签名文件。"""
    candidates = []
    for item in assets or []:
        name = str(item.get("name") or "")
        url = str(item.get("browser_download_url") or item.get("url") or "")
        lower = name.lower()
        if not url or not lower.endswith(".exe"):
            continue
        if any(bad in lower for bad in ("portable", "onefile", "sha256", ".sig", "checksum")):
            continue
        score = 0
        if "setup" in lower or "installer" in lower or "安装" in name:
            score += 2
        if appinfo.APP_ID.lower() in lower.replace("-", "").replace("_", ""):
            score += 1
        candidates.append((score, name, item))
    if not candidates:
        return None
    candidates.sort(key=lambda row: (-row[0], row[1]))
    return _asset_view(candidates[0][2])


def pick_portable(assets):
    """挑便携版自替换文件：.exe 且文件名带 portable。"""
    candidates = []
    for item in assets or []:
        name = str(item.get("name") or "")
        url = str(item.get("browser_download_url") or item.get("url") or "")
        lower = name.lower()
        if not url or not lower.endswith(".exe") or "portable" not in lower:
            continue
        candidates.append((name, item))
    if not candidates:
        return None
    candidates.sort(key=lambda row: row[0])
    return _asset_view(candidates[0][1])


def download_dir():
    """安装包缓存目录：跟着配置目录走（隔离 APPDATA 时不会写到真实目录）。"""
    path = os.path.join(store_mod.config_dir(), "cache", "updates")
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass
    return path


def partial_size(asset, dest_dir=None):
    if not asset or not asset.get("name"):
        return 0
    path = os.path.join(dest_dir or download_dir(), os.path.basename(asset["name"]) + ".part")
    try:
        return os.path.getsize(path) if os.path.isfile(path) else 0
    except OSError:
        return 0


def sha256_file(path):
    try:
        hasher = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(CHUNK), b""):
                hasher.update(chunk)
        return hasher.hexdigest()
    except OSError:
        return ""


def download_urls(asset):
    """下载候选地址：GitHub 资产先走国内 OSS 镜像，镜像没有或挂了再回退 GitHub。"""
    primary = str((asset or {}).get("url") or "").strip()
    name = os.path.basename(str((asset or {}).get("name") or ""))
    urls = []
    host = (urllib.parse.urlparse(primary).hostname or "").lower()
    is_github = host == "github.com" or host.endswith(".github.com") or host.endswith(".githubusercontent.com")
    if DOWNLOAD_MIRROR and name and is_github:
        urls.append(DOWNLOAD_MIRROR % urllib.parse.quote(name))
    if primary and primary not in urls:
        urls.append(primary)
    return urls


def download(asset, dest_dir=None, progress=None, cancel=None,
             timeout=DOWNLOAD_TIMEOUT, retries=DOWNLOAD_RETRIES):
    """下载升级包；progress(已下载, 总大小)，cancel() 返回 True 就中断。

    先尝试国内 OSS 镜像，镜像没传或连不上再回退 GitHub 原地址；单次中断会保留
    .part 并从断点带 Range 自动续传，每个地址最多重试到总次数；取消才删半截文件。
    下完核对体积与 release 里的 sha256 摘要，两项都对才改名。
    返回 (ok, path_or_empty, error_text)。
    """
    urls = download_urls(asset)
    if not urls:
        return False, "", "没有可下载的升级包"
    dest_dir = dest_dir or download_dir()
    os.makedirs(dest_dir, exist_ok=True)
    name = os.path.basename(asset.get("name") or "Update.exe")
    target = os.path.join(dest_dir, name)
    part = target + ".part"
    total = int(asset.get("size") or 0)
    digest = str(asset.get("digest") or "")
    attempts = max(1, int(retries) + 1)
    last_error = ""
    last_timeout = ""
    missing_asset = False
    completed = False
    total_attempts = 0

    for index, url in enumerate(urls):
        is_primary = index == len(urls) - 1
        # 镜像最多试 2 次，别在镜像上耗太久；GitHub 原地址允许试满
        url_attempts = attempts if is_primary else min(2, attempts)
        for attempt in range(url_attempts):
            total_attempts += 1
            if cancel is not None and cancel():
                if os.path.isfile(part):
                    try:
                        os.remove(part)
                    except OSError:
                        pass
                return False, "", "已取消下载"

            base = os.path.getsize(part) if os.path.isfile(part) else 0
            if total and base > total:
                base = 0
                try:
                    os.remove(part)
                except OSError:
                    pass
            if total and base == total:
                completed = True
                break

            headers = {"User-Agent": USER_AGENT, "Accept": "application/octet-stream"}
            if base:
                headers["Range"] = "bytes=%d-" % base
            request = urllib.request.Request(url, headers=headers)
            skip_url = False
            try:
                with _opener().open(request, timeout=timeout) as response:
                    status = getattr(response, "status", 200)
                    resumed = bool(base and status == 206)
                    mode = "ab" if resumed else "wb"
                    if not resumed:
                        base = 0
                    done = base
                    with open(part, mode) as handle:
                        while True:
                            if cancel is not None and cancel():
                                handle.close()
                                try:
                                    os.remove(part)
                                except OSError:
                                    pass
                                return False, "", "已取消下载"
                            chunk = response.read(CHUNK)
                            if not chunk:
                                break
                            handle.write(chunk)
                            done += len(chunk)
                            if progress is not None:
                                progress(done, total or done)
                actual = os.path.getsize(part) if os.path.isfile(part) else 0
                if total and actual < total:
                    last_error = "下载不完整（%d / %d 字节）" % (actual, total)
                else:
                    completed = True
                    break
            except urllib.error.HTTPError as exc:
                if exc.code in (403, 404):
                    if is_primary and exc.code == 404:
                        missing_asset = True
                        last_error = "安装包不存在（HTTP 404），可能这个 Release 的资产被删了"
                    else:
                        last_error = "下载源返回 HTTP %s" % exc.code
                    skip_url = True
                elif exc.code == 416:
                    if os.path.isfile(part):
                        try:
                            os.remove(part)
                        except OSError:
                            pass
                    last_error = "下载断点失效，已从头重下"
                    if attempt < url_attempts - 1:
                        time.sleep(RETRY_BACKOFF * (attempt + 1))
                        continue
                elif (exc.code == 429 or 500 <= exc.code < 600) and attempt < url_attempts - 1:
                    last_error = "HTTP %s" % exc.code
                    time.sleep(RETRY_BACKOFF * (attempt + 1))
                    continue
                elif is_primary:
                    return False, "", "HTTP %s" % exc.code
                else:
                    last_error = "下载源返回 HTTP %s" % exc.code
                    skip_url = True
            except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
                reason = getattr(exc, "reason", exc)
                if isinstance(exc, TimeoutError) or isinstance(reason, TimeoutError) \
                        or "timed out" in str(exc).lower() or "timed out" in str(reason).lower():
                    last_timeout = str(reason) or "timed out"
                    last_error = "连接下载源超时"
                else:
                    last_error = "连接中断：%s" % (reason,)

            if skip_url:
                break
            if attempt < url_attempts - 1:
                time.sleep(RETRY_BACKOFF * (attempt + 1))

        if completed:
            break

    actual = os.path.getsize(part) if os.path.isfile(part) else 0
    if not completed:
        keep_hint = "，已保留断点，可再点「立即更新」继续续传" if actual else ""
        if missing_asset:
            return False, "", last_error
        if last_timeout:
            return False, "", "下载超时（已尝试 %d 次）%s" % (total_attempts, keep_hint)
        if last_error:
            return False, "", "%s（已尝试 %d 次）%s" % (last_error, total_attempts, keep_hint)
        return False, "", "下载不完整（%d / %d 字节）%s" % (actual, total, keep_hint)

    if digest:
        actual = sha256_file(part)
        expected = digest.split(":", 1)[-1].lower()
        if actual and actual != expected:
            try:
                os.remove(part)
            except OSError:
                pass
            return False, "", "校验和不一致，已删除下载文件"
    os.replace(part, target)
    return True, target, ""


# ---------------------------------------------------------------- 安装
def child_env(source=None):
    """给要启动的子进程一份干净的环境变量。

    PyInstaller onefile 的引导器会给进程注入 _PYI_ARCHIVE_FILE、_PYI_APPLICATION_HOME_DIR、
    _PYI_PARENT_PROCESS_LEVEL 等变量。从 Python 进程里直接 start 同路径的新 exe 时，
    新 exe 的引导器看到这些变量，会以为自己是旧进程解包出来的子进程，不重新解包，
    直接去旧进程的 %TEMP%\\_MEIxxxx 里加载 python312.dll——旧进程一退出那个目录就被删了，
    于是弹「Failed to load Python DLL ... 找不到指定的模块」。清掉它们，再带上
    PYINSTALLER_RESET_ENVIRONMENT=1 让引导器按顶层进程重新解包。
    """
    env = dict(os.environ if source is None else source)
    for key in list(env):
        upper = key.upper()
        if upper.startswith("_PYI") or upper.startswith("_MEIPASS"):
            env.pop(key, None)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def install(path, silent=True):
    """调起 Inno 安装包。静默安装结束后安装包会按自己的 [Run] 段重新拉起新版本。"""
    if not path or not os.path.isfile(path):
        return False, "安装包不存在：%s" % path
    args = [path]
    if silent:
        args += ["/SILENT", "/NORESTART", "/CLOSEAPPLICATIONS"]
    try:
        subprocess.Popen(args, close_fds=True, env=child_env())
        return True, ""
    except OSError as exc:
        return False, "启动安装包失败：%s" % exc


def swap_script_text(target_exe, new_file, wait_ms=1800):
    """便携版自替换 bat：等本进程退出 → 旧 exe 改名 .old → 新 exe 放到位 → 启动 → 清理。

    bat 里再显式清一遍 PyInstaller 变量并带重置标记，双保险防止新 exe 复用旧 _MEI 目录。
    """
    lines = [
        "@echo off",
        "setlocal",
        'set "_PYI_APPLICATION_HOME_DIR="',
        'set "_PYI_ARCHIVE_FILE="',
        'set "_PYI_PARENT_PROCESS_LEVEL="',
        'set "_PYI_SPLASH_IPC="',
        'set "_MEIPASS2="',
        'set "_MEIPASS="',
        'set "PYINSTALLER_RESET_ENVIRONMENT=1"',
        'set "TARGET=%s"' % target_exe,
        'set "NEW=%s"' % new_file,
        "ping -n 1 -w %d 127.0.0.1 >nul" % int(wait_ms),
        "set /a N=0",
        ":swap",
        'move /y "%TARGET%" "%TARGET%.old" >nul 2>nul',
        "if errorlevel 1 goto retry",
        'move /y "%NEW%" "%TARGET%" >nul 2>nul',
        "if errorlevel 1 goto rollback",
        'del /f /q "%TARGET%.old" >nul 2>nul',
        'start "" "%TARGET%"',
        '(goto) 2>nul & del /f /q "%~f0"',
        "exit /b 0",
        ":rollback",
        'move /y "%TARGET%.old" "%TARGET%" >nul 2>nul',
        ":retry",
        "set /a N+=1",
        "if %N% GEQ 30 goto fail",
        "ping -n 2 -w 500 127.0.0.1 >nul",
        "goto swap",
        ":fail",
        "exit /b 1",
    ]
    return "\r\n".join(lines) + "\r\n"


def apply_portable(new_file, target_exe=None, wait_ms=1800):
    """便携版升级：写自替换脚本并启动它；调用方随后要退出本进程（并恢复桌面图标）。"""
    new_file = os.path.abspath(new_file or "")
    target_exe = os.path.abspath(target_exe or sys.executable or "")
    if not os.path.isfile(new_file):
        return False, "升级文件不存在：%s" % new_file
    if not target_exe or not os.path.isfile(target_exe):
        return False, "找不到当前的 exe：%s" % target_exe
    try:
        folder = tempfile.mkdtemp(prefix="wc_org_upd_")
        bat = os.path.join(folder, "swap.bat")
        text = swap_script_text(target_exe, new_file, wait_ms=wait_ms)
        with open(bat, "w", encoding="gbk", errors="replace", newline="") as handle:
            handle.write(text)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(["cmd.exe", "/c", bat], creationflags=flags, close_fds=True, env=child_env())
        return True, ""
    except OSError as exc:
        return False, "启动自替换脚本失败：%s" % exc


def open_release_page(url=None, repo=None):
    target = url or (RELEASE_PAGE % (repo or repo_name()))
    try:
        import webbrowser
        webbrowser.open(target)
    except Exception:  # noqa: BLE001
        pass
    return target