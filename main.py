from __future__ import annotations

import argparse
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description="文舟 PaperSail · Zotero PDF 转 Markdown 工具")
    parser.add_argument("--data-dir", type=Path, help="独立配置目录（测试用，扩展进程需设置同一环境变量）")
    parser.add_argument("--studio", type=Path, help="直接译审指定 PDF，不启动自动任务")
    parser.add_argument("--smoke-test", type=Path, help="保存界面截图后自动退出，不启动云端解析")
    parser.add_argument("--test-port", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--prepare-upgrade", action="store_true", help="仅在隔离副本中校验旧数据，不启动任务")
    parser.add_argument("--migrate-only", action="store_true", help="迁移指定数据副本并退出，不运行任务")
    args = parser.parse_args()
    if args.migrate_only and not args.data_dir:
        parser.error("迁移命令必须明确提供数据目录")
    if args.prepare_upgrade or args.migrate_only:
        def no_network(event, details):
            if event in ("socket.connect", "subprocess.Popen"):
                raise PermissionError("升级校验禁止访问网络或启动其他进程")
        sys.addaudithook(no_network)
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    if args.smoke_test:
        if not args.data_dir or not args.test_port or args.test_port == 23119:
            parser.error("截图测试必须使用独立数据目录和模拟端口。")
        os.environ["QT_QPA_PLATFORM"] = "offscreen"

        def isolated(event, details):
            if event == "socket.connect" and details[1] != ("127.0.0.1", args.test_port):
                raise PermissionError("测试只允许访问模拟文库。")
            if event == "subprocess.Popen":
                raise PermissionError("截图时不启动其他程序。")
        sys.addaudithook(isolated)
    if args.data_dir:
        os.environ["MINERU_ZOTERO_HOME"] = str(args.data_dir.resolve())
    from PySide6.QtCore import QLockFile, QTimer, Qt
    from PySide6.QtWidgets import QApplication, QMessageBox
    from zotero_mineru.config import app_home
    from zotero_mineru.upgrade import prepare
    from zotero_mineru.design import NAME, STYLE, app_icon
    from zotero_mineru.gui import Window
    app = QApplication(sys.argv[:1])
    app.setApplicationName("ZoteroMinerU")
    app.setApplicationDisplayName(NAME)
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    # The Windows offscreen plugin has no system font database; use installed fonts for QA.
    if args.smoke_test:
        from PySide6.QtGui import QFontDatabase
        for name in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf", "seguisb.ttf"):
            font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / name
            if font.is_file():
                QFontDatabase.addApplicationFont(str(font))
    try:
        home = app_home().resolve()
        home.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(home / "application.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            if args.prepare_upgrade or args.migrate_only or args.smoke_test:
                return 12
            QMessageBox.information(None, "软件已运行", "转换软件已在运行。请从系统托盘打开，避免重复上传。")
            return 0
        if args.prepare_upgrade:
            prepare(home, probe=True)
            lock.unlock()
            return 0
        if args.smoke_test:
            from zotero_mineru.config import Config
            cfg = Config(home)
            if cfg.data["zotero_port"] != args.test_port or cfg.token or cfg.llm_keys or cfg.scholar_keys or cfg.data["research_enabled"]:
                return 13
        config = prepare(home)
        if args.migrate_only:
            lock.unlock()
            return 0
    except Exception as error:
        if args.prepare_upgrade or args.migrate_only or args.smoke_test:
            return 14
        QMessageBox.critical(None, "升级或配置加载失败", "未启动任务，请保留原始数据与 backups 目录。\n" + str(error))
        return 1
    handler = RotatingFileHandler(config.home / "application.log", maxBytes=2 * 1024 * 1024, backupCount=2, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(message)s")
    if args.studio:
        from zotero_mineru.design import apply_theme
        from zotero_mineru.studio_ui import Studio
        try:
            mode = config.data["theme"]
            apply_theme(app, mode == "dark" or (mode == "system" and app.styleHints().colorScheme() == Qt.ColorScheme.Dark))
            studio = Studio(config, args.studio.resolve())
            if args.smoke_test:
                from zotero_mineru.studio_export import export
                studio.show()
                app.processEvents()
                studio.grab().save(str(args.smoke_test))
                for mode in ("html", "docx", "dual"):
                    suffix = ".pdf" if mode == "dual" else "." + mode
                    export(studio.doc, studio.path, args.smoke_test.with_suffix(suffix), mode)
                studio.close()
            else:
                studio.exec()
            return 0
        except Exception as error:
            logging.exception("无法打开译审项目")
            if not args.smoke_test:
                QMessageBox.warning(None, "译审与导出", str(error))
            return 1
        finally:
            lock.unlock()
    window = Window(config, smoke=bool(args.smoke_test))
    window.show()
    if args.smoke_test:
        def finish():
            target = args.smoke_test.resolve()
            target.parent.mkdir(parents=True, exist_ok=True)
            window.tabs.setCurrentIndex(0)
            expanded = 0
            for n in range(window.paper_model.rowCount()):
                item = window.paper_model.index(n, 0)
                if window.paper_model.rowCount(item) >= 2:
                    window.table.expand(item)
                    expanded += 1
                    if expanded == 2:
                        break
            app.processEvents()
            window.grab().save(str(target))
            for index, suffix in ((1, "research"), (2, "settings"), (3, "help")):
                window.tabs.setCurrentIndex(index)
                app.processEvents()
                window.grab().save(str(target.with_name(target.stem + "-" + suffix + target.suffix)))
            window.tabs.setCurrentIndex(2)  # the settings page scrolled to the bilingual-PDF section
            window.settings_page.ensureWidgetVisible(window.translate_engine_label, 0, 220)
            app.processEvents()
            window.grab().save(str(target.with_name(target.stem + "-translate" + target.suffix)))
            window.settings_links[-1].click()
            app.processEvents()
            window.grab().save(str(target.with_name(target.stem + "-updates" + target.suffix)))
            target.with_suffix(".json").write_text(json.dumps({
                "bridge_version": window.updates.info.get("version"),
                "bridge_status": window.updates.plugin.text(),
                "title": window.windowTitle(), "collection_roots": window.tree.topLevelItemCount(),
                "pdf_rows": window.paper_model.rowCount(), "connection": window.connection.text(),
                "token_masked": window.token.echoMode().name, "worker_running": window.engine.is_alive(),
                "packaged_executable": bool(getattr(sys, "frozen", False)),
                "embedded_xpi": (Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "resources/mineru-zotero-bridge.xpi").is_file(),
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            window.quit_app()
        QTimer.singleShot(4500, finish)
    result = app.exec()
    threads = (window.engine, window.summarizer, window.researcher, window.translator)
    for thread in threads:
        thread.close()
    for thread in threads:
        thread.join(timeout=3)
    if not any(thread.is_alive() for thread in threads):
        window.store.close()
    stopped = not any(thread.is_alive() for thread in threads)
    if stopped:
        lock.unlock()
        if window.updates.pending_install and not args.smoke_test:
            from zotero_mineru.updates import launch
            try:
                launch(*window.updates.pending_install)
            except Exception as error:
                QMessageBox.warning(None, "更新未启动", str(error))
    return result


if __name__ == "__main__":
    raise SystemExit(main())
