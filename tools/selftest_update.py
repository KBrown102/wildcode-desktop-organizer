# -*- coding: utf-8 -*-
"""更新链路自检：本地假 GitHub API + 假升级包，不联网、不装系统、不碰真实桌面。

覆盖：
    版本比较 / 资产挑选 / check 各分支（有新版本、已是最新、404、403、缺资产）
    下载：全新、断点续传（Range/206）、体积不符、sha256 不符、取消
    配置：auto / interval / last_check / skipped
    便携版自替换：写 bat 并真实执行一次换文件（用 where.exe 改名的假 exe）
    界面（offscreen）：发现新版本对话框三个按钮、检查线程、下载线程、控制器分支

用法：
    py -3.12 tools\\selftest_update.py
"""

import hashlib
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["WC_ORGANIZER_NO_UPDATE"] = "1"
ISOLATED = tempfile.mkdtemp(prefix="wc_upd_selftest_")
os.environ["APPDATA"] = ISOLATED

from organizer import appinfo, updater  # noqa: E402
from organizer import store as store_mod  # noqa: E402

LINES = []
FAILS = [0]


def check(name, cond, extra=""):
    ok = bool(cond)
    if not ok:
        FAILS[0] += 1
    LINES.append(("PASS" if ok else "FAIL") + " | " + name + ((" | " + str(extra)) if extra != "" else ""))
    print(LINES[-1], flush=True)
    return ok


