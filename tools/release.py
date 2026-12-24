# -*- coding: utf-8 -*-
"""一键发版：升版本 → 打包（便携版 + 目录版 → 安装包）→ 签名 → 校验和 →（可选）提交打 tag、推 GitHub、发 Release。

用法：
    py -3.12 tools\\release.py 1.0.1              # 升到 1.0.1.0 并本地打包（不发布）
    py -3.12 tools\\release.py 1.0.1 --publish    # 打包 + 发布 GitHub Release（v1.0.1.0）
    py -3.12 tools\\release.py --publish          # 用当前版本号打包 + 发布
    py -3.12 tools\\release.py --skip-build --publish   # 不重新打包，只发布现有产物

选项：
    --notes-file PATH   更新说明（默认从仓库根 RELEASE_NOTES.md 里取 "## v<版本>" 那一段）
    --repo OWNER/NAME   覆盖更新源仓库（默认 organizer/appinfo.py 的 DEFAULT_UPDATE_REPO）
    --no-sign           跳过代码签名
    --allow-same-tag    同版本号 tag / Release 已存在时继续（只用于补传资产，旧客户端不会把它当新版本）
    --skip-build        跳过打包，直接用 dist 里已有产物

发布凭据：环境变量 GH_TOKEN / GITHUB_TOKEN，没有就找本机 git 凭据（git credential fill host=github.com）。
客户端读的是 https://api.github.com/repos/<repo>/releases/latest ，所以发布后必须验证它返回新 tag 和资产。
"""

import argparse
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")
for _path in (ROOT, TOOLS):
    if _path not in sys.path:
        sys.path.insert(0, _path)

USER_AGENT = "WildCode-DesktopOrganizer-Releaser"
CHUNK = 1024 * 1024
REPO_DESCRIPTION = "WildCode 桌面整理：免费的 Windows 桌面图标分区收纳工具，不收费、不登录、无广告"


# ---------------------------------------------------------------- 基础
def read_version():
    with open(os.path.join(ROOT, "organizer", "appinfo.py"), "r", encoding="utf-8") as handle:
        found = re.search(r'__version__ = "([^"]*)"', handle.read())
    return found.group(1) if found else "0.0.0.0"


def sha256_file(path):
    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def mb(size):
    return "%.1f MB" % (size / 1048576.0)


# ---------------------------------------------------------------- GitHub API
class GitHubError(RuntimeError):
    def __init__(self, status, text):
        super().__init__("HTTP %s：%s" % (status, text[:400]))
        self.status = status
        self.text = text


def api(method, url, token=None, body=None, raw_path=None, timeout=120):
    headers = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = "Bearer %s" % token
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if raw_path is not None:
        size = os.path.getsize(raw_path)
        data = open(raw_path, "rb")
        headers["Content-Type"] = "application/octet-stream"
        headers["Content-Length"] = str(size)
        timeout = max(timeout, 600)
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            text = response.read().decode("utf-8", "replace")
            return json.loads(text) if text.strip() else {}
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            pass
        raise GitHubError(exc.code, detail or str(exc)) from None
    finally:
        if raw_path is not None and data is not None:
            data.close()


