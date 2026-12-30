# -*- coding: utf-8 -*-
"""WildCode 桌面整理：PySide6 写的 Windows 桌面图标分区整理工具。

入口只负责：日志、单实例锁、创建 QApplication、交给 organizer.app.OrganizerApp。
"""

import os
import sys
import traceback

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)


def _message(title, text):
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, str(text), str(title), 0x10)
    except Exception:  # noqa: BLE001
        pass


def _setup_logging(log_dir):
    import logging
    try:
        os.makedirs(log_dir, exist_ok=True)
        logging.basicConfig(
            filename=os.path.join(log_dir, "organizer.log"),
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(name)s %(message)s",
            encoding="utf-8",
        )
    except OSError:
        pass


def main():
    from organizer import store as store_mod

    _setup_logging(store_mod.config_dir())

    # 守护进程兜底：主程序被强杀 / 崩溃后，清掉桌面列表裁剪区域并把停放图标放回原位。
    # 放在 QApplication 和单实例锁之前，不启动界面、不抢锁。
    if "--restore-park" in sys.argv:
        try:
            from organizer import nativepark
            nativepark.restore_state()
            # 崩溃后配置里还留着上一轮的停放前坐标；不清掉的话，用户之后自己挪过图标，
            # 下次启动退出会按旧坐标把它拉回去。
            try:
                st = store_mod.Store()
                if st.native_positions:
                    st.native_positions.clear()
                    st.save()
            except Exception:  # noqa: BLE001
                import logging
                logging.getLogger("wc_organizer").exception("clear stale native positions failed")
        except Exception:  # noqa: BLE001
            import logging
            logging.getLogger("wc_organizer").exception("restore park failed")
        return 0

    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    from organizer import appinfo

    app.setApplicationName(appinfo.APP_TITLE)
    app.setApplicationVersion(appinfo.version_text())
    app.setOrganizationName(appinfo.PUBLISHER)

    # 安装包卸载前调用：还原收纳到其他盘的文件 / 留快捷方式 / 写卸载说明 txt。
    # 必须在单实例锁之前处理：卸载时旧版程序可能还开着，不能因为锁直接拒掉。
    if "--uninstall-restore" in sys.argv:
        try:
            import logging
            from organizer import storage_ui
            storage_ui.run_uninstall_restore(silent="--silent" in sys.argv)
            return 0
        except Exception:  # noqa: BLE001
            detail = traceback.format_exc()
            import logging
            logging.getLogger("wc_organizer").error("uninstall restore failed:\n%s", detail)
            return 1

    # 单实例保护：Windows 命名内核互斥体（进程退出/崩溃由系统自动释放，不留死锁）
    from organizer import singleton
    if not singleton.acquire():
        # 已有实例在跑：先试着让它把主窗口弹出来，连不上再提示
        if not singleton.notify_existing():
            _message("WildCode 桌面整理", "已经在运行了。\n看看屏幕右下角的托盘图标（黑金四格），单击可以开关整理，双击打开主窗口。")
        return 0

    try:
        from organizer.app import OrganizerApp
        controller = OrganizerApp(app)
        controller.start()
        return app.exec()
    except Exception:  # noqa: BLE001
        detail = traceback.format_exc()
        import logging
        logging.getLogger("wc_organizer").error("crash:\n%s", detail)
        _message("WildCode 桌面整理 出错了", detail[-1200:])
        return 1
    finally:
        try:
            singleton.release()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    sys.exit(main())