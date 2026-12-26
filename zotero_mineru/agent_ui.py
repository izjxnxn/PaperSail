"""Settings for locally installed CLIs, with no access to API keys."""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass

from PySide6.QtCore import QThreadPool, QUrl, Signal, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QFileDialog, QFormLayout, QHBoxLayout, QLabel, QWidget,
                               QMessageBox, QPushButton, QSizePolicy, QVBoxLayout)
from .agent_acp import AcpSession, dsh_models
from .agent_client import AgentClient, cli_workspace, failure, launcher, run_command
from .agent_discovery import AgentSpec, EFFORT_LABELS, GUIDES, NAMES, discover, valid_path
from .clients import ServiceError
from .design import SettingsGroup


def task_choice(combo):
    combo.addItem("模型服务 · API / Ollama", "")
    for key, name in NAMES.items():
        combo.addItem(f"本地 Agent · {name}", key)
    return combo


def inspect_cli(profile, cancelled):
    args = launcher(profile)
    with cli_workspace(profile) as cwd:
        code, out, err = run_command(args + ["--version"], cwd, "", cancelled, 12)
        version = re.search(r"\b\d+\.\d+(?:\.\d+)?(?:-[\w.]+)?", out + err)
        if code or not version:
            return "未能确认版本，请核对 CLI"
        label = version.group()
        checks = {"codex": ["login", "status"], "doubao": ["auth", "status", "--verify"]}
        if profile.key in checks:
            code, _, _ = run_command(args + checks[profile.key], cwd, "", cancelled, 20)
            return label + (" · 登录检查通过，尚未测试任务" if not code else " · 登录未确认，请检查账号或网络")
        return label + " · 请确认 ACP 模型凭据并测试调用"


@dataclass(frozen=True)
class ModelInfo:
    key: str
    title: str
    default: bool
    efforts: tuple[str, ...]
    default_effort: str


def available_models(profile, cancelled):
    try:
        if profile.key == "dsh":
            acp = AcpSession(profile, 60)
            acp.cancelled = cancelled
            try:
                deadline = time.monotonic() + 60
                session = acp.new_session(deadline)
                options = next(x for x in session["configOptions"] if x["id"] == "model")
                models = []
                for key, title, value in dsh_models(options):
                    acp.set_option(session, "model", value, deadline)
                    effort = next((x for x in session["configOptions"] if x["id"] == "reasoning_effort"), {})
                    models.append(ModelInfo(key, title, value == options["currentValue"],
                                            tuple(e["value"] for e in effort.get("options", [])),
                                            effort.get("currentValue", "")))
                return models
            finally:
                acp.close()
        args = ["debug", "models"] if profile.key == "codex" else ["model", "list", "--json"]
        with cli_workspace(profile) as cwd:
            code, out, err = run_command(launcher(profile) + args, cwd, "", cancelled, 60)
        if code:
            failure(code, err + "\n" + out)
        event = json.loads(out)
        if profile.key == "codex":
            return [ModelInfo(m["slug"], m["display_name"], False,
                              tuple(e["effort"] for e in m.get("supported_reasoning_levels", [])),
                              m.get("default_reasoning_level", ""))
                    for m in event["models"] if m["visibility"] == "list"]
        result = event["result"]
        if event["is_error"] or event["subtype"] != "success" or result["type"] != "model_list":
            raise ValueError
        return [ModelInfo(str(row["id"]), row["name"], row.get("is_default", False),
                          tuple(row.get("efforts", [])), row.get("default_effort", ""))
                for row in result["models"]]
    except (TypeError, KeyError, ValueError, AttributeError, StopIteration):
        raise ServiceError("未返回可用模型列表，请检查版本与登录。") from None