def sha(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


INSTALLER = b"MZ" + os.urandom(320 * 1024)
PORTABLE = b"MZ" + os.urandom(220 * 1024)
# 夹具版本固定比当前 appinfo 版本高，避免每次发版后“有新版本”用例失效
VERSION = "9.9.0.0"

PAYLOAD_NEW = {
    "tag_name": "v" + VERSION,
    "name": "WildCode 桌面整理 v" + VERSION,
    "body": "测试更新说明\n- 第一条\n- 第二条",
    "html_url": "https://github.com/test/repo/releases/tag/v" + VERSION,
    "published_at": "2026-12-25T10:00:00Z",
    "assets": [
        {"name": "WildCode-Desktop-Organizer-Setup-%s.exe" % VERSION, "size": len(INSTALLER),
         "browser_download_url": "/dl/setup", "digest": sha(INSTALLER)},
        {"name": "WildCode-DesktopOrganizer-%s-portable.exe" % VERSION, "size": len(PORTABLE),
         "browser_download_url": "/dl/portable", "digest": sha(PORTABLE)},
        {"name": "SHA256SUMS-%s.txt" % VERSION, "size": 10,
         "browser_download_url": "/dl/sums", "digest": ""},
    ],
}
PAYLOAD_OLD = dict(PAYLOAD_NEW, tag_name="v0.9.0.0", name="old")
PAYLOAD_NO_ASSET = dict(PAYLOAD_NEW, assets=[PAYLOAD_NEW["assets"][2]])
STATE = {"range_headers": [], "hits": 0}
BAD_DIGEST = dict(PAYLOAD_NEW["assets"][0], digest="sha256:" + "0" * 64)
WRONG_SIZE = dict(PAYLOAD_NEW["assets"][0], size=len(INSTALLER) + 999)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    cut_once = False

    def log_message(self, *_args):
        pass

    def _send(self, code, data, ctype="application/json", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def _json(self, payload, code=200):
        import json
        self._send(code, json.dumps(payload).encode("utf-8"))

    def do_GET(self):  # noqa: N802
        STATE["hits"] += 1
        path = urllib.parse.urlparse(self.path).path
        if path == "/dl/setup":
            return self._download(INSTALLER)
        if path == "/dl/portable":
            return self._download(PORTABLE)
        if path.endswith("/releases/latest"):
            repo = path.split("/repos/")[-1].split("/releases/latest")[0]
            if repo == "test/404":
                return self._json({"message": "Not Found"}, 404)
            if repo == "test/lim":
                return self._json({"message": "rate limited"}, 403)
            if repo == "test/old":
                return self._json(PAYLOAD_OLD)
            if repo == "test/noasset":
                return self._json(PAYLOAD_NO_ASSET)
            return self._json(PAYLOAD_NEW)
        self._json({"message": "not found"}, 404)

    def _download(self, data):
        rng = self.headers.get("Range")
        if Handler.cut_once and not rng:
            Handler.cut_once = False
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data[:100 * 1024])
            self.wfile.flush()
            self.close_connection = True
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            return
        if rng and rng.startswith("bytes="):
            STATE["range_headers"].append(rng)
            start = int(rng.split("=")[1].split("-")[0])
            chunk = data[start:]
            self.send_response(206)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, len(data) - 1, len(data)))
            self.send_header("Content-Length", str(len(chunk)))
            self.end_headers()
            self.wfile.write(chunk)
            return
        self._send(200, data, "application/octet-stream")


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % server.server_address[1]
    updater.API_URL = base + "/repos/%s/releases/latest"
    updater.RETRY_BACKOFF = 0.01
    PAYLOAD_NEW["assets"][0]["browser_download_url"] = base + "/dl/setup"
    PAYLOAD_NEW["assets"][1]["browser_download_url"] = base + "/dl/portable"
    PAYLOAD_NEW["assets"][2]["browser_download_url"] = base + "/dl/sums"
    BAD_DIGEST["browser_download_url"] = base + "/dl/setup"
    WRONG_SIZE["browser_download_url"] = base + "/dl/setup"
    BAD_DIGEST["url"] = base + "/dl/setup"
    WRONG_SIZE["url"] = base + "/dl/setup"

    # ---------------- 版本比较 ----------------
    check("版本解析 v2.3.4 -> (2,3,4)", updater.parse_version("v2.3.4") == (2, 3, 4))
    check("is_newer v1.2.0.0 > 1.0.0.0", updater.is_newer("v1.2.0.0", "1.0.0.0"))
    check("is_newer 1.0.0.0 不大于自己", not updater.is_newer("1.0.0.0", "1.0.0.0"))
    check("is_newer 1.0.0.1 > 1.0.0.0", updater.is_newer("1.0.0.1", "1.0.0.0"))
    check("is_newer v1.0 等于 1.0.0.0", not updater.is_newer("v1.0", "1.0.0.0"))
    check("is_newer 1.10.0.0 > 1.9.9.9", updater.is_newer("1.10.0.0", "1.9.9.9"))
    check("appinfo 当前版本四段", len(appinfo.version_text().split(".")) == 4, appinfo.version_text())

    # ---------------- 资产挑选 ----------------
    assets = PAYLOAD_NEW["assets"] + [
        {"name": "WildCode-Desktop-Organizer-Setup-1.2.0.0.exe.sha256", "size": 1, "browser_download_url": "/x"},
        {"name": "other-tool-setup.exe", "size": 1, "browser_download_url": "/y"},
        {"name": "WildCodeDesktopOrganizer-portable.exe", "size": 1, "browser_download_url": "/z"},
    ]
    picked = updater.pick_installer(assets)
    check("pick_installer 挑中 Setup 安装包", picked and picked["name"].startswith("WildCode-Desktop-Organizer-Setup-"), picked and picked["name"])
    port_picked = updater.pick_portable(assets)
    check("pick_portable 挑中 portable", port_picked and "portable" in port_picked["name"], port_picked and port_picked["name"])
    check("pick_installer 排除 portable / 校验文件", updater.pick_installer([assets[-1], assets[3]]) is None)

    # ---------------- check 分支 ----------------
    info = updater.check("test/repo", timeout=5, kind="installer")
    check("check 成功且有新版本", info["ok"] and info["has_update"], info.get("error"))
    check("check 版本号解析为 9.9.0.0", info["version"] == VERSION, info["version"])
    check("check 安装形态 target 是 Setup", info["target"]["name"].endswith("Setup-%s.exe" % VERSION), info["target"]["name"])
    check("check 同时返回便携版资产", info["portable"]["name"].endswith("portable.exe"), info["portable"]["name"])
    check("check 带出更新说明与发布页", "第一条" in info["notes"] and info["html_url"].endswith(VERSION))
    info_p = updater.check("test/repo", timeout=5, kind="portable")
    check("check 便携形态 target 是 portable", info_p["ok"] and info_p["target"]["name"].endswith("portable.exe"), info_p["target"]["name"] if info_p["target"] else info_p.get("error"))
    info_old = updater.check("test/old", timeout=5)
    check("check 旧版本 -> has_update False", info_old["ok"] and not info_old["has_update"], info_old.get("version"))
    info_404 = updater.check("test/404", timeout=5)
    check("check 404 -> 仓库或 release 不存在", (not info_404["ok"]) and "不存在" in info_404["error"], info_404.get("error"))
    info_403 = updater.check("test/lim", timeout=5)
    check("check 403 -> 限流提示", (not info_403["ok"]) and "限流" in info_403["error"], info_403.get("error"))
    info_na = updater.check("test/noasset", timeout=5, kind="installer")
    check("check 有新版本但缺安装包 -> 报错", (not info_na["ok"]) and "没找到安装包" in info_na["error"], info_na.get("error"))
    info_np = updater.check("test/noasset", timeout=5, kind="portable")
    check("check 便携形态缺便携包 -> 报错", (not info_np["ok"]) and "便携版" in info_np["error"], info_np.get("error"))
    check("源码模式 wanted_asset_kind = installer", updater.wanted_asset_kind() == "installer")

    # 网络抖动重试：第一次读超时，第二次成功；连续超时要明确报超时
    orig_fetch = updater._fetch_latest
    orig_backoff = updater.RETRY_BACKOFF
    updater.RETRY_BACKOFF = 0
    flaky = {"n": 0}
    def flaky_fetch(repo, timeout):
        flaky["n"] += 1
        if flaky["n"] == 1:
            raise TimeoutError("The read operation timed out")
        return orig_fetch(repo, timeout)
    updater._fetch_latest = flaky_fetch
    try:
        info_retry = updater.check("test/repo", timeout=5, kind="installer", retries=1)
    finally:
        updater._fetch_latest = orig_fetch
    check("首读超时后自动重试成功", info_retry["ok"] and flaky["n"] == 2, (info_retry.get("error"), flaky["n"]))
    updater._fetch_latest = lambda repo, timeout: (_ for _ in ()).throw(TimeoutError("The read operation timed out"))
    try:
        info_to = updater.check("test/repo", timeout=5, retries=1)
    finally:
        updater._fetch_latest = orig_fetch
        updater.RETRY_BACKOFF = orig_backoff
    check("连续超时 -> 提示连接超时而不是解析失败",
          (not info_to["ok"]) and "超时" in info_to["error"] and "解析" not in info_to["error"],
          info_to.get("error"))
    check("默认检查超时已放宽到 15 秒且重试 2 次",
          updater.CHECK_TIMEOUT == 15 and updater.CHECK_RETRIES == 2,
          (updater.CHECK_TIMEOUT, updater.CHECK_RETRIES))

    # ---------------- 下载 ----------------
    setup_asset = info["target"]
    dest = os.path.join(ISOLATED, "dl")
    progress = []
    ok, path, err = updater.download(setup_asset, dest_dir=dest, progress=lambda d, t: progress.append((d, t)), timeout=5)
    check("全新下载成功", ok and os.path.isfile(path), err)
    check("下载内容与源一致", ok and open(path, "rb").read() == INSTALLER)
    check("下载进度回调有值且末值等于总大小", bool(progress) and progress[-1][0] == len(INSTALLER), progress[-1] if progress else None)
    check("下载后清理 .part", not os.path.exists(os.path.join(dest, os.path.basename(setup_asset["name"]) + ".part")))

    # 断点续传
    dest2 = os.path.join(ISOLATED, "dl2")
    os.makedirs(dest2, exist_ok=True)
    part_name = os.path.basename(setup_asset["name"]) + ".part"
    with open(os.path.join(dest2, part_name), "wb") as handle:
        handle.write(INSTALLER[:100 * 1024])
    STATE["range_headers"].clear()
    ok, path2, err2 = updater.download(setup_asset, dest_dir=dest2, timeout=5)
    check("半截 .part 走 Range 续传成功", ok and open(path2, "rb").read() == INSTALLER and any(h.startswith("bytes=102400-") for h in STATE["range_headers"]),
          err2 or STATE["range_headers"])

    # 断流后自动续传：首次只给 100KB 就断开，后续请求带 Range 接着下
    retry_dir = os.path.join(ISOLATED, "dl_retry")
    Handler.cut_once = True
    retry_seen = []
    ok_retry, path_retry, err_retry = updater.download(
        setup_asset, dest_dir=retry_dir, timeout=5,
        progress=lambda d, t: retry_seen.append(d))
    check("断流后自动续传成功", ok_retry and open(path_retry, "rb").read() == INSTALLER, err_retry)
    check("自动续传进度走到总大小",
          bool(retry_seen) and retry_seen[-1] == len(INSTALLER), retry_seen[-1:])

    # 体积不符
    ok, path3, err3 = updater.download(WRONG_SIZE, dest_dir=os.path.join(ISOLATED, "dl3"), timeout=5)
    check("体积不符 -> 报下载不完整", (not ok) and "不完整" in err3, err3)
    check("体积不符后保留断点等续传",
          os.path.exists(os.path.join(ISOLATED, "dl3", os.path.basename(WRONG_SIZE["name"]) + ".part")))

    # sha256 不符
    ok, path4, err4 = updater.download(BAD_DIGEST, dest_dir=os.path.join(ISOLATED, "dl4"), timeout=5)
    check("sha256 不符 -> 报校验和不一致并删文件", (not ok) and "校验和" in err4 and not os.path.exists(os.path.join(ISOLATED, "dl4", os.path.basename(BAD_DIGEST["name"]))), err4)

    # 取消
    ok, path5, err5 = updater.download(setup_asset, dest_dir=os.path.join(ISOLATED, "dl5"), cancel=lambda: True, timeout=5)
    check("取消下载 -> 已取消下载", (not ok) and err5 == "已取消下载", err5)

    # 国内 OSS 镜像优先；非 GitHub 地址不套镜像；镜像能下时直接从镜像完成
    gh_asset = dict(
        setup_asset,
        url="https://github.com/KBrown102/wildcode-desktop-organizer/releases/download/v%s/%s"
            % (VERSION, setup_asset["name"]))
    urls = updater.download_urls(gh_asset)
    check("GitHub 资产先走 OSS 镜像",
          len(urls) == 2 and "aliyuncs.com" in urls[0] and urls[1] == gh_asset["url"], urls)
    check("非 GitHub 地址不套镜像", updater.download_urls(setup_asset) == [setup_asset["url"]])
    old_mirror = updater.DOWNLOAD_MIRROR
    updater.DOWNLOAD_MIRROR = base + "/dl/setup?name=%s"
    try:
        ok_mirror, path_mirror, err_mirror = updater.download(
            gh_asset, dest_dir=os.path.join(ISOLATED, "dl_mirror"), timeout=5)
        check("镜像可用时直接走镜像下载",
              ok_mirror and open(path_mirror, "rb").read() == INSTALLER, err_mirror)
    finally:
        updater.DOWNLOAD_MIRROR = old_mirror

    # ---------------- 配置 / 自动检查策略 ----------------
    store = store_mod.Store(os.path.join(ISOLATED, "cfg", "config.json"))
    check("Store 默认带 update 段", set(store.data.get("update", {}).keys()) >= {"auto", "interval_hours", "last_check", "skipped"}, store.data.get("update"))
    allowed, _why = updater.should_auto_check(store)
    check("首次启动应自动检查", allowed)
    updater.mark_checked(store)
    allowed, why = updater.should_auto_check(store)
    check("刚检查过 24 小时内不再查", (not allowed) and "不到" in why, why)
    updater.save_state(store, last_check=int(time.time()) - 25 * 3600)
    allowed, _why = updater.should_auto_check(store)
    check("超过间隔后再次自动检查", allowed)
    updater.save_state(store, auto=False)
    allowed, why = updater.should_auto_check(store)
    check("关闭自动检查 -> 不查", (not allowed) and "已关闭" in why, why)
    updater.save_state(store, auto=True)
    check("needs_attention 对新版本为 True", updater.needs_attention(store, info))
    updater.skip_version(store, VERSION)
    check("跳过该版本后 needs_attention 为 False", not updater.needs_attention(store, info))
    reloaded = store_mod.Store(os.path.join(ISOLATED, "cfg", "config.json"))
    check("更新配置已落盘", updater.state(reloaded).get("skipped") == VERSION, updater.state(reloaded))
    check("last_check_text 有格式化时间", "-" in updater.last_check_text(store), updater.last_check_text(store))

    # ---------------- 便携版自替换（真实执行） ----------------
    swap_dir = os.path.join(ISOLATED, "swap")
    os.makedirs(swap_dir, exist_ok=True)
    src_exe = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "where.exe")
    target_exe = os.path.join(swap_dir, "WildCode 桌面整理 portable.exe")  # 故意带空格和中文，验证引号
    with open(src_exe, "rb") as handle:
        old_bytes = handle.read()
    new_bytes = old_bytes + b"NEWVER-" + VERSION.encode()
    with open(target_exe, "wb") as handle:
        handle.write(old_bytes)
    new_path = os.path.join(swap_dir, "download-new.exe")
    with open(new_path, "wb") as handle:
        handle.write(new_bytes)
    text = updater.swap_script_text(target_exe, new_path, wait_ms=100)
    check("自替换脚本带引号保护与启动/重试", '"%TARGET%"' in text and "start" in text and ":retry" in text)

    # 回归：onefile 自替换后新 exe 报 "Failed to load Python DLL ...\_MEIxxx\python312.dll"
    # 根因是子进程继承了 PyInstaller 注入的 _PYI_* 变量，新 exe 复用旧进程的 _MEI 解包目录。
    fake_env = dict(os.environ)
    fake_env.update({
        "_PYI_APPLICATION_HOME_DIR": r"C:\Temp\_MEI00007f602",
        "_PYI_ARCHIVE_FILE": target_exe,
        "_PYI_PARENT_PROCESS_LEVEL": "1",
        "_PYI_SPLASH_IPC": "0",
        "_MEIPASS2": r"C:\Temp\_MEI00007f602",
        "WC_KEEP_ME": "ok",
    })
    clean = updater.child_env(fake_env)
    check("child_env 清掉 PyInstaller onefile 变量并保留其他变量",
          not any(k.upper().startswith(("_PYI", "_MEIPASS")) for k in clean)
          and clean.get("PYINSTALLER_RESET_ENVIRONMENT") == "1"
          and clean.get("WC_KEEP_ME") == "ok",
          sorted(k for k in clean if k.upper().startswith(("_PYI", "_MEI"))))
    check("自替换脚本显式清掉 PyInstaller 变量并带重置标记",
          'set "_PYI_APPLICATION_HOME_DIR="' in text
          and 'set "_PYI_ARCHIVE_FILE="' in text
          and 'set "_PYI_PARENT_PROCESS_LEVEL="' in text
          and 'set "PYINSTALLER_RESET_ENVIRONMENT=1"' in text)

    real_popen = updater.subprocess.Popen
    captured = {}

    def fake_popen(args, **kwargs):
        captured["args"] = list(args)
        captured["env"] = kwargs.get("env")
        return object()

    stale = {"_PYI_APPLICATION_HOME_DIR": r"C:\Temp\_MEI00007f602",
             "_PYI_ARCHIVE_FILE": target_exe,
             "_PYI_PARENT_PROCESS_LEVEL": "1"}
    updater.subprocess.Popen = fake_popen
    try:
        for key, value in stale.items():
            os.environ[key] = value
        ok_apply, msg_apply = updater.apply_portable(new_path, target_exe, wait_ms=100)
        apply_env = captured.get("env") or {}
        captured.clear()
        ok_install, msg_install = updater.install(new_path, silent=True)
        install_env = captured.get("env") or {}
    finally:
        updater.subprocess.Popen = real_popen
        for key in stale:
            os.environ.pop(key, None)
    check("apply_portable 给自替换脚本干净环境",
          ok_apply and isinstance(apply_env, dict)
          and not any(k.upper().startswith(("_PYI", "_MEIPASS")) for k in apply_env)
          and apply_env.get("PYINSTALLER_RESET_ENVIRONMENT") == "1",
          msg_apply)
    check("install() 调起安装包时也给干净环境",
          ok_install and isinstance(install_env, dict)
          and not any(k.upper().startswith(("_PYI", "_MEIPASS")) for k in install_env)
          and install_env.get("PYINSTALLER_RESET_ENVIRONMENT") == "1",
          msg_install)
    check("安装版仍带静默参数调起", captured.get("args") == [new_path, "/SILENT", "/NORESTART", "/CLOSEAPPLICATIONS"], captured.get("args"))

    started, msg = updater.apply_portable(new_path, target_exe, wait_ms=100)
    check("apply_portable 启动自替换脚本", started, msg)
    replaced = False
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            with open(target_exe, "rb") as handle:
                if handle.read() == new_bytes:
                    replaced = True
                    break
        except OSError:
            pass
        time.sleep(0.2)
    check("自替换完成：目标 exe 已变成新版本字节", replaced)
    time.sleep(1.0)
    check("自替换后旧文件与下载文件已清理", (not os.path.exists(target_exe + ".old")) and (not os.path.exists(new_path)))

    # ---------------- 界面（offscreen） ----------------
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication, QLabel, QPushButton

    qapp = QApplication.instance() or QApplication(sys.argv[:1])
    from organizer import update_ui
    from organizer.app import OrganizerApp

    def run_dialog(button_text):
        dlg = update_ui.UpdateDialog(info, manual=True)
        labels = [w.text() for w in dlg.findChildren(QLabel)]
        buttons = {b.text(): b for b in dlg.findChildren(QPushButton)}
        hit = buttons.get(button_text)
        if hit is not None:
            QTimer.singleShot(30, hit.click)
        dlg.exec()
        dlg.deleteLater()
        return dlg.choice, labels, sorted(buttons.keys())

    choice, labels, btn_texts = run_dialog("立即更新")
    check("更新对话框：点立即更新 -> choice=update", choice == "update", choice)
    check("更新对话框：标题/版本/资产行齐全", any("发现新版本" in t and VERSION in t for t in labels)
          and any("当前版本" in t for t in labels) and any("Setup" in t for t in labels), labels)
    check("更新对话框：三个按钮都在", set(btn_texts) >= {"立即更新", "稍后", "跳过此版本"}, btn_texts)
    choice, _labels, _btns = run_dialog("稍后")
    check("更新对话框：点稍后 -> choice=later", choice == "later", choice)
    choice, _labels, _btns = run_dialog("跳过此版本")
    check("更新对话框：点跳过 -> choice=skip", choice == "skip", choice)
    dlg = update_ui.UpdateDialog(info, manual=True)
    dlg.deleteLater()
    notes_widgets = dlg.findChildren(update_ui.QPlainTextEdit)
    check("更新对话框：说明正文带出 notes", bool(notes_widgets) and "第一条" in notes_widgets[0].toPlainText())

    # 检查线程
    loop = QEventLoop()
    got = {}
    thread = update_ui.UpdateCheckThread("test/repo")
    thread.result.connect(lambda payload: (got.update(payload), loop.quit()))
    thread.start()
    QTimer.singleShot(8000, loop.quit)
    loop.exec()
    thread.wait(3000)
    check("UpdateCheckThread 拿回 has_update", got.get("ok") and got.get("has_update") and got.get("version") == VERSION, got.get("error") or got.get("version"))

    # 下载线程
    loop2 = QEventLoop()
    result = {}
    seen = []
    dl = update_ui.UpdateDownloadThread(info["target"], os.path.join(ISOLATED, "dl_thread"))
    dl.progress.connect(lambda d, t: seen.append((d, t)))
    dl.done.connect(lambda ok_, path_, err_: (result.update(ok=ok_, path=path_, err=err_), loop2.quit()))
    dl.start()
    QTimer.singleShot(10000, loop2.quit)
    loop2.exec()
    dl.wait(3000)
    check("UpdateDownloadThread 下载完成且文件正确", result.get("ok") and open(result.get("path"), "rb").read() == INSTALLER, result.get("err"))
    check("UpdateDownloadThread 发过进度信号", bool(seen), seen[-1] if seen else None)

    # 控制器分支（不启动 overlay / 不碰桌面）
    ctrl = OrganizerApp(qapp, store=store_mod.Store(os.path.join(ISOLATED, "cfg2", "config.json")))
    calls = []
    ctrl.notify = lambda text, title=None: calls.append(("notify", text))
    ctrl.quit = lambda: calls.append(("quit", ""))

    class FakeBox:
        @staticmethod
        def information(*args, **kwargs):
            calls.append(("info", args[2] if len(args) > 2 else ""))

        @staticmethod
        def warning(*args, **kwargs):
            calls.append(("warn", args[2] if len(args) > 2 else ""))

    import organizer.app as app_mod
    real_box = app_mod.QMessageBox
    app_mod.QMessageBox = FakeBox
    try:
        # 手动检查：已是最新
        ctrl._on_checked({"ok": True, "has_update": False, "version": appinfo.version_text()}, manual=True)
        check("控制器：已是最新给出提示", any(k == "info" and "已是最新版本" in v for k, v in calls), calls)
        calls.clear()
        # 手动检查失败
        ctrl._on_checked({"ok": False, "error": "连不上 GitHub"}, manual=True)
        check("控制器：检查失败弹警告", any(k == "warn" and "连不上 GitHub" in v for k, v in calls), calls)
        calls.clear()
        # 自动检查失败不打扰
        ctrl._on_checked({"ok": False, "error": "连不上 GitHub"}, manual=False)
        check("控制器：自动检查失败静默", not calls, calls)

        # 跳过版本
        class FakeDialog:
            def __init__(self, *args, **kwargs):
                self.choice = "skip"

            def exec(self):
                return 0

        real_dialog = app_mod.update_ui.UpdateDialog
        app_mod.update_ui.UpdateDialog = FakeDialog
        try:
            updater.save_state(ctrl.store, skipped="")
            ctrl._on_checked(info, manual=True)
            check("控制器：跳过此版本写入 skipped", updater.state(ctrl.store).get("skipped") == VERSION, updater.state(ctrl.store))
        finally:
            app_mod.update_ui.UpdateDialog = real_dialog

        # 自动检查遇到已跳过的版本不弹窗
        calls.clear()

        class BoomDialog:
            def __init__(self, *args, **kwargs):
                calls.append(("dialog", "不该弹出"))

        app_mod.update_ui.UpdateDialog = BoomDialog
        try:
            ctrl._on_checked(info, manual=False)
            check("控制器：已跳过版本自动检查不弹窗", not calls, calls)
        finally:
            app_mod.update_ui.UpdateDialog = real_dialog

        # 下载结果分支：源码模式 -> 打开发布页，不装
        calls.clear()
        opened = []
        real_open = app_mod.updater.open_release_page
        app_mod.updater.open_release_page = lambda url=None, repo=None: (opened.append(url), url or "page")[1]
        try:
            ctrl._on_downloaded(True, "/tmp/x.exe", "", info)
            check("控制器：源码模式下载完打开发布页 + 提示", opened and any(k == "info" and "源码运行" in v for k, v in calls), calls)
            check("控制器：源码模式不退出不安装", not any(k == "quit" for k, v in calls), calls)
        finally:
            app_mod.updater.open_release_page = real_open

        # 安装版：先 quit（恢复桌面图标）再调起安装包
        calls.clear()
        real_frozen = app_mod.updater.is_frozen
        real_installed = app_mod.updater.installed_by_setup
        real_install = app_mod.updater.install
        real_apply = app_mod.updater.apply_portable
        app_mod.updater.is_frozen = lambda: True
        app_mod.updater.installed_by_setup = lambda: True
        app_mod.updater.install = lambda path, silent=True: (calls.append(("install", path)), (True, ""))[1]
        try:
            ctrl._on_downloaded(True, "C:/tmp/Setup.exe", "", info)
            order = [k for k, _v in calls]
            check("控制器：安装版走 quit -> install 顺序", order == ["quit", "install"], calls)
        finally:
            app_mod.updater.is_frozen = real_frozen
            app_mod.updater.installed_by_setup = real_installed
            app_mod.updater.install = real_install

        # 便携版：先 quit 再自替换
        calls.clear()
        app_mod.updater.is_frozen = lambda: True
        app_mod.updater.installed_by_setup = lambda: False
        app_mod.updater.apply_portable = lambda new_file, target_exe=None: (calls.append(("apply", new_file)), (True, ""))[1]
        try:
            ctrl._on_downloaded(True, "C:/tmp/portable.exe", "", info)
            order = [k for k, _v in calls]
            check("控制器：便携版走 quit -> apply_portable 顺序", order == ["quit", "apply"], calls)
        finally:
            app_mod.updater.is_frozen = real_frozen
            app_mod.updater.installed_by_setup = real_installed
            app_mod.updater.apply_portable = real_apply

        # 下载失败 / 取消
        calls.clear()
        ctrl._on_downloaded(False, "", "已取消下载", info)
        check("控制器：取消下载只提醒不报错框", any(k == "notify" for k, v in calls) and not any(k == "warn" for k, v in calls), calls)
        calls.clear()
        ctrl._on_downloaded(False, "", "校验和不一致，已删除下载文件", info)
        check("控制器：下载失败弹警告", any(k == "warn" and "校验和" in v for k, v in calls), calls)
    finally:
        app_mod.QMessageBox = real_box

    server.shutdown()
    total = len(LINES)
    print("\n===== 汇总：%d 项，FAIL=%d =====" % (total, FAILS[0]))
    report = os.path.join(ROOT, "tools", "_update_selftest_report.txt")
    with open(report, "w", encoding="utf-8") as handle:
        handle.write("\n".join(LINES) + "\n\n合计 %d，FAIL=%d\n" % (total, FAILS[0]))
    shutil.rmtree(ISOLATED, ignore_errors=True)
    return 0 if FAILS[0] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())