def github_token():
    for key in ("GH_TOKEN", "GITHUB_TOKEN"):
        value = os.environ.get(key)
        if value:
            return value.strip()
    try:
        out = subprocess.run(
            ["git", "credential", "fill"],
            input=b"protocol=https\nhost=github.com\n\n",
            capture_output=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("拿不到 GitHub 凭据：%s（可设环境变量 GH_TOKEN）" % exc) from None
    text = out.stdout.decode("utf-8", "replace")
    password = ""
    username = ""
    for line in text.splitlines():
        if line.startswith("password="):
            password = line.split("=", 1)[1].strip()
        elif line.startswith("username="):
            username = line.split("=", 1)[1].strip()
    if not password:
        raise RuntimeError("git 凭据里没有 github.com 的 token；先登录 git 或设 GH_TOKEN 环境变量")
    print("[凭据] 使用本机 git 凭据（账号 %s）" % (username or "?"))
    return password


def get_repo(repo, token=None):
    try:
        return api("GET", "https://api.github.com/repos/%s" % repo, token=token, timeout=20)
    except GitHubError as exc:
        if exc.status == 404:
            return None
        raise


def ensure_repo(repo, token):
    info = get_repo(repo, token=token)
    if info is not None:
        print("[仓库] 已存在：%s（默认分支 %s）" % (info.get("full_name"), info.get("default_branch")))
        if (info.get("description") or "") != REPO_DESCRIPTION:
            try:
                api("PATCH", "https://api.github.com/repos/%s" % repo, token=token, timeout=20,
                    body={"description": REPO_DESCRIPTION, "homepage": "https://github.com/%s" % repo})
                print("[仓库] 已更新简介")
            except GitHubError as exc:
                print("[仓库] 简介更新失败（不影响发布）：%s" % exc)
        return info
    owner, name = repo.split("/", 1)
    me = api("GET", "https://api.github.com/user", token=token, timeout=20)
    login = str(me.get("login") or "")
    if login.lower() != owner.lower():
        raise RuntimeError("仓库 %s 不存在，且当前 token 账号是 %s，无法在 %s 名下创建" % (repo, login, owner))
    created = api("POST", "https://api.github.com/user/repos", token=token, body={
        "name": name,
        "description": REPO_DESCRIPTION,
        "homepage": "https://github.com/%s" % repo,
        "private": False,
        "has_issues": False,
        "has_wiki": False,
        "auto_init": False,
    })
    print("[仓库] 已创建：%s" % created.get("html_url"))
    return created


def release_by_tag(repo, tag, token):
    try:
        return api("GET", "https://api.github.com/repos/%s/releases/tags/%s" % (repo, urllib.parse.quote(tag)),
                   token=token, timeout=20)
    except GitHubError as exc:
        if exc.status == 404:
            return None
        raise


# ---------------------------------------------------------------- git
def git(*args, check=True):
    proc = subprocess.run(["git", "-C", ROOT] + list(args), capture_output=True)
    out = proc.stdout.decode("utf-8", "replace").strip()
    err = proc.stderr.decode("utf-8", "replace").strip()
    if check and proc.returncode != 0:
        raise RuntimeError("git %s 失败：%s %s" % (" ".join(args), err or out, ""))
    return out, err, proc.returncode


def ensure_git(repo, token=None):
    fresh = not os.path.isdir(os.path.join(ROOT, ".git"))
    if fresh:
        git("init", "-b", "main")
        print("[git] 初始化仓库 main 分支")
    name, _err, code = git("config", "user.name", check=False)
    if code != 0 or not name:
        git("config", "user.name", repo.split("/", 1)[0])
    _mail, _err, mail_code = git("config", "user.email", check=False)
    if fresh or mail_code != 0 or not _mail:
        # 新仓库用 GitHub noreply 邮箱：账号开了「保持邮箱私密」时用真实邮箱会被 GH007 拒推
        mail = ""
        if token:
            try:
                me = api("GET", "https://api.github.com/user", token=token, timeout=20)
                login = str(me.get("login") or "")
                uid = me.get("id")
                if login and uid:
                    mail = "%s+%s@users.noreply.github.com" % (uid, login)
            except GitHubError:
                mail = ""
        if not mail:
            mail = "%s@users.noreply.github.com" % repo.split("/", 1)[0]
        git("config", "user.email", mail)
        print("[git] 本仓库提交邮箱设为 %s" % mail)
    url = "https://github.com/%s.git" % repo
    remote, _err, code = git("remote", "get-url", "origin", check=False)
    if code != 0 or not remote:
        git("remote", "add", "origin", url)
        print("[git] 添加远程 origin -> %s" % url)
    elif repo.lower() not in remote.lower():
        raise RuntimeError("现有 origin（%s）不是 %s，先确认要发到哪个仓库或改 origin" % (remote, repo))


def commit_and_tag(version, allow_same_tag=False):
    tag = "v%s" % version
    git("add", "-A")
    _out, _err, code = git("diff", "--cached", "--quiet", check=False)
    if code != 0:
        git("commit", "-m", tag)
        print("[git] 已提交：%s" % tag)
    else:
        print("[git] 工作区没有新改动，不用提交")
    existing, _err, _code = git("tag", "-l", tag, check=False)
    if existing:
        if not allow_same_tag:
            raise RuntimeError("tag %s 已存在：升个版本号；只想补传资产就加 --allow-same-tag" % tag)
        print("[git] tag %s 已存在，--allow-same-tag 沿用" % tag)
        return tag, False
    git("tag", "-a", tag, "-m", tag)
    print("[git] 已打 tag：%s" % tag)
    return tag, True


def push_all(tag):
    git("push", "-u", "origin", "HEAD:refs/heads/main")
    git("push", "origin", "refs/tags/%s" % tag)
    print("[git] 已推送到 origin（main + %s）" % tag)


# ---------------------------------------------------------------- 更新说明 / 产物
def load_notes(version, notes_file=None):
    tag = "v%s" % version
    if notes_file:
        with open(notes_file, "r", encoding="utf-8") as handle:
            return handle.read().strip()
    path = os.path.join(ROOT, "RELEASE_NOTES.md")
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        start = None
        heading = None
        for index, line in enumerate(lines):
            if line.startswith("## "):
                if start is not None:
                    break
                title = line[3:].strip()
                if title == tag or title.startswith(tag + " ") or title.startswith(tag + "：") \
                        or title.startswith(tag + ":") or title.startswith(tag + "（"):
                    start = index + 1
                    heading = line
        if start is not None:
            body = []
            for line in lines[start:]:
                if line.startswith("## "):
                    break
                body.append(line)
            text = "\n".join(body).strip()
            if text:
                return text
    return "WildCode 桌面整理 %s" % tag


def collect_artifacts(version):
    import build_exe
    items = [
        ("安装包（Setup）", build_exe.installer_path(version)),
        ("便携版", build_exe.portable_path(version)),
    ]
    missing = [path for _label, path in items if not os.path.isfile(path)]
    if missing:
        raise RuntimeError("缺少产物：\n  " + "\n  ".join(missing) + "\n先去掉 --skip-build 重新打包")
    return items


def write_checksums(version, items):
    lines = []
    for _label, path in items:
        lines.append("%s  %s" % (sha256_file(path), os.path.basename(path)))
    target = os.path.join(ROOT, "dist", "SHA256SUMS-%s.txt" % version)
    with open(target, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")
    return target


# ---------------------------------------------------------------- 发布
def publish_release(repo, version, items, notes, allow_same_tag=False):
    token = github_token()
    ensure_repo(repo, token)
    tag = "v%s" % version

    latest_before = None
    try:
        latest_before = api("GET", "https://api.github.com/repos/%s/releases/latest" % repo, token=token, timeout=20)
    except GitHubError as exc:
        if exc.status != 404:
            raise
    if latest_before and latest_before.get("tag_name") == tag and not allow_same_tag:
        raise RuntimeError("Release %s 已经是 latest：同版本号重发没用，旧客户端不会更新；升个版本号再发" % tag)

    ensure_git(repo, token=token)
    tag_name, _created = commit_and_tag(version, allow_same_tag=allow_same_tag)
    push_all(tag_name)

    title = "WildCode 桌面整理 %s" % tag
    existing = release_by_tag(repo, tag, token)
    if existing:
        release = api("PATCH", "https://api.github.com/repos/%s/releases/%s" % (repo, existing["id"]),
                      token=token, body={"name": title, "body": notes, "draft": True, "prerelease": False})
        print("[发布] 复用已有 Release #%s（%s）" % (release["id"], release["html_url"]))
    else:
        release = api("POST", "https://api.github.com/repos/%s/releases" % repo, token=token, body={
            "tag_name": tag, "name": title, "body": notes, "draft": True, "prerelease": False,
        })
        print("[发布] 已建草稿 Release #%s" % release["id"])

    release_id = release["id"]
    assets_url = "https://uploads.github.com/repos/%s/releases/%s/assets" % (repo, release_id)
    asset_list = list(items)
    checksums = write_checksums(version, items)
    asset_list.append(("校验和", checksums))
    for label, path in asset_list:
        name = os.path.basename(path)
        # 重发时同名资产先删掉再传
        for old in release.get("assets") or []:
            if old.get("name") == name:
                api("DELETE", "https://api.github.com/repos/%s/releases/assets/%s" % (repo, old["id"]),
                    token=token, timeout=30)
        print("[上传] %s %s %s ..." % (label, name, mb(os.path.getsize(path))))
        upload_url = "%s?name=%s" % (assets_url, urllib.parse.quote(name))
        uploaded = api("POST", upload_url, token=token, raw_path=path)
        if int(uploaded.get("size") or 0) != os.path.getsize(path):
            raise RuntimeError("上传后大小不一致：%s 本地 %d / 远端 %s" % (
                name, os.path.getsize(path), uploaded.get("size")))
        print("        -> state=%s size=%s digest=%s" % (
            uploaded.get("state"), uploaded.get("size"), uploaded.get("digest") or "-"))

    published = api("PATCH", "https://api.github.com/repos/%s/releases/%s" % (repo, release_id),
                    token=token, body={"draft": False})
    print("[发布] 已转为正式版：%s" % published.get("html_url"))

    # 客户端实际读的 releases/latest 必须能看到新 tag 和资产
    expected = {os.path.basename(path): os.path.getsize(path) for _label, path in asset_list}
    for _attempt in range(8):
        try:
            latest = api("GET", "https://api.github.com/repos/%s/releases/latest" % repo, timeout=20)
        except GitHubError as exc:
            latest = None
            if exc.status != 404:
                raise
        if latest and latest.get("tag_name") == tag:
            got = {item.get("name"): int(item.get("size") or 0) for item in latest.get("assets") or []}
            if all(name in got and got[name] == size for name, size in expected.items()):
                print("[验证] releases/latest -> tag %s，资产齐全：" % latest.get("tag_name"))
                for item in latest.get("assets") or []:
                    print("        %s  %s  %s" % (item.get("name"), mb(item.get("size") or 0),
                                                   item.get("digest") or ""))
                print("[完成] %s" % latest.get("html_url"))
                return latest
        time.sleep(2)
    raise RuntimeError("发布后 releases/latest 还没出现新 tag 或资产不齐，稍后手动核对：%s/releases" % ("https://github.com/" + repo))


# ---------------------------------------------------------------- 主流程
def do_build(sign=True, no_sign_flag=False):
    import build_exe
    import build_installer

    sign = sign and not no_sign_flag
    version = read_version()
    # 清掉同版本的旧产物，避免误传上次的包
    for path in (build_exe.installer_path(version), build_exe.portable_path(version)):
        if os.path.isfile(path):
            os.remove(path)
    build_exe.kill_running()
    for mode in ("portable", "onedir"):
        code = build_exe.build(mode, sign=sign)
        if code:
            return code
    code = build_installer.build(sign=sign)
    if code:
        return code
    return 0


def main():
    parser = argparse.ArgumentParser(description="WildCode 桌面整理 一键发版")
    parser.add_argument("version", nargs="?", help="新版本号，例如 1.0.1（自动补成 1.0.1.0）；不填就用当前版本")
    parser.add_argument("--publish", action="store_true", help="提交、打 tag、推送并发布 GitHub Release")
    parser.add_argument("--skip-build", action="store_true", help="跳过打包，用 dist 里已有产物")
    parser.add_argument("--no-sign", action="store_true", help="跳过代码签名")
    parser.add_argument("--allow-same-tag", action="store_true", help="同版本 tag/Release 已存在时沿用并重传资产")
    parser.add_argument("--notes-file", default=None, help="更新说明文件（默认取 RELEASE_NOTES.md 里对应版本的段落）")
    parser.add_argument("--repo", default=None, help="覆盖更新源仓库（默认 appinfo.DEFAULT_UPDATE_REPO）")
    options = parser.parse_args()

    from organizer import appinfo  # 放在 bump 之后导入，保证拿到新版本号

    if options.version:
        import bump_version
        version = bump_version.set_version(options.version)
        print("[版本] 已升到 %s（organizer/appinfo.py + tools/version_info.txt）" % version)
    else:
        version = read_version()
        print("[版本] 使用当前版本 %s" % version)

    repo = (options.repo or appinfo.DEFAULT_UPDATE_REPO or "").strip().strip("/")
    if not repo:
        print("[失败] 没有更新源仓库（appinfo.DEFAULT_UPDATE_REPO 为空）")
        return 2

    if not options.skip_build:
        code = do_build(sign=True, no_sign_flag=options.no_sign)
        if code:
            print("[失败] 打包失败，退出码 %d" % code)
            return code

    try:
        items = collect_artifacts(version)
    except RuntimeError as exc:
        print("[失败] %s" % exc)
        return 1

    print("\n===== 产物（v%s）=====" % version)
    for label, path in items:
        print("  %s：%s  %s  sha256=%s" % (label, path, mb(os.path.getsize(path)), sha256_file(path)))
    checksums = write_checksums(version, items)
    print("  校验和：%s" % checksums)

    if not options.publish:
        print("\n未发布（只本地打包）。要发布就加 --publish：会提交、打 tag v%s、推送并上传 GitHub Release。" % version)
        return 0

    notes = load_notes(version, options.notes_file)
    try:
        publish_release(repo, version, items, notes, allow_same_tag=options.allow_same_tag)
    except (RuntimeError, GitHubError) as exc:
        print("[失败] %s" % exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())