class TaskModels(QWidget):
    """Each task remembers its model and effort per CLI. Only the catalog is shared."""
    def __init__(self, panel, route, task, combo):
        super().__init__()
        self.panel, self.route, self.task = panel, route, task
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.model, self.effort = combo(), combo()
        self.model.setMinimumContentsLength(14)
        self.model.setSizeAdjustPolicy(self.model.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.model.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        label = "论文总结" if task == "summary" else "双语翻译"
        self.model.setAccessibleName(label + " Agent 模型")
        self.effort.setAccessibleName(label + " 推理强度")
        self.effort.setToolTip("使用 Agent 原生推理设置，仅对这项任务生效。")
        self.load = QPushButton("获取模型")
        self.load.clicked.connect(lambda: panel.test(route.currentData(), False, models=True))
        test = QPushButton("测试调用")
        test.clicked.connect(lambda: panel.test(route.currentData(), True, task=task))
        row.addWidget(self.model, 1)
        row.addWidget(self.load)
        row.addWidget(test)
        layout.addLayout(row)
        effort_row = QHBoxLayout()
        effort_row.addWidget(QLabel("推理强度"))
        effort_row.addWidget(self.effort, 1)
        layout.addLayout(effort_row)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setObjectName("muted")
        self.hint.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.hint)
        self.model.currentIndexChanged.connect(self.model_changed)
        self.effort.currentIndexChanged.connect(self.store)
        route.currentIndexChanged.connect(self.refresh)
        panel.updated.connect(self.refresh)
        self.refresh()

    def fill_efforts(self, saved):
        profile = self.panel.profile(self.route.currentData())
        catalog = self.panel.catalog.get((profile.key, profile.path))
        model_id = self.model.currentData()
        info = next((m for m in catalog or [] if m.key == model_id), None)
        self.effort.blockSignals(True)
        self.effort.clear()
        title = "跟随 Agent 默认"
        if info and info.default_effort:
            title += f"（{EFFORT_LABELS.get(info.default_effort, info.default_effort)}）"
        if not info:
            title += " · 请选择具体模型" if catalog else " · 请先获取模型"
        self.effort.addItem(title, "")
        if info:
            for value in info.efforts:
                if value in EFFORT_LABELS:
                    self.effort.addItem(f"{EFFORT_LABELS[value]} · {value}", value)
        if saved and self.effort.findData(saved) < 0:
            self.effort.addItem(saved + ("（已不可用，请重选）" if catalog is not None else "（已保存）"), saved)
        self.effort.setCurrentIndex(self.effort.findData(saved))
        self.effort.setEnabled(self.effort.count() > 1)
        self.effort.blockSignals(False)

    def model_changed(self):
        self.fill_efforts("")
        self.store()

    def store(self):
        key = self.route.currentData()
        if key:
            index = self.task + ":" + key
            self.panel.models[index] = self.model.currentData() or ""
            self.panel.efforts[index] = self.effort.currentData() or ""
            self.model.setToolTip(self.model.currentData() or "跟随 Agent 默认模型")
            self.hint.setText("当前选择将用于" + ("论文总结" if self.task == "summary" else "双语翻译"))

    def refresh(self):
        key = self.route.currentData()
        if not key:
            return
        profile = self.panel.profile(key, self.task)
        catalog = self.panel.catalog.get((key, profile.path), [])
        self.model.blockSignals(True)
        self.model.clear()
        self.model.addItem("Agent 默认模型", "")
        for info in catalog:
            self.model.addItem(info.title + ("（默认）" if info.default else ""), info.key)
            self.model.setItemData(self.model.count()-1, info.key, Qt.ItemDataRole.ToolTipRole)
        if profile.model and self.model.findData(profile.model) < 0:
            self.model.addItem(profile.model + ("（列表中未找到）" if catalog else "（已保存）"), profile.model)
        self.model.setCurrentIndex(self.model.findData(profile.model))
        self.model.setToolTip(profile.model or "跟随 Agent 默认模型")
        self.model.blockSignals(False)
        self.fill_efforts(profile.effort)
        self.load.setText("刷新模型" if catalog else "获取模型")
        self.load.setEnabled(key not in self.panel.busy)
        self.hint.setText(self.panel.status.get(key) or ("点击“获取模型”读取此 Agent 的模型列表。"
                          if profile.path else "请先在“本地 AI Agent”中指定命令行路径。"))


