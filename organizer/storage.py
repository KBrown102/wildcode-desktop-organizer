# -*- coding: utf-8 -*-
"""收纳到其他盘：安全搬家、收纳记录、撤销、卸载还原、脚本生成。

原则（写进 README 与官网的那套）：
- 桌面分区永远不动文件；只有「映射分区 / 收纳分区」才会移动真实文件。
- 跨盘移动一律「复制 → 校验（大小 + SHA-256）→ 删源」，中途失败不留半截副本。
- 收纳根目录放两份文件：收纳记录.json（每个文件从哪来到哪去）和 README_这里是什么.txt。
  卸载程序时永远不删收纳目录、日志、备份、配置。
- 卸载时按桌面盘剩余空间决定：够（文件总量 + 64 MB 余量）就搬回；不够就只在桌面放快捷方式。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import os
import shutil
import tempfile
import time
import uuid
from dataclasses import dataclass

from . import appinfo
from . import items as items_mod

KIND_DESKTOP = "desktop"
KIND_MAPPED = "mapped"
KIND_STORAGE = "storage"

JOURNAL_NAME = "收纳记录.json"
README_NAME = "README_这里是什么.txt"
NOTE_FILENAME = "WildCode桌面整理_卸载说明.txt"

# 收纳分类（比 items 的 8 类更贴搬家的语义：program 拆成「安装包」和「不自动搬」）
STORAGE_KINDS = ["doc", "image", "media", "archive", "installer", "other"]
STORAGE_KIND_LABELS = {
    "doc": "文档",
    "image": "图片",
    "media": "影音",
    "archive": "压缩包",
    "installer": "安装包",
    "other": "其他",
}
DEFAULT_KINDS = list(STORAGE_KINDS)
DEFAULT_MIN_SIZE_MB = 10
SPACE_MARGIN = 64 * 1024 * 1024  # 搬运 / 还原时给目标盘留的安全余量
CHUNK = 1024 * 1024

# 自动搬家永远不碰的扩展名：快捷方式、脚本、系统入口
_NEVER_AUTO_EXT = {
    "lnk", "url", "bat", "cmd", "ps1", "vbs", "vbe", "js", "jse", "wsf", "wsh",
    "com", "scr", "cpl", "reg", "inf", "ini", "sys", "dll",
}

_SYNC_MARKERS = (
    "onedrive", "dropbox", "google drive", "googledrive", "icloud drive", "iclouddrive",
    "nutstore", "坚果云", "百度网盘", "baidunetdisk", "微云", "weiyun", "阿里云盘", "aliyundrive",
)


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------

def conf(store):
    """读取并补全 storage 配置（不自动 save，由调用方决定）。"""
    data = store.data.setdefault("storage", {})
    if not isinstance(data, dict):
        data = {}
        store.data["storage"] = data
    data.setdefault("root", "")
    data.setdefault("enabled", False)
    data.setdefault("auto", False)
    data.setdefault("min_size_mb", DEFAULT_MIN_SIZE_MB)
    kinds = data.get("kinds")
    if not isinstance(kinds, list):
        kinds = list(DEFAULT_KINDS)
    data["kinds"] = [k for k in kinds if k in STORAGE_KIND_LABELS]
    return data


def is_folder_zone(zone):
    return bool(zone) and zone.get("kind") in (KIND_MAPPED, KIND_STORAGE)


def is_storage_zone(zone):
    return bool(zone) and zone.get("kind") == KIND_STORAGE


def is_mapped_zone(zone):
    return bool(zone) and zone.get("kind") == KIND_MAPPED


def zone_path(zone):
    return (zone or {}).get("path") or ""


def default_storage_folder_name():
    return "WildCode 桌面收纳"


# ---------------------------------------------------------------------------
# 盘符与同步盘判断
# ---------------------------------------------------------------------------

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.GetLogicalDrives.restype = wt.DWORD
_kernel32.GetDriveTypeW.argtypes = [wt.LPCWSTR]
_kernel32.GetDriveTypeW.restype = wt.UINT
_kernel32.GetVolumeInformationW.argtypes = [
    wt.LPCWSTR, wt.LPWSTR, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD),
    ctypes.POINTER(wt.DWORD), wt.LPWSTR, wt.DWORD,
]
_kernel32.GetVolumeInformationW.restype = wt.BOOL

DRIVE_FIXED = 3


def system_drive():
    return (os.environ.get("SystemDrive") or "C:").rstrip("\\/").upper()


def fixed_drives():
    """本机固定硬盘列表（不含 U 盘 / 网络盘 / 光驱），按盘符排序。"""
    result = []
    try:
        mask = int(_kernel32.GetLogicalDrives())
    except Exception:  # noqa: BLE001
        mask = 0
    for idx in range(26):
        if not (mask & (1 << idx)):
            continue
        letter = "%s:" % chr(ord("A") + idx)
        root = letter + "\\"
        try:
            if int(_kernel32.GetDriveTypeW(root)) != DRIVE_FIXED:
                continue
        except Exception:  # noqa: BLE001
            continue
        try:
            usage = shutil.disk_usage(root)
        except OSError:
            continue
        label_buf = ctypes.create_unicode_buffer(261)
        try:
            _kernel32.GetVolumeInformationW(
                root, label_buf, 261, None, None, None, None, 0,
            )
        except Exception:  # noqa: BLE001
            pass
        result.append({
            "letter": letter,
            "root": root,
            "label": label_buf.value or "",
            "free": int(usage.free),
            "total": int(usage.total),
            "is_system": letter.upper() == system_drive(),
        })
    return result


def is_sync_desktop(folder):
    """桌面是否落在 OneDrive / 坚果云等同步盘里（同步盘里乱搬会触发冲突文件）。"""
    try:
        low = os.path.abspath(folder).casefold()
    except (OSError, ValueError):
        return False
    for env_name in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        val = os.environ.get(env_name)
        if val:
            try:
                if low.startswith(os.path.abspath(val).casefold()):
                    return True
            except (OSError, ValueError):
                pass
    for marker in _SYNC_MARKERS:
        if marker in low:
            return True
    return False


def fmt_size(num):
    try:
        n = float(num or 0)
    except (TypeError, ValueError):
        return "0 B"
    if n < 1024:
        return "%d B" % int(n)
    if n < 1024 * 1024:
        return "%.1f KB" % (n / 1024.0)
    if n < 1024 * 1024 * 1024:
        return "%.1f MB" % (n / 1048576.0)
    return "%.2f GB" % (n / 1073741824.0)


# ---------------------------------------------------------------------------
# 哪些桌面文件可以自动 / 手动收纳
# ---------------------------------------------------------------------------

def auto_kind_for(item):
    """桌面项对应的收纳分类；不该自动搬的返回 None。"""
    if getattr(item, "virtual", False) or getattr(item, "is_dir", False):
        return None
    if getattr(item, "source", "desktop") != "desktop":
        return None
    ext = (getattr(item, "ext", "") or "").lower()
    if ext in _NEVER_AUTO_EXT:
        return None
    kind = getattr(item, "kind", "")
    if kind in ("doc", "image", "media", "archive", "other"):
        return kind
    if kind == "program" and ext in ("exe", "msi"):
        return "installer"
    return None


def is_auto_eligible(item, cfg):
    kind = auto_kind_for(item)
    if kind is None:
        return False
    if kind not in (cfg.get("kinds") or []):
        return False
    min_bytes = max(0, int(cfg.get("min_size_mb", DEFAULT_MIN_SIZE_MB) or 0)) * 1024 * 1024
    if int(getattr(item, "size", 0) or 0) < min_bytes:
        return False
    return True


def auto_candidates(items, cfg):
    return [it for it in items if is_auto_eligible(it, cfg)]


# ---------------------------------------------------------------------------
# 收纳分区管理
# ---------------------------------------------------------------------------

def storage_zone_for_category(store, category):
    for zone in store.zones:
        if zone.get("kind") == KIND_STORAGE and zone.get("cat") == category:
            return zone
    return None


def drive_tag(root):
    drive = os.path.splitdrive(os.path.abspath(root))[0]
    return drive or root


def ensure_storage_zone(store, category):
    """给某个分类建收纳分区（没有就建，返回 zone）。文件夹路径 = 根目录 / 分类名。"""
    zone = storage_zone_for_category(store, category)
    root = conf(store).get("root") or ""
    if not root:
        return None
    folder = os.path.join(root, STORAGE_KIND_LABELS.get(category, category))
    if zone is not None:
        # 根目录换了就把分区路径跟着对到新根目录
        if os.path.normcase(os.path.abspath(zone.get("path", ""))) != os.path.normcase(os.path.abspath(folder)):
            zone["path"] = folder
        return zone
    name = "%s · %s" % (STORAGE_KIND_LABELS.get(category, category), drive_tag(root))
    zone = store.new_zone(name, h=230, kind=KIND_STORAGE, path=folder, cat=category)
    return zone


def ensure_zones_for_filled_categories(store):
    """迁移完成后：只给真正有文件的分类建分区，避免桌面一下多出一堆空面板。"""
    root = conf(store).get("root") or ""
    created = []
    if not root:
        return created
    for cat in STORAGE_KINDS:
        zone = storage_zone_for_category(store, cat)
        folder = os.path.join(root, STORAGE_KIND_LABELS[cat])
        if zone is None and os.path.isdir(folder):
            try:
                has_any = any(os.scandir(folder))
            except OSError:
                has_any = False
            if has_any:
                created.append(ensure_storage_zone(store, cat))
    return created


def add_mapped_zone(store, folder):
    """把任意已有文件夹映射成一个桌面分区。"""
    folder = os.path.abspath(folder)
    name = os.path.basename(folder.rstrip("\\/")) or folder
    drive = drive_tag(folder)
    if drive and drive.lower() not in name.lower():
        name = "%s · %s" % (name, drive)
    zone = store.new_zone(name, h=230, kind=KIND_MAPPED, path=folder)
    return zone


# ---------------------------------------------------------------------------
# 根目录文件：收纳记录.json + README
# ---------------------------------------------------------------------------

def journal_path(root):
    return os.path.join(root, JOURNAL_NAME)


def readme_path(root):
    return os.path.join(root, README_NAME)


def load_journal(root):
    path = journal_path(root)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict) and isinstance(data.get("entries"), list):
            data.setdefault("version", 1)
            return data
    except (OSError, ValueError):
        pass
    return {"version": 1, "updated_at": 0, "entries": []}


def save_journal(root, journal):
    os.makedirs(root, exist_ok=True)
    journal["version"] = 1
    journal["updated_at"] = int(time.time())
    path = journal_path(root)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(journal, handle, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def readme_text(root):
    return (
        "这里是 WildCode 桌面整理 的「桌面收纳」目录。\n"
        "\n"
        "放在这里的文件，是你在桌面上收拾时决定挪到其他盘存放的东西，\n"
        "它们只换了位置，没有改名、没有删除，双击能正常打开。\n"
        "\n"
        "· 每个文件原来在桌面上的路径、什么时候搬进来的、多大：看同目录的「%s」。\n"
        "· 想搬回桌面：直接把文件复制回桌面即可；在 WildCode 桌面整理 里也能撤销。\n"
        "· 卸载 WildCode 桌面整理 时，程序会自动处理这些文件（搬回桌面或给你留快捷方式），\n"
        "  并且永远不会删除这个目录。\n"
        "\n"
        "桌面属于 C 盘。大文件尽量放 D 盘、E 盘、F 盘这类空间大的盘；\n"
        "想随手打开，可以给这个目录发一个快捷方式到桌面，右键目录 → 发送到 → 桌面快捷方式。\n"
        "\n"
        "官网：%s\n"
        "反馈邮箱：%s\n"
        % (JOURNAL_NAME, appinfo.WEBSITE_URL, appinfo.FEEDBACK_EMAIL)
    )


def prepare_root(root):
    """建好收纳根目录、说明文件和收纳记录（已存在的不覆盖）。返回错误文本或空串。"""
    if not root:
        return "没有填写收纳目录"
    try:
        os.makedirs(root, exist_ok=True)
        if not os.path.isfile(readme_path(root)):
            with open(readme_path(root), "w", encoding="utf-8") as handle:
                handle.write(readme_text(root))
        if not os.path.isfile(journal_path(root)):
            save_journal(root, {"version": 1, "entries": []})
    except OSError as exc:
        return str(exc)
    return ""


def write_readme(root, overwrite=False):
    path = readme_path(root)
    if overwrite or not os.path.isfile(path):
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(readme_text(root))


# ---------------------------------------------------------------------------
# 收纳记录增删查
# ---------------------------------------------------------------------------

def _entry_id():
    return uuid.uuid4().hex[:12]


def record_move(root, src, dst, kind="", zone_id="", zone_name="", size=0, mtime=0, source="manual"):
    """往收纳记录里追加一条「从 src 搬到 dst」。返回 entry 或 None（root 为空时）。"""
    if not root:
        return None
    journal = load_journal(root)
    entry = {
        "id": _entry_id(),
        "src": os.path.abspath(src),
        "dst": os.path.abspath(dst),
        "size": int(size or 0),
        "mtime": int(mtime or 0),
        "kind": kind or "",
        "zone_id": zone_id or "",
        "zone_name": zone_name or "",
        "source": source,  # manual 手动拖 / auto 自动收纳
        "moved_at": int(time.time()),
        "state": "moved",  # moved | restored | shortcut | kept_conflict | missing | moved_out
        "restored_at": 0,
    }
    journal["entries"].append(entry)
    save_journal(root, journal)
    return entry


def update_entry(root, entry_id, **fields):
    journal = load_journal(root)
    for entry in journal["entries"]:
        if entry.get("id") == entry_id:
            entry.update(fields)
            save_journal(root, journal)
            return entry
    return None


def find_entry_by_dst(root, dst, state="moved"):
    if not root:
        return None
    target = os.path.normcase(os.path.abspath(dst))
    for entry in load_journal(root).get("entries", []):
        if state and entry.get("state", "moved") != state:
            continue
        try:
            if os.path.normcase(os.path.abspath(entry.get("dst", ""))) == target:
                return entry
        except (OSError, ValueError):
            continue
    return None


def pending_entries_from_journal(journal):
    return [e for e in journal.get("entries", []) if e.get("state", "moved") == "moved"]


def recent_moved_entries(root, limit=10):
    """最近搬进来的、还能撤销的条目（新 → 旧）。"""
    if not root:
        return []
    entries = pending_entries_from_journal(load_journal(root))
    return sorted(entries, key=lambda e: e.get("moved_at", 0), reverse=True)[:max(1, int(limit))]


# ---------------------------------------------------------------------------
# 安全移动：复制 → 校验 → 删源
# ---------------------------------------------------------------------------

@dataclass
class MoveResult:
    ok: bool
    dst: str = ""
    error: str = ""


def _same_volume(a, b):
    try:
        return os.path.splitdrive(os.path.abspath(a))[0].casefold() == os.path.splitdrive(os.path.abspath(b))[0].casefold()
    except (OSError, ValueError):
        return False


def path_size(path):
    """文件大小；目录递归求总大小。"""
    if os.path.isfile(path):
        try:
            return os.path.getsize(path)
        except OSError:
            return 0
    total = 0
    for base, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(base, name))
            except OSError:
                pass
    return total


def unique_dest(folder, name, is_dir=False):
    """目标文件夹里不重名的新路径：a.txt → a (2).txt；文件夹不拆扩展名。"""
    candidate = os.path.join(folder, name)
    if not os.path.exists(candidate):
        return candidate
    if is_dir:
        base, ext = name, ""
    else:
        base, ext = os.path.splitext(name)
    index = 2
    while True:
        candidate = os.path.join(folder, "%s (%d)%s" % (base, index, ext))
        if not os.path.exists(candidate):
            return candidate
        index += 1


def _sha256_file(path, progress=None):
    digest = hashlib.sha256()
    total = os.path.getsize(path)
    done = 0
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(CHUNK)
            if not chunk:
                break
            digest.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    return digest.hexdigest()


def _copy_file_verified(src, dst, progress=None):
    """流式复制到同目录临时文件，再回读两份 SHA-256 比对，最后原子改名为 dst。"""
    total = os.path.getsize(src)
    src_hash = hashlib.sha256()
    done = 0
    fd, tmp = tempfile.mkstemp(prefix=".wc_part_", suffix=".tmp", dir=os.path.dirname(dst) or ".")
    try:
        with open(src, "rb") as fin, os.fdopen(fd, "wb") as fout:
            while True:
                chunk = fin.read(CHUNK)
                if not chunk:
                    break
                src_hash.update(chunk)
                fout.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
            fout.flush()
            os.fsync(fout.fileno())
        try:
            shutil.copystat(src, tmp, follow_symlinks=False)
        except OSError:
            pass
        dst_hash = _sha256_file(tmp)
        if dst_hash != src_hash.hexdigest():
            raise OSError("复制校验和不一致")
        os.replace(tmp, dst)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _dir_manifest(folder):
    files = []
    total = 0
    for base, _dirs, names in os.walk(folder):
        for name in names:
            full = os.path.join(base, name)
            rel = os.path.relpath(full, folder)
            try:
                size = os.path.getsize(full)
            except OSError:
                size = -1
            files.append((rel, size))
            total += max(0, size)
    files.sort()
    return files, total


def _copy_dir_verified(src, dst):
    shutil.copytree(src, dst, copy_function=shutil.copy2)
    src_files, src_total = _dir_manifest(src)
    dst_files, dst_total = _dir_manifest(dst)
    if src_files != dst_files or src_total != dst_total:
        raise OSError("文件夹复制校验不一致")


def _disk_free(path):
    probe = path
    while probe and not os.path.isdir(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    try:
        return int(shutil.disk_usage(probe or ".").free)
    except OSError:
        return 0


def safe_move(src, dst_dir, exact_name=None, progress=None, margin=SPACE_MARGIN, free_override=None):
    """把 src（文件或整个文件夹）安全移动到 dst_dir 下。

    exact_name 不为空时要求最终文件名严格等于它（撤销 / 还原回原桌面路径用），
    且目标已存在时直接失败，绝不覆盖。否则重名自动加 " (2)"。
    """
    try:
        src = os.path.abspath(src)
    except (OSError, ValueError) as exc:
        return MoveResult(False, "", "路径无效：%s" % exc)
    if not os.path.exists(src):
        return MoveResult(False, "", "源文件不存在（可能已经移动或删除）")
    try:
        dst_dir = os.path.abspath(dst_dir)
        os.makedirs(dst_dir, exist_ok=True)
    except OSError as exc:
        return MoveResult(False, "", "建不了目标文件夹：%s" % exc)

    is_dir = os.path.isdir(src)
    if exact_name:
        dst = os.path.join(dst_dir, exact_name)
        if os.path.exists(dst):
            return MoveResult(False, dst, "目标位置已有同名项目，没有覆盖")
    else:
        dst = unique_dest(dst_dir, os.path.basename(src), is_dir=is_dir)

    if is_dir:
        try:
            if os.path.commonpath([src, dst]) == src:
                return MoveResult(False, "", "不能把文件夹搬到它自己里面")
        except ValueError:
            pass

    size = path_size(src)
    free = int(free_override) if free_override is not None else _disk_free(dst_dir)
    if free < size + int(margin):
        return MoveResult(False, dst, "目标盘（%s）剩余空间不足：需要 %s，可用 %s" % (
            drive_tag(dst_dir) or dst_dir, fmt_size(size + margin), fmt_size(free)))

    # 同盘：改名原子完成，最快也最安全
    if _same_volume(src, dst):
        try:
            os.rename(src, dst)
            if progress:
                progress(size, size)
            return MoveResult(True, dst, "")
        except OSError:
            pass  # 同盘改名失败（ACL/占用等）就走复制校验路线

    if is_dir:
        try:
            _copy_dir_verified(src, dst)
        except BaseException as exc:  # noqa: BLE001
            shutil.rmtree(dst, ignore_errors=True)
            return MoveResult(False, "", "文件夹复制失败：%s" % exc)
        try:
            shutil.rmtree(src)
        except OSError as exc:
            return MoveResult(False, dst, "已复制到目标，但删不掉源文件夹（可能被占用）：%s" % exc)
        return MoveResult(True, dst, "")

    try:
        _copy_file_verified(src, dst, progress=progress)
    except BaseException as exc:  # noqa: BLE001
        return MoveResult(False, "", "复制失败：%s" % exc)
    try:
        os.remove(src)
    except OSError:
        try:
            time.sleep(0.3)
            os.remove(src)
        except OSError as exc:
            # 源删不掉：把目标删掉，保持「要么两边都在、要么只在一处」的干净状态
            try:
                os.remove(dst)
            except OSError:
                pass
            return MoveResult(False, "", "源文件被占用，没搬成：%s" % exc)
    return MoveResult(True, dst, "")


def undo_move(root, entry_id):
    """把某条收纳记录搬回桌面原位。返回 (ok, message)。"""
    if not root:
        return False, "还没有配置收纳目录"
    journal = load_journal(root)
    entry = None
    for item in journal["entries"]:
        if item.get("id") == entry_id:
            entry = item
            break
    if entry is None:
        return False, "找不到这条收纳记录"
    if entry.get("state", "moved") != "moved":
        return False, "这个文件已经处理过了"
    src = entry.get("src") or ""
    dst = entry.get("dst") or ""
    if not os.path.exists(dst):
        entry["state"] = "missing"
        entry["restored_at"] = int(time.time())
        save_journal(root, journal)
        return False, "文件已经不在收纳目录里了，可能你手动移动或删除了它"
    desktop = os.path.dirname(src)
    if not os.path.isdir(desktop):
        return False, "原来的桌面目录不存在：%s" % desktop
    result = safe_move(dst, desktop, exact_name=os.path.basename(src))
    if not result.ok:
        return False, result.error or "搬回失败"
    entry["state"] = "restored"
    entry["restored_at"] = int(time.time())
    entry["restored_to"] = result.dst
    save_journal(root, journal)
    return True, result.dst


def mark_moved_out(root, old_dst, new_dst=None, new_zone="", state="moved_out"):
    """用户把收纳分区里的文件手动挪去了别处（映射分区 / 桌面 / 资源管理器）时更新记录。"""
    if not root:
        return None
    journal = load_journal(root)
    target = os.path.normcase(os.path.abspath(old_dst))
    for entry in journal["entries"]:
        if entry.get("state", "moved") != "moved":
            continue
        try:
            if os.path.normcase(os.path.abspath(entry.get("dst", ""))) == target:
                entry["state"] = state
                entry["moved_out_at"] = int(time.time())
                if new_dst:
                    entry["dst"] = os.path.abspath(new_dst)
                if new_zone:
                    entry["zone_name"] = new_zone
                save_journal(root, journal)
                return entry
        except (OSError, ValueError):
            continue
    return None


# ---------------------------------------------------------------------------
# Windows 快捷方式（IShellLinkW + IPersistFile，纯 ctypes）
# ---------------------------------------------------------------------------

class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid_from_str(text):
    u = uuid.UUID(text)
    g = _GUID()
    g.Data1 = u.time_low
    g.Data2 = u.time_mid
    g.Data3 = u.time_hi_version
    for i in range(8):
        g.Data4[i] = u.bytes[8 + i]
    return g


_CLSID_SHELL_LINK = _guid_from_str("{00021401-0000-0000-C000-000000000046}")
_IID_ISHELL_LINK_W = _guid_from_str("{000214F9-0000-0000-C000-000000000046}")
_IID_IPERSIST_FILE = _guid_from_str("{0000010B-0000-0000-C000-000000000046}")
_CLSCTX_INPROC_SERVER = 1

_ole32 = ctypes.WinDLL("ole32")
_ole32.CoInitialize.argtypes = [ctypes.c_void_p]
_ole32.CoInitialize.restype = ctypes.c_long
_ole32.CoUninitialize.argtypes = []
_ole32.CoCreateInstance.argtypes = [
    ctypes.POINTER(_GUID), ctypes.c_void_p, wt.DWORD, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p),
]
_ole32.CoCreateInstance.restype = ctypes.c_long


def _com_vtable(ptr):
    table = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0]
    return ctypes.cast(table, ctypes.POINTER(ctypes.c_void_p))


def _com_call(ptr, index, restype, *argtypes_and_args):
    """调用 COM 虚表第 index 格。argtypes_and_args 是 (type, value) 交错序列。"""
    argtypes = [t for t, _v in argtypes_and_args]
    values = [v for _t, v in argtypes_and_args]
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    fn = proto(_com_vtable(ptr)[index])
    return fn(ptr, *values)


def _com_release(ptr):
    if not ptr:
        return
    try:
        _com_call(ptr, 2, ctypes.c_ulong)
    except Exception:  # noqa: BLE001
        pass


def create_shortcut(lnk_path, target_path, description="", working_dir="", icon_path=""):
    """在 lnk_path 生成指向 target_path 的标准 Windows 快捷方式。成功返回 True。"""
    try:
        os.makedirs(os.path.dirname(os.path.abspath(lnk_path)), exist_ok=True)
        if os.path.exists(lnk_path):
            os.remove(lnk_path)
    except OSError:
        return False
    try:
        _ole32.CoInitialize(None)
    except Exception:  # noqa: BLE001
        pass
    link = ctypes.c_void_p()
    hr = _ole32.CoCreateInstance(
        ctypes.byref(_CLSID_SHELL_LINK), None, _CLSCTX_INPROC_SERVER,
        ctypes.byref(_IID_ISHELL_LINK_W), ctypes.byref(link),
    )
    if hr != 0 or not link.value:
        return False
    try:
        LPW = wt.LPCWSTR
        target = os.path.abspath(target_path)
        hr = _com_call(link.value, 20, ctypes.c_long, (LPW, target), (ctypes.c_int, 0))  # SetPath
        if hr != 0:
            return False
        if description:
            _com_call(link.value, 7, ctypes.c_long, (LPW, description))  # SetDescription
        wd = working_dir or (target if os.path.isdir(target) else os.path.dirname(target))
        if wd:
            _com_call(link.value, 9, ctypes.c_long, (LPW, wd))  # SetWorkingDirectory
        icon = icon_path or target
        if icon:
            _com_call(link.value, 17, ctypes.c_long, (LPW, icon), (ctypes.c_int, 0))  # SetIconLocation
        persist = ctypes.c_void_p()
        hr = _com_call(
            link.value, 0, ctypes.c_long,
            (ctypes.POINTER(_GUID), ctypes.byref(_IID_IPERSIST_FILE)),
            (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(persist)),
        )
        if hr != 0 or not persist.value:
            return False
        try:
            hr = _com_call(persist.value, 6, ctypes.c_long, (LPW, os.path.abspath(lnk_path)), (wt.BOOL, 1))  # Save
            return hr == 0 and os.path.isfile(lnk_path)
        finally:
            _com_release(persist.value)
    finally:
        _com_release(link.value)


def shortcut_name_for(desktop_dir, target_path):
    """给桌面上的快捷方式起一个不重名的名字（不影响原文件名）。"""
    name = os.path.basename(target_path.rstrip("\\/"))
    stem, ext = os.path.splitext(name)
    candidate = os.path.join(desktop_dir, name + ".lnk")
    if not os.path.exists(candidate):
        return candidate
    index = 2
    while True:
        candidate = os.path.join(desktop_dir, "%s (%d).lnk" % (stem, index))
        if not os.path.exists(candidate):
            return candidate
        index += 1


# ---------------------------------------------------------------------------
# 卸载还原
# ---------------------------------------------------------------------------

def plan_restore(root):
    """列出还躺在收纳目录里、等待卸载处理的文件。"""
    if not root:
        return [], [], 0
    journal = load_journal(root)
    pending, missing = [], []
    for entry in pending_entries_from_journal(journal):
        dst = entry.get("dst") or ""
        if dst and os.path.exists(dst):
            pending.append(entry)
        else:
            missing.append(entry)
    total = sum(path_size(e.get("dst") or "") for e in pending)
    return pending, missing, total


def choose_silent_mode(total_bytes, desktop_dir, free_override=None, margin=SPACE_MARGIN):
    """静默卸载（或在脚本 / 自检里）自动选策略：C 盘够就搬回，不够就放快捷方式。"""
    free = int(free_override) if free_override is not None else _disk_free(desktop_dir or ".")
    return "move" if free >= int(total_bytes) + int(margin) else "shortcut"


def _shortcut_for(desktop_dir, dst, used_names):
    lnk = shortcut_name_for(desktop_dir, dst)
    base = os.path.splitext(os.path.basename(lnk))[0]
    if base in used_names:
        index = 2
        while "%s (%d)" % (base, index) in used_names:
            index += 1
        lnk = os.path.join(desktop_dir, "%s (%d).lnk" % (base, index))
    used_names.add(os.path.splitext(os.path.basename(lnk))[0])
    ok = create_shortcut(
        lnk, dst,
        description="WildCode 桌面整理：这个文件留在收纳目录，双击打开",
        working_dir=dst if os.path.isdir(dst) else os.path.dirname(dst),
    )
    return lnk if ok else ""


def execute_restore(root, desktop_dir, mode, entries, progress=None, free_override=None):
    """按 mode 处理 entries：move 搬回原位 / shortcut 只在桌面放快捷方式 / none 不动。

    返回 summary dict：restored / shortcut / kept / failed / missing 计数 + errors / lnks。
    逐条容错：搬回中途空间不足或冲突的条目自动降级成快捷方式，不让整批失败。
    """
    summary = {
        "mode": mode, "total": len(entries),
        "restored": 0, "shortcut": 0, "kept": 0, "failed": 0, "missing": 0,
        "restored_items": [], "shortcut_items": [], "kept_items": [], "failed_items": [],
        "lnks": [], "errors": [],
    }
    if not root or mode == "none":
        summary["kept"] = len(entries) if mode == "none" else 0
        summary["kept_items"] = [e.get("src", "") for e in (entries if mode == "none" else [])]
        return summary
    try:
        os.makedirs(desktop_dir, exist_ok=True)
    except OSError as exc:
        summary["failed"] = len(entries)
        summary["errors"].append("桌面目录不可用：%s" % exc)
        return summary

    journal = load_journal(root)
    by_id = {e.get("id"): e for e in journal.get("entries", [])}

    # 先算整批是否搬得回（free_override 给测试 / 预演用）
    free = int(free_override) if free_override is not None else _disk_free(desktop_dir)
    remaining_free = free
    can_move_all = free >= sum(path_size(e.get("dst") or "") for e in entries) + SPACE_MARGIN
    used_names = set()
    force_shortcut = (mode == "shortcut")
    index = 0

    for entry in entries:
        index += 1
        src = entry.get("src") or ""
        dst = entry.get("dst") or ""
        j_entry = by_id.get(entry.get("id"))
        name = os.path.basename(dst)
        if progress:
            try:
                progress(index, len(entries), name)
            except Exception:  # noqa: BLE001
                pass
        if not dst or not os.path.exists(dst):
            summary["missing"] += 1
            if j_entry is not None:
                j_entry["state"] = "missing"
            continue

        if not force_shortcut and can_move_all and src and remaining_free >= path_size(dst) + SPACE_MARGIN:
            # 目标是桌面原位；同名时不能覆盖，改为留在收纳目录 + 快捷方式
            if os.path.exists(src):
                lnk = _shortcut_for(desktop_dir, dst, used_names)
                summary["kept"] += 1
                summary["kept_items"].append(src)
                if j_entry is not None:
                    j_entry["state"] = "kept_conflict"
                    j_entry["restored_at"] = int(time.time())
                    if lnk:
                        j_entry["shortcut"] = lnk
                if lnk:
                    summary["shortcut"] += 1
                    summary["shortcut_items"].append(dst)
                    summary["lnks"].append(lnk)
                continue
            result = safe_move(dst, os.path.dirname(src), exact_name=os.path.basename(src))
            if result.ok:
                remaining_free -= path_size(result.dst)
                summary["restored"] += 1
                summary["restored_items"].append(result.dst)
                if j_entry is not None:
                    j_entry["state"] = "restored"
                    j_entry["restored_at"] = int(time.time())
                    j_entry["restored_to"] = result.dst
                continue
            summary["errors"].append("%s：%s" % (name, result.error or "搬回失败"))
            # 搬回失败（空间 / 权限 / 占用）→ 降级成快捷方式
            force_shortcut = True

        lnk = _shortcut_for(desktop_dir, dst, used_names)
        if lnk:
            summary["shortcut"] += 1
            summary["shortcut_items"].append(dst)
            summary["lnks"].append(lnk)
            if j_entry is not None:
                j_entry["state"] = "shortcut"
                j_entry["restored_at"] = int(time.time())
                j_entry["shortcut"] = lnk
        else:
            summary["failed"] += 1
            summary["failed_items"].append(dst)
            summary["errors"].append("%s：快捷方式没创建成功" % name)

    try:
        save_journal(root, journal)
    except OSError as exc:
        summary["errors"].append("收纳记录写不进去：%s" % exc)
    return summary


# ---------------------------------------------------------------------------
# 卸载后留给桌面的说明 txt
# ---------------------------------------------------------------------------

def note_filename():
    return NOTE_FILENAME


def build_uninstall_note(root="", mode="none", summary=None, pending_count=0, pending_total=0,
                         missing_count=0, drive_free=None):
    """生成卸载说明 txt 正文（文案随实际还原结果变化）。"""
    summary = summary or {}
    restored = int(summary.get("restored", 0))
    shortcut = int(summary.get("shortcut", 0))
    kept = int(summary.get("kept", 0))
    failed = int(summary.get("failed", 0))
    lnks = summary.get("lnks") or []
    lines = []
    lines.append("========================================")
    lines.append("  WildCode 桌面整理 · 卸载说明")
    lines.append("========================================")
    lines.append("")
    lines.append("谢谢你用过 WildCode 桌面整理，软件已经卸载干净。")
    lines.append("程序文件、托盘图标和开机自启都已移除；你的桌面文件没有丢，也不会被删。")
    lines.append("")
    lines.append("官网：%s" % appinfo.WEBSITE_URL)
    lines.append("反馈邮箱：%s" % appinfo.FEEDBACK_EMAIL)
    lines.append("GitHub：%s" % appinfo.APP_URL)
    lines.append("有想法、遇到问题，或者只是想说句好不好用，都欢迎来邮或到 GitHub 提 Issue。")
    lines.append("")
    lines.append("----------------------------------------")
    lines.append("下面这些话，是卸载后想留给你的提醒")
    lines.append("----------------------------------------")
    lines.append("")

    total_pending = max(int(pending_count), restored + shortcut + kept + failed)
    if root and total_pending > 0:
        lines.append("【之前收纳到其他盘的文件，现在在这里】")
        lines.append("  收纳目录：%s" % root)
        lines.append("  待处理的文件共 %d 个，约 %s。" % (total_pending, fmt_size(pending_total)))
        lines.append("  这些文件只是从桌面挪到了别的盘保存，没有改名、没有删除，双击都能正常打开。")
        lines.append("")
        lines.append("这次卸载替你处理的结果：")
        if restored:
            lines.append("  · 已搬回桌面：%d 个（回到它们原来在桌面的位置）。" % restored)
        if shortcut:
            extra = ("（其中 %d 个是因为桌面已有同名项目，没敢覆盖，留在了收纳目录）" % kept) if kept else ""
            if mode == "move" and not kept:
                lines.append("  · 放到桌面快捷方式：%d 个%s。" % (shortcut, extra))
            elif mode == "shortcut":
                lines.append("  · 文件留在收纳目录，桌面只放了快捷方式：%d 个（快捷方式每个只有几 KB，不占 C 盘空间）。" % shortcut)
                lines.append("    双击桌面上的快捷方式，就能打开收纳目录里对应的文件。")
            else:
                lines.append("  · 放在桌面快捷方式：%d 个%s。" % (shortcut, extra))
        if mode == "none" or (not restored and not shortcut and not failed):
            lines.append("  · 这次选择什么都不动：文件全部留在上面的收纳目录里，桌面没有放快捷方式。")
            lines.append("    想打开哪个文件，进上面的目录双击就行；想放回桌面，复制回去即可。")
        if kept and not shortcut:
            lines.append("  · 因为桌面已有同名项目，留在收纳目录：%d 个（没有覆盖你桌面上的文件）。" % kept)
        if failed:
            lines.append("  · 没能处理：%d 个（可能是权限或磁盘问题），文件仍在收纳目录，没有丢。" % failed)
        if missing_count:
            lines.append("  · 另有 %d 个文件已经不在收纳目录里了（可能你之前手动移走或删掉了），没有动它们。" % missing_count)
        lines.append("")
        if lnks:
            lines.append("  桌面新增的快捷方式（双击可打开，删掉它也不会删原文件）：")
            for lnk in lnks[:12]:
                lines.append("    - %s" % os.path.basename(lnk))
            if len(lnks) > 12:
                lines.append("    - ……等共 %d 个" % len(lnks))
            lines.append("")
        lines.append("  收纳目录里有一份「%s」，记着每个文件原来在桌面的位置和搬走的时间；" % JOURNAL_NAME)
        lines.append("  还留着「%s」说明这个目录是做什么的。" % README_NAME)
        lines.append("  这个目录永远不会被卸载程序删除，可以一直留着，也可以自己整理或删除。")
        if mode == "move" and restored == total_pending:
            lines.append("  这次能搬的都已经搬回桌面，收纳目录里只剩记录文件和说明文件，删掉也没关系。")
    elif root:
        lines.append("【关于收纳文件】")
        lines.append("你的收纳目录在：%s" % root)
        lines.append("这次卸载没有需要搬回桌面的文件；目录里的「%s」和「%s」可以留着，也可以删掉。" % (JOURNAL_NAME, README_NAME))
    else:
        lines.append("【关于收纳文件】")
        lines.append("这次卸载没有留下任何收纳文件，桌面还是你原来的样子。")
    lines.append("")
    lines.append("----------------------------------------")
    lines.append("【一个关于桌面的小建议】")
    lines.append("桌面其实就是 C 盘里的一个文件夹。什么都往桌面堆，C 盘会越来越满，")
    lines.append("系统更新、软件运行、开机速度都会跟着受影响。建议以后：")
    lines.append("  1. 文档、图片、视频、压缩包、安装包这类大文件，直接存到 D 盘、E 盘、F 盘这些空间大的盘；")
    lines.append("  2. 想让它出现在桌面上又随手能点：右键那个文件夹 →「发送到」→「桌面快捷方式」")
    lines.append("     （Win11 在右键的「显示更多选项」里），桌面只留一个几 KB 的入口，不占 C 盘空间；")
    lines.append("  3. 定期清一清桌面上用不到的东西，别等 C 盘红了才想起来。")
    lines.append("")
    lines.append("祝你桌面清爽，C 盘宽裕。")
    lines.append("")
    lines.append("—— WildCode 野码")
    lines.append(appinfo.STUDIO_URL)
    lines.append("")
    return "\r\n".join(lines)


def write_uninstall_note(desktop_dir, text, name=None):
    """把卸载说明写到桌面，返回路径；写不进去返回空串（调用方兜底）。"""
    try:
        os.makedirs(desktop_dir, exist_ok=True)
        path = os.path.join(desktop_dir, name or NOTE_FILENAME)
        with open(path, "w", encoding="utf-8-sig", newline="") as handle:
            handle.write(text)
        return path
    except OSError:
        return ""