"""Settings panel and foreground consent for software and Zotero bridge updates."""
from __future__ import annotations

import threading
import time
import os

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QFormLayout, QHBoxLayout, QMessageBox, QProgressBar

from . import __version__, updates
from .design import SettingsGroup, Switch, button, label
from . import engine_updates as engines


class UpdateBox(SettingsGroup):
    checked_engine = Signal(object, str, bool)
    result = Signal(str, object)
    progress = Signal(int)

    def __init__(self, owner):
        super().__init__("关于与更新")
        self.owner = owner
        self.config = owner.config
        self.working = False
        self.release = None
        self.info = {}
        self.cancel = threading.Event()
        self.pending_install = self.ready = None
        self.deferred = ""
        self.bridge_waiting = False
        self.prompted = False
        self.manual = False
        self.timer = QTimer(self)
        self.timer.setInterval(2500)
        self.timer.timeout.connect(self.when_idle)
        form = QFormLayout(self)
        form.addRow("文舟 PaperSail", label(f"V{__version__}"))
        self.status = label("检查 GitHub 正式发布版，保留本机配置和历史任务。")
        self.plugin = label("等待 Zotero 连接")
        for widget in (self.status, self.plugin):
            widget.setTextFormat(Qt.TextFormat.PlainText)
            widget.setWordWrap(True)
        self.auto = Switch("每天首次启动时检查主程序和插件更新")
        self.auto.setChecked(self.config.data["check_updates"])
        self.fetch = Switch("自动下载新版安装包，安装前仍需确认")
        self.fetch.setChecked(self.config.data["download_updates"])
        self.fetch.setEnabled(self.auto.isChecked())
        self.auto.toggled.connect(self.fetch.setEnabled)
        form.addRow("启动时", self.auto)
        form.addRow("", self.fetch)
        row = QHBoxLayout()
        self.search = button("检查更新", "refresh", lambda: self.start(True), "primary")
        self.setup = button("下载安装版", "cloud", self.install)
        self.portable = button("便携版", "folder", lambda: self.get(self.release.portable))
        self.stop = button("取消下载", "stop", lambda: self.cancel.set())
        self.unschedule = button("取消计划", "stop", self.cancel_plan)
        self.unschedule.hide()
        for btn in (self.search, self.setup, self.portable, self.stop, self.unschedule):
            row.addWidget(btn)
        row.addStretch()
        self.setup.hide()
        self.portable.hide()
        self.stop.hide()
        form.addRow("主程序", row)
        form.addRow("", self.status)
        self.bar = QProgressBar()
        self.bar.hide()
        form.addRow("", self.bar)
        form.addRow(f"随包插件 {updates.PLUGIN_VERSION}", self.plugin)
        bridge = QHBoxLayout()
        self.bridge_button = button("安装或更新插件", "link", self.install_plugin)
        bridge.addWidget(self.bridge_button)
        bridge.addWidget(button("重新检测", "refresh", lambda: owner.engine.command("bridge-check")))
        bridge.addStretch()
        form.addRow("", bridge)
        self.candidate = engines.bundled()
        self.engine_info = label("")
        self.engine_status = label("")
        for field in (self.engine_info, self.engine_status):
            field.setWordWrap(True)
            field.setTextFormat(Qt.TextFormat.PlainText)
        form.addRow("翻译引擎", self.engine_info)
        self.engine_auto = QCheckBox("每天独立检查引擎更新")
        self.engine_auto.setChecked(self.config.data["check_engine_updates"])
        self.engine_apply = QCheckBox("空闲时自动下载、校验并切换")
        self.engine_apply.setChecked(self.config.data["auto_install_engine"])
        self.engine_apply.setEnabled(self.engine_auto.isChecked())
        self.engine_auto.toggled.connect(self.engine_apply.setEnabled)
        prefs = QHBoxLayout()
        prefs.addWidget(self.engine_auto)
        prefs.addWidget(self.engine_apply)
        prefs.addStretch()
        form.addRow("", prefs)
        actions = QHBoxLayout()
        self.engine_check = button("检查引擎", "refresh", lambda: self.check_engine(True))
        self.engine_update = button("更新引擎", "cloud", lambda: owner.install_engine(), "primary")
        self.engine_back = button("回退", "refresh", self.rollback)
        self.engine_stop = button("取消", "stop", owner._engine_install_cancel.set)
        for btn in (self.engine_check, self.engine_update, self.engine_back, self.engine_stop):
            actions.addWidget(btn)
        actions.addStretch()
        form.addRow("", actions)
        form.addRow("", self.engine_status)
        self.checked_engine.connect(self.engine_result)
        self.idle_engine = QTimer(self)
        self.idle_engine.setInterval(3000)
        self.idle_engine.timeout.connect(self.auto_engine)
        self.refresh_engine()
        links = QHBoxLayout()
        links.addWidget(button("版本记录与下载", "export", lambda: self.open(updates.LATEST)))
        links.addWidget(button("GitHub 项目", "export", lambda: self.open(updates.PROJECT)))
        links.addWidget(button("导入引擎包", "folder", owner.reuse_engine))
        links.addStretch()
        form.addRow("更多", links)
        self.result.connect(self.finish)
        self.progress.connect(self.bar.setValue)

    def refresh_engine(self, message=""):
        home = self.config.home
        ver = engines.current(home)
        try:
            state = engines.state(home)
        except ValueError as error:
            self.engine_info.setText(str(error))
            self.engine_stop.hide()
            return
        managed = not os.environ.get("MINERU_ZOTERO_TRANSLATOR")
        layout = {"2.10.5": "PP-DocLayoutV4", "2.10.4": "PP-DocLayoutV4", "2.10.3": "PP-DocLayoutV4", "2.10.2": "PP-DocLayoutV4",
                  "2.10.1": "PP-DocLayoutV4", "2.10.0": "PP-DocLayoutV4",
                  "2.9.2": "DocLayout-YOLO", "2.9.1": "DocLayout-YOLO"}.get(ver)
        self.engine_info.setText(("BabelDocWorker " + ver + "   ·   BabelDOC " + engines.babel_version(home, ver)
                                  + ("   ·   " + layout if layout else "")
                                  if ver else "尚未启用托管引擎") if managed else "使用外部指定的翻译引擎")
        pkg = self.candidate
        pending = not ver or updates.newer(pkg.worker, ver)
        self.engine_update.setVisible(pending and managed and bool(pkg.size))
        self.engine_update.setText(("升级至 " if ver else "启用 ") + pkg.worker)
        self.engine_back.setVisible(bool(state.get("previous")) and managed)
        self.engine_back.setText("回退至 " + state.get("previous", ""))
        self.engine_controls(False)
        note = (f"可用 {pkg.worker} · BabelDOC {pkg.babel}" if pending and pkg.size else "未发现更高的兼容版本")
        if state.get("hold") and not updates.newer(pkg.worker, state["hold"]):
            note += " · 已回退，此版本暂停自动安装"
        self.engine_status.setText((message + "  " if message else "") + note)

    def engine_controls(self, busy):
        for btn in (self.engine_check, self.engine_update, self.engine_back):
            btn.setEnabled(not busy)
        self.engine_stop.setVisible(busy)

    def check_engine(self, manual=False):
        if not self.engine_check.isEnabled():
            return
        if not manual:
            stamp = self.config.home / "engine-check.txt"
            if not self.config.data["check_engine_updates"]:
                return
            self.auto_engine()
            if not self.engine_check.isEnabled():
                return
            try:
                if stamp.is_file() and stamp.read_text("ascii", errors="ignore")==time.strftime("%Y-%m-%d"):
                    return
            except OSError:
                pass
        self.engine_check.setEnabled(False)
        self.engine_status.setText("正在检查独立引擎版本…")
        def work():
            try:
                pkg = engines.check()
                self.checked_engine.emit(pkg, "", manual)
            except Exception:
                self.checked_engine.emit(None, "无法核实在线版本，仍可使用本地包。", manual)
        threading.Thread(target=work, daemon=True, name="engine-index").start()

    def engine_result(self, pkg, message, manual):
        if pkg:
            self.candidate = pkg
            try:
                (self.config.home / "engine-check.txt").write_text(time.strftime("%Y-%m-%d"), encoding="ascii")
            except OSError:
                pass
        if self.owner._engine_installer and self.owner._engine_installer.is_alive():
            return
        self.refresh_engine(message)
        if not manual and not self.engine_update.isHidden():
            self.owner.statusBar().showMessage("翻译引擎有更新，请到设置 → 关于与更新。", 15000)
            self.auto_engine()

    def auto_engine(self):
        self.idle_engine.stop()
        if (not self.config.data["auto_install_engine"] or not self.config.data["check_engine_updates"]
                or self.engine_update.isHidden() or not self.engine_update.isEnabled()):
            return
        hold = engines.state(self.config.home).get("hold")
        if hold and not updates.newer(self.candidate.worker, hold):
            return
        if updates.busy(self.owner) or self.working or self.pending_install:
            self.idle_engine.start()
            return
        self.owner.install_engine(automatic=True)

    def rollback(self):
        self.idle_engine.stop()
        if QMessageBox.question(self, "回退翻译引擎", "切回上一版，并暂停自动安装刚回退的版本？\n"
                                "旧版可能缺少 PDF 安全修复。配置、术语表和任务记录将保留。",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.owner.install_engine(rollback=True)

    @staticmethod
    def open(url):
        QDesktopServices.openUrl(QUrl(url))

    def start(self, manual=False):
        if self.working or self.deferred in ("idle", "exit"):
            return
        stamp = self.config.home / "update-check.txt"
        if not manual:
            try:
                last = stamp.read_text("ascii") if stamp.exists() else ""
                if not updates.check_due(self.config.data, last):
                    return
                stamp.write_text(time.strftime("%Y-%m-%d"), encoding="ascii")
            except OSError:
                return
        self.manual = manual
        self.status.setText("正在检查主程序与桥接插件…")
        self.run("check", updates.check)

    def run(self, kind, action):
        self.working = True
        self.cancel.clear()
        for btn in (self.search, self.setup, self.portable, self.bridge_button):
            btn.setEnabled(False)

        def work():
            try:
                data = action()
            except Exception as e:
                data = str(e) if isinstance(e, (ValueError, InterruptedError)) else "请检查网络或前往 GitHub 下载。"
                self.result.emit("error", data[:160])
                return
            self.result.emit(kind, data)
        threading.Thread(target=work, name="papersail-update", daemon=True).start()

    def finish(self, kind, data):
        self.working = False
        self.bar.hide()
        self.stop.hide()
        for btn in (self.search, self.setup, self.portable, self.bridge_button):
            btn.setEnabled(True)
        if kind == "error":
            self.status.setText("更新未完成 · " + data)
            return
        if kind == "check":
            self.release = data
            self.setup.setVisible(bool(data.setup))
            self.portable.setVisible(bool(data.portable))
            self.show_bridge(self.info)
            if not updates.newer(data.version, __version__):
                self.status.setText(f"当前已是最新或本地版本更高。GitHub 正式版 {data.version}")
                return
            self.status.setText(f"发现新版 {data.version}，点击版本记录查看详情。")
            if self.ready and self.ready[0] != data.setup:
                self.ready = None
                self.setup.setText("下载安装版")
            if not self.manual and self.config.data["download_updates"] and data.setup:
                self.get(data.setup)
            elif self.manual or not updates.busy(self.owner):
                self.offer()
            else:
                self.deferred = "offer"
                self.timer.start()
            return
        asset, path = data
        self.status.setText(f"{asset.name} 已下载并通过 SHA-256 校验。")
        if kind == "plugin":
            self.owner.install_bridge(source=path)
        elif kind == "portable":
            self.open(QUrl.fromLocalFile(str(path.parent)).toString())
            QMessageBox.information(self, "便携版已下载", "完整解压到新目录。等当前任务结束并从托盘退出后，再启动新版。")
        else:
            self.ready = data
            self.setup.setText("安装已下载的更新")
            if not self.manual and updates.busy(self.owner):
                self.deferred = "ask"
                self.timer.start()
            else:
                self.install()

    def offer(self):
        message = QMessageBox(self)
        message.setTextFormat(Qt.TextFormat.PlainText)
        message.setWindowTitle("发现文舟新版本")
        message.setText(f"文舟 {__version__}  →  {self.release.version}")
        message.setInformativeText(self.release.notes[:450] or "新版已发布，更新时保留配置和历史记录。")
        action = None
        if self.release.setup:
            size = self.release.setup.size / 1048576
            action = message.addButton(f"下载更新（{size:.1f} MB）", QMessageBox.ButtonRole.AcceptRole)
        link = message.addButton("前往 GitHub", QMessageBox.ButtonRole.ActionRole)
        message.addButton("稍后提醒", QMessageBox.ButtonRole.RejectRole)
        message.exec()
        if action and message.clickedButton() is action:
            self.manual = True
            self.install()
        elif message.clickedButton() is link:
            self.open(updates.LATEST)

    def get(self, asset):
        if self.working or not asset:
            return
        self.status.setText("正在下载 " + asset.name)
        self.bar.setValue(0)
        self.bar.show()
        self.stop.show()
        kind = "plugin" if asset.name == updates.PLUGIN else "portable" if asset.name.endswith(".zip") else "setup"
        self.run(kind, lambda: (asset, updates.download(asset, self.config.home, self.cancel, self.progress.emit)))

    def cancel_plan(self):
        self.timer.stop()
        self.deferred = ""
        self.unschedule.hide()
        self.search.setEnabled(True)
        self.setup.setVisible(bool(self.ready))
        self.status.setText("已取消安装计划。已下载的安装包仍然保留。")

    def install(self):
        if not self.ready:
            self.manual = True
            self.get(self.release.setup)
            return
        message = QMessageBox(self)
        message.setWindowTitle("安装文舟更新")
        busy = updates.busy(self.owner)
        message.setText("仍有任务在运行或排队。任务结束后，文舟将退出并打开安装向导，保留配置和任务历史。"
                        if busy else "文舟将退出并打开安装向导，保留配置和任务历史。")
        message.setInformativeText("已核对 GitHub 发布文件的 SHA-256，未验证发布者数字签名。请确认来源可信。")
        now = message.addButton("任务结束后安装" if busy else "退出并安装",
                                QMessageBox.ButtonRole.AcceptRole)
        later = message.addButton("下次退出时安装", QMessageBox.ButtonRole.ActionRole)
        message.addButton("稍后", QMessageBox.ButtonRole.RejectRole)
        message.exec()
        if message.clickedButton() is now:
            self.deferred = "idle"
            self.status.setText("等待任务结束后打开安装向导。" if updates.busy(self.owner) else "准备退出并打开安装向导。")
            self.timer.start()
        elif message.clickedButton() is later:
            self.deferred = "exit"
            self.status.setText("下次空闲退出时打开安装向导。")
        else:
            self.deferred = ""
        if self.deferred:
            self.unschedule.show()
            self.search.setEnabled(False)
            self.setup.hide()

    def when_idle(self):
        if self.working or updates.busy(self.owner):
            return
        from PySide6.QtWidgets import QApplication
        if QApplication.activeModalWidget():
            return
        self.timer.stop()
        if self.deferred == "exit":
            return
        if self.bridge_waiting and not self.deferred:
            self.prompt_bridge()
            return
        mode, self.deferred = self.deferred, ""
        if mode == "offer":
            self.offer()
        elif mode == "ask":
            self.install()
        elif mode == "idle" and self.ready:
            self.pending_install = self.ready
            self.owner.quit_app()

    def shutdown(self):
        self.idle_engine.stop()
        self.timer.stop()
        self.cancel.set()
        if self.deferred == "exit" and not updates.busy(self.owner):
            self.pending_install = self.ready
        if self.pending_install and updates.busy(self.owner):
            self.pending_install = None

    def remote_plugin(self):
        plugin = self.release.plugin if self.release else None
        if plugin and updates.newer(plugin.version, updates.PLUGIN_VERSION) and self.info.get("version"):
            try:
                if updates.newer(plugin.version, self.info["version"]):
                    return plugin
            except ValueError:
                pass
        return None

    def show_bridge(self, info):
        self.info = info
        description, need = updates.bridge_state(info)
        remote = self.remote_plugin()
        if remote:
            description += f" · 可下载 {remote.version}"
        self.plugin.setText(description)
        self.bridge_button.setText("下载新版插件" if remote else "安装或更新插件")
        if (need or remote) and not self.prompted and not self.owner.smoke:
            self.prompted = True
            self.owner.statusBar().showMessage(description + "，请到设置 → 关于与更新。", 30000)
            QTimer.singleShot(500, self.prompt_bridge)

    def prompt_bridge(self):
        if updates.busy(self.owner):
            self.bridge_waiting = True
            self.timer.start()
            return
        self.bridge_waiting = False
        if (updates.bridge_state(self.info)[1] or self.remote_plugin()) and QMessageBox.question(
                self, "更新 Zotero 桥接插件", self.plugin.text() + "\n现在准备 XPI 并查看安装步骤吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.install_plugin()

    def install_plugin(self):
        # Only prepare the XPI. Jobs waiting for a newer bridge must not prevent this action.
        remote = self.remote_plugin()
        if remote:
            self.get(remote)
        else:
            self.owner.install_bridge()
