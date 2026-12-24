# -*- coding: utf-8 -*-
"""给 exe 盖 WildCode 代码签名（自签证书 CN=WildCode + DigiCert 时间戳）。

证书在 Cert:\\CurrentUser\\My（代码签名证书，含私钥）；signtool 在 Windows Kits 10 下。
找不到证书或 signtool 时返回 "skipped"，不阻塞打包；签名失败返回 "failed: ..."，由调用方决定是否当错误。

单独签一个文件：
    python tools\\sign.py dist\\xxx.exe
"""

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CERT_SUBJECT = os.environ.get("WC_SIGN_SUBJECT", "WildCode")
TIMESTAMP_URL = os.environ.get("WC_SIGN_TIMESTAMP", "http://timestamp.digicert.com")


def find_signtool():
    env = os.environ.get("WC_SIGNTOOL")
    if env and os.path.isfile(env):
        return env
    kits = r"C:\Program Files (x86)\Windows Kits\10\bin"
    if os.path.isdir(kits):
        versions = sorted(
            (name for name in os.listdir(kits) if os.path.isdir(os.path.join(kits, name))),
            reverse=True,
        )
        for version in versions:
            for arch in ("x64", "x86"):
                path = os.path.join(kits, version, arch, "signtool.exe")
                if os.path.isfile(path):
                    return path
    for root in (os.environ.get("PATH", "") or "").split(";"):
        root = root.strip()
        if root:
            path = os.path.join(root, "signtool.exe")
            if os.path.isfile(path):
                return path
    return ""


def has_cert(subject=CERT_SUBJECT):
    """用 certutil 看当前用户个人证书库里有没有可用的代码签名证书。"""
    try:
        out = subprocess.run(
            ["certutil", "-user", "-store", "My"],
            capture_output=True, timeout=20,
        )
        text = out.stdout.decode("gbk", "ignore")
        return subject.lower() in text.lower()
    except Exception:  # noqa: BLE001
        return False


def sign_file(path, timeout=180):
    """返回 (status, detail)：status 取 signed / skipped / failed。"""
    if not path or not os.path.isfile(path):
        return "failed", "文件不存在：%s" % path
    if os.environ.get("WC_SKIP_SIGN"):
        return "skipped", "WC_SKIP_SIGN 已设置"
    signtool = find_signtool()
    if not signtool:
        return "skipped", "没找到 signtool.exe"
    if not has_cert():
        return "skipped", "证书库没有 CN=%s 的签名证书" % CERT_SUBJECT
    command = [
        signtool, "sign",
        "/n", CERT_SUBJECT,
        "/fd", "SHA256",
        "/tr", TIMESTAMP_URL,
        "/td", "SHA256",
        path,
    ]
    try:
        out = subprocess.run(command, capture_output=True, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return "failed", "调用 signtool 出错：%s" % exc
    if out.returncode != 0:
        detail = (out.stdout + out.stderr).decode("gbk", "ignore").strip()
        return "failed", detail[-600:] or ("signtool 退出码 %d" % out.returncode)
    return "signed", os.path.basename(path)


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    code = 0
    for path in sys.argv[1:]:
        status, detail = sign_file(os.path.abspath(path))
        print("%s -> %s %s" % (path, status, detail))
        if status == "failed":
            code = 1
    return code


if __name__ == "__main__":
    sys.exit(main())