class AgentPanel(SettingsGroup):
    scanned = Signal(object)
    checked = Signal(object, str)
    models_ready = Signal(object, object)
    updated = Signal()

    def __init__(self, settings, combo):
        super().__init__("本地 AI Agent")
        self.stop = threading.Event()
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        form = QFormLayout(self)
        intro = QLabel("从已安装的命令行工具中选择。扫描不会执行程序，也不会发送正文。"
                       "使用前请确认路径可信，登录由各 Agent 管理。调用可能联网、消耗额度并保留会话。")
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        form.addRow(intro)
        top = QHBoxLayout()
        self.scan_btn = QPushButton("重新扫描")
        self.scan_btn.clicked.connect(self.refresh)
        self.message = QLabel("正在扫描…")
        top.addWidget(self.message, 1)
        top.addWidget(self.scan_btn)
        form.addRow(top)
        self.fields = {}
        self.models = dict(settings["agent_models"])
        self.efforts = dict(settings["agent_efforts"])
        self.status, self.catalog = {}, {}
        for key, name in NAMES.items():
            row = QHBoxLayout()
            cli = combo()
            cli.setEditable(True)
            cli.setInsertPolicy(cli.InsertPolicy.NoInsert)
            cli.setMinimumContentsLength(12)
            cli.setSizeAdjustPolicy(cli.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cli.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            cli.lineEdit().setPlaceholderText("未检测到 CLI，可手动指定")
            cli.setEditText(settings["agent_paths"].get(key, ""))
            cli.setAccessibleName(name + " 可执行路径")
            row.addWidget(cli, 1)
            pick = QPushButton("浏览…")
            pick.clicked.connect(lambda _, k=key: self.choose(k))
            row.addWidget(pick)
            guide = QPushButton("安装说明")
            guide.clicked.connect(lambda _, k=key: QDesktopServices.openUrl(QUrl(GUIDES[k])))
            row.addWidget(guide)
            button = QPushButton("检查版本与登录")
            button.clicked.connect(lambda _, k=key: self.test(k, False))
            row.addWidget(button)
            form.addRow(name, row)
            state = QLabel()
            state.setObjectName("muted")
            state.setWordWrap(True)
            state.setTextFormat(Qt.TextFormat.PlainText)
            form.addRow("", state)
            self.fields[key] = cli, state
            cli.currentTextChanged.connect(lambda _, k=key: self.changed(k))
        self.busy = set()
        self.scanned.connect(self.populate)
        self.checked.connect(self.report)
        self.models_ready.connect(self.populate_models)
        self.refresh()

    def populate_models(self, profile, models):
        self.busy.discard(profile.key)
        if self.profile(profile.key) != profile:
            self.updated.emit()
            return
        self.catalog[profile.key, profile.path] = models
        self.report(profile, f"已读取 {len(models)} 个模型。选择具体模型后可设置其原生推理强度。")

    def changed(self, key):
        cli, state = self.fields[key]
        cli.setToolTip(cli.currentText())
        self.status.pop(key, None)
        state.setText("设置已变更，请重新检查")
        self.updated.emit()

    def choose(self, key):
        path, _ = QFileDialog.getOpenFileName(self, NAMES[key], "", "CLI (*.exe *.cmd)")
        if path:
            self.fields[key][0].setEditText(path)

    def refresh(self):
        self.scan_btn.setEnabled(False)
        self.pool.start(lambda: self.scanned.emit(discover()))

    def populate(self, result):
        found, desktop = result
        self.scan_btn.setEnabled(True)
        self.message.setText(f"发现 {sum(bool(v) for v in found.values())} 种 CLI · 请核对路径后测试")
        for key, candidates in found.items():
            cli, state = self.fields[key]
            current = cli.currentText().strip()
            cli.clear()
            for item in candidates:
                cli.addItem(item.path, item.source)
                cli.setItemData(cli.count() - 1, item.path, Qt.ItemDataRole.ToolTipRole)
            if current:
                cli.setCurrentIndex(cli.findText(current))
                if cli.currentIndex() < 0:
                    cli.setEditText(current)
            cli.setToolTip(cli.currentText())
            if cli.currentText():
                match = next((c for c in candidates if c.path == cli.currentText()), None)
                source = match.source if match else "手动指定"
                info = f"{source} · {len(candidates)} 个候选入口 · 尚未验证" if valid_path(key, cli.currentText()) else "原路径不可用，请重新选择"
            else:
                info = "仅检测到桌面版，未发现 CLI" if key in desktop else "未检测到命令行工具"
            state.setText(info)

    def profile(self, key, task=""):
        index = task + ":" + key
        return AgentSpec(key, self.fields[key][0].currentText().strip().strip('"'),
                         self.models.get(index, ""), self.efforts.get(index, ""))

    def check_profile(self, profile):
        profile.check()
        catalog = self.catalog.get((profile.key, profile.path))
        if catalog is not None and (profile.model or profile.effort):
            info = next((m for m in catalog if m.key == profile.model), None)
            if not info or (profile.effort and profile.effort not in info.efforts):
                raise ServiceError(f"{profile.display} 已不可用，请重新选择模型和推理强度。")

    def settings(self):
        profiles = [self.profile(k) for k in self.fields]
        return {"agent_paths": {p.key: p.path for p in profiles if p.path},
                "agent_models": dict(self.models), "agent_efforts": dict(self.efforts)}

    def test(self, key, live, *, models=False, task=""):
        if key in self.busy:
            return
        profile = self.profile(key, task)
        try:
            self.check_profile(profile)
        except ServiceError as e:
            self.report(profile, str(e))
            return
        note = ("将使用以下程序发送一条固定短句，不发送论文，可能消耗额度。" if live else
                "将运行以下程序检查版本与登录状态。豆包会在线验证登录。")
        if models:
            note = "将通过以下程序获取模型目录，可能联网并创建空会话，不发送论文。"
        if live:
            note += "\n" + profile.display
        if QMessageBox.question(self, "确认可信程序", note + "\n\n" + profile.path) != QMessageBox.StandardButton.Yes:
            return
        self.busy.add(key)
        self.status[key] = "正在获取模型…" if models else ("正在测试…" if live else "正在检查…")
        self.fields[key][1].setText(self.status[key])
        self.updated.emit()
        def work():
            try:
                if models:
                    self.models_ready.emit(profile, available_models(profile, self.stop.is_set))
                    return
                if live:
                    client = AgentClient(profile, timeout=90)
                    client.cancelled = self.stop.is_set
                    message = client.probe()
                else:
                    message = inspect_cli(profile, self.stop.is_set)
            except ServiceError as e:
                message = str(e)
            except (OSError, ValueError):
                message = "无法运行 CLI，请核对安装位置。"
            self.checked.emit(profile, message)
        self.pool.start(work)

    def report(self, profile, message):
        self.busy.discard(profile.key)
        if self.profile(profile.key).path == profile.path:
            self.fields[profile.key][1].setText(message)
            self.status[profile.key] = message
        self.updated.emit()
