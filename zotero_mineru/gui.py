from __future__ import annotations

import logging
import re
import shutil
import sys
import threading
import time
from collections import OrderedDict
import os
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QDateTime, QTimeZone, QObject, QSize, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFormLayout,
    QFrame, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu, QScrollArea,
    QDialog, QDialogButtonBox, QPlainTextEdit,
    QMessageBox, QProgressBar, QPushButton, QSpinBox, QSplitter, QSystemTrayIcon,
    QStackedWidget, QTabWidget, QTextBrowser, QTextEdit,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from . import __version__, qwen, siliconflow, updates
from .update_ui import UpdateBox
from .clients import ServiceError, ZoteroClient, file_url_to_path
from .config import BRIDGE_TRANSLATION_PROTOCOL, MAX_SUMMARY_CONCURRENCY, Config, mineru_limit, summary_limit
from .engine import Engine
from . import offpeak
from .paper_model import (CHILD_ROLE, HEADERS, PAPER_ROLE, PROGRESS_ROLE, SUMMARY_COLUMN,
                          PaperModel, translation_percent)
from .design import (NAME, CollectionTitle, ItemTree, PaperDelegate, PaperTable, SailMark, SettingsGroup, SettingsPage, Switch,
                     app_icon, apply_theme, button, color, icon, label, panel, search_box)
from .llm import (PROVIDERS, ARK_EFFORTS, DEEPSEEK_EFFORTS, DEEPSEEK_MAX_OUTPUT, KIMI_EFFORTS, TRANSLATE_EFFORTS,
                  kimi_flash, membership_summary, model_effort_key, translation_effort_key)
from .agent_discovery import spec
from .agent_ui import AgentPanel, TaskModels, task_choice
from .markdown import page_count
from .researcher import INDEX_MD, RESEARCH_DIR, Researcher, research_model
from .review import OUTPUT, ReviewDialog, missing_items
from . import resources, engine_updates
from .store import ACTIVE, Store
from .summarizer import Summarizer
from .translation import (GLOSSARY, NO_ENGINE, TOKENS_PER_PAGE, Translator, effort_requires_upgrade, engine_command, selected_pages,
                          translation_model, translation_display, effort_upgrade_message)


class Events(QObject):
    event = Signal(str, object)


class ChoiceBox(QComboBox):
    def wheelEvent(self, event):
        # Leave scrolling to the parent page. The popup has its own list view.
        event.ignore()


def deepseek_choice(*, revision=False):
    box = ChoiceBox()
    if revision:
        box.addItem("沿用论文总结的推理强度", "inherit")
    for key, name in DEEPSEEK_EFFORTS.items():
        box.addItem(name + (" · " + key if key else "（当前为高）"), key)
    box.setToolTip("关闭思考会使用非思考模式。低、高、最高控制模型的思考强度。推理量计入输出，实际用量随任务变化。")
    return box


def ark_choice():
    box = ChoiceBox()
    for key, name in ARK_EFFORTS.items():
        box.addItem(f"{name} · {key}" if key and key != "none" else name, key)
    box.setToolTip("服务默认不指定思考模式。关闭思考会发送 thinking.type=disabled。"
                   "其他档位按模型支持的 reasoning_effort 生效，部分模型会映射到相近档位。")
    return box


def model_choices():
    boxes = {}
    for group, options in {**qwen.EFFORTS, **siliconflow.EFFORTS}.items():
        box = ChoiceBox()
        for key, name in options.items():
            box.addItem(name if key in ("", "none", "enabled") else f"{name} · {key}", key)
        box.setToolTip("仅显示当前模型可用的思考档位。“服务默认”由服务商决定，思考可能增加用量。")
        boxes[group] = box
    return boxes


def kimi_choice(service):
    box = ChoiceBox()
    for key, name in KIMI_EFFORTS[service].items():
        box.addItem(f"{name} · {key}", key)
    box.setToolTip("Kimi K3.2 Flash 始终开启思考。翻译默认低，总结默认高，两项独立保存。")
    return box


class NumberBox(QSpinBox):
    def wheelEvent(self, event):
        event.ignore()


HELP = """
<h2>文舟 PaperSail · 使用指南</h2>
<p>本工具用你自己的 MinerU API Token 调用 MinerU 云端解析服务，把 Zotero 分类中论文的 PDF 转为 Markdown，
并作为子附件放回原论文条目。勾选的 PDF 会上传到 MinerU。</p>
<h3>首次使用</h3>
<ol>
<li>打开 Zotero，在 <b>编辑 → 设置 → 高级</b> 中勾选“允许此计算机上的其他应用程序与 Zotero 通信”。</li>
<li>在 <b>设置 → 关于与更新</b> 核对桥接插件版本。旧插件按提示从文件安装新版 XPI，安装后点“重新检测”。同版本无需重复安装。</li>
<li>填写 MinerU API Token，点击“保存设置”，再点“检查 API 连接”。</li>
<li>回到 <b>文献与任务</b>，点分类名称即可浏览该类论文。勾选左侧方框可选择多个分类，点<b>查看已勾选</b>可合并查看这些分类的论文。浏览不会改变勾选或启动转换。</li>
<li>在右侧列表前面的方框中勾选要转换的论文（点表头“全选”可全选/全不选当前显示的论文）。</li>
<li>点击 <b>开始转换</b> 并确认，开始上传本次勾选的 PDF。点击<b>暂停转换</b>可暂停本批任务。</li>
<li>搜索可匹配标题、作者、分类及文件名。全选及新建批量任务仅作用于当前可见论文，筛选不会暂停已开始的任务。</li>
<li>点状态筛选框右侧的列图标可查看文件名与进度详情。点右上角的更多操作菜单可重试失败、停止总结或停止翻译。</li>
</ol>
<h3>转换规则</h3>
<ul>
<li>每篇论文只转换一个 PDF：优先原文 PDF，自动跳过“译文/双语”等翻译版本。</li>
<li>论文默认<b>不勾选</b>。已有 Markdown 的论文仍可勾选用于总结或翻译，全部任务完成的论文不再显示勾选框。</li>
<li><b>论文条目下已经有 Markdown 附件的，一律跳过，不会重复转换。</b></li>
<li>文件名为 <b>MD_作者_论文名称.md</b>，作者与标题的写法与 Zotero 给 PDF 命名时一致（如“Liu 等”“Wu和Cervera”）。</li>
<li>图片以 Base64 形式<b>内嵌在 Markdown 文件内部</b>，没有额外的图片文件夹，单个 .md 文件可以随意复制到其他地方。</li>
<li>PDF 超过 200 页或 200 MB 时，自动拆为每份最多 160 页的文件，按原始页序合并结果。每批最多 50 份。</li>
</ul>
<h3>Markdown 保存在哪里</h3>
<p><b>存入 Zotero（默认）</b>：Markdown 作为普通附件保存在 Zotero 数据目录的 storage 中，随 Zotero 同步；
在 Zotero 中右键附件 →“在文件管理器中显示”即可找到并复制。可在设置中勾选“同时在输出目录保存一份副本”，所有 MD 会集中出现在一个文件夹里。</p>
<p><b>链接到输出目录</b>：所有 Markdown 集中保存在你指定的文件夹，Zotero 中添加的是链接附件（链接附件不随 Zotero 文件同步，请勿移动该文件夹）。</p>
<h3>转换开关与新论文提醒</h3>
<ul>
<li>开关只负责转换<b>当前勾选</b>的论文；这一批全部转换完成（或失败）后，<b>开关自动关闭</b>。新加入的论文不会被自动转换。</li>
<li>勾选左侧一个或多个分类，按需勾选“包含子分类”。点<b>立即扫描</b>，核对缺少全文 Markdown 的完整清单，确认后转换。
右侧的搜索、筛选和加载进度不影响分组扫描。只想转换几篇时，手动勾选右侧论文并点“开始转换”。</li>
<li>没有勾选右侧论文时，点<b>双语 PDF</b>或<b>AI 总结</b>也会检查左侧勾选范围。
缺少 Markdown 的论文可在总结弹窗中另行允许先上传至 MinerU 转换。</li>
<li>开关打开期间再勾选的论文会加入本批转换；取消勾选的会暂停。</li>
<li>网络中断、Zotero 暂时关闭都会自动重试；超过重试次数的显示“失败，待重试”，修复后点击“重试失败”从原阶段继续，不会重复上传已完成的步骤。</li>
<li>缩到系统托盘后任务继续。右键托盘图标选择“退出”才会完全退出。重新启动时，文舟会取消上次排队的论文总结和翻译，需要时请重新提交。PDF 格式转换仍按设置决定是否继续。</li>
</ul>
<h3>AI 论文总结</h3>
<ul>
<li>在 <b>设置 → 本地 AI Agent</b> 核对 Codex、豆包工作或 DeepSeek Harness 的命令行入口并测试调用。
分别在 <b>AI 论文总结</b> 和 <b>双语翻译</b> 选择调用方式。Agent 可能联网并消耗账号额度。仅 Codex 接入了看图。</li>
<li>使用模型服务时，在 <b>设置 → AI 论文总结</b> 选择 API 服务商或本机 Ollama，按需填写 API Key 和模型，点“测试连接”。研究综述和追踪继续使用模型服务。</li>
<li>模型 API 默认同时阅读 20 篇，可设为 1～200 篇。每篇独立撰写中英文稿。默认向支持视觉的模型发送论文图片，可在设置中关闭。</li>
<li>勾选已有 Markdown 的论文，点 <b>AI 总结</b>。也可勾选“PDF 转换为 Markdown 后自动生成 AI 总结”。</li>
<li>生成完成后自动添加到 Zotero。已有总结附件会跳过。删除总结附件后，点击“立即扫描”更新状态。</li>
<li>每篇生成中文 <b>SUM_ZH_作者_论文名称.md</b> 与英文 <b>SUM_EN_作者_论文名称.md</b>。两份文件只有论文题名与正文。请先更新至配套的 2.5.0 桥接插件。长文和大量图表可能需要分批读取。</li>
</ul>
<h3>保留排版翻译（双语对照 PDF）</h3>
<ul>
<li>勾选有原文 PDF 的论文，点 <b>双语 PDF</b>。生成的 <b>双语_作者_论文名称.pdf</b> 每页左边是译文、右边是原文，作为附件加入论文条目，
在 Zotero 中双击即可阅读、批注。</li>
<li>BabelDOC 在本机识别版面，提取段落文字交给模型翻译，再将译文排回 PDF。请对照原文复核公式、数字、图表标签和密集排版。</li>
<li>在 <b>设置 → 双语翻译</b> 中可单独选择翻译用的模型、API 请求并发数、中文字体、
参考文献是否翻译，以及术语表（每行“英文,中文”）。</li>
<li>全文翻译完成后，双语 PDF 自动添加到 Zotero。指定页试译只导出到本地。</li>
<li>扫描件请打开「翻译编辑与导出 → 解析原文 → 扫描件识别」，经确认后上传 MinerU。常规双语 PDF 任务仍要求 PDF 有文字层。</li>
<li>右键论文主行或用文献列表的操作菜单进入「翻译编辑与导出」。单段或按页重译走翻译 API。编辑后可离线排版为 HTML、Word、中文或双语 PDF、Markdown、TXT 和 JSON。</li>
</ul>
<h3>研究综述与新文献追踪</h3>
<ul>
<li>在 <b>研究综述与追踪</b> 页勾选要综述的分类（含全部子分类），选择大模型，点击 <b>开启定期任务</b>。</li>
<li>最底层的分类：大模型阅读其中论文的 AI 总结卡片（没有卡片的用 Zotero 摘要）和论文之间的引用关系，写出研究对象与关键词、研究地图、研究脉络、
研究发展情况和研究进展，再回读关键论文的原文方法与结论段落核对补全；上一级分类在各子分类综述的基础上汇总整合，一直到最上一级。</li>
<li>结果保存在输出目录的 <b>研究地图</b> 文件夹，按分类层级存放 RES_分类名.md（综述）、MAP_分类名.html（研究地图）和 TRK_分类名.md（新文献追踪），
顶层的 研究地图索引.md 汇总全部分类，供 AI 助手先查索引、再读综述、最后读相关论文。</li>
<li>定期执行：默认每 7 天检查一次，只有论文或总结卡片有变化的分类（及其上级）才重新综述；每 7 天追踪一次新文献。软件需要在托盘中运行，错过的会在下次打开时补做。</li>
<li>新文献追踪：以每个分类的论文为种子，找近半年引用了它们的新论文（OpenAlex，填写 Semantic Scholar Key 后再加上其引用列表）和 Semantic Scholar 的相似论文推荐，
按与本分类论文的语义相似度筛选，再由大模型阅读标题和摘要逐篇评分，只列出达到阈值的论文。</li>
</ul>
<h3>关于 Zotero MCP</h3>
<p>本软件不需要 Zotero MCP：MCP 是给 AI 助手用的接口。本软件直接读取 Zotero 自带的本地 API（与 zotero-mcp 本地模式读取的是同一接口），
写入附件则通过附带的小插件完成，因为 Zotero 本地 API 是只读的。</p>
<p>Token 使用 Windows 当前用户的 DPAPI 加密保存，不写入日志。</p>
"""

PLUGIN_FOR_TRANSLATION = ("翻译本身不需要插件，会照常进行；生成的双语 PDF 在插件更新后自动加入论文条目（不会重新翻译）。"
                          "安装方法：在 Zotero 的“工具 → 插件”中，点右上角齿轮 →“从文件安装插件…”，选择本软件提供的 XPI。")
STATUS_FILTERS = [
    ("全部论文", None),
    ("已勾选 / 进行中", ("已勾选", "排队中", "云端排队中", "上传 PDF", "云端解析", "下载结果", "生成 Markdown", "添加到 Zotero", "等待 PDF")),
    ("已完成", ("已完成",)),
    ("已有 Markdown（跳过）", ("已有 Markdown",)),
    ("失败 / 不可用", ("失败", "不可用")),
    ("未勾选 / 暂无 PDF", ("未勾选", "暂无 PDF")),
    ("已有 AI 总结", None),
]


class Window(QMainWindow):
    def __init__(self, config: Config, *, smoke=False):
        super().__init__()
        self.config = config
        self.smoke = smoke
        self._force_quit = False
        self._engine_installer = None
        self._engine_install_cancel = threading.Event()
        self._tree_populating = False
        self._checked_folders = None
        self._watching = False
        self._resume_sent = False
        # Automatic startup reminder and explicit scans have separate lifetimes.
        self._prompt_pending = True
        self._review = None
        self._expanded: set[str] = set()
        self._rows: list[dict] = []
        self._row_flags = None
        self._batch_rows: list[dict] = []
        self._batch_views = OrderedDict()  # References to the current scan, invalidated together on publish.
        self._batch_scope = frozenset()
        self._browse_key = None  # None shows the combined checked collections.
        self._preview_token = None
        self._preview_busy = False
        self._preview_cache = OrderedDict()  # Recent read-only lists, in memory for this window only.
        self._library_titles = None
        self._preview_pool = QThreadPool(self)
        self._preview_pool.setMaxThreadCount(2)
        self._preview_watch = QTimer(self)
        self._preview_watch.setInterval(5000)
        self._preview_watch.timeout.connect(self._refresh_preview)
        self._collection_signature = None
        self._collections: list[dict] = []
        self._research_signature = None
        self._research: dict = {"rows": [], "running": "", "progress": "", "review_last": 0, "track_last": 0}
        self._estimate_purpose = ""
        self.store = Store(config.home / "jobs-v2.sqlite3")
        self.events = Events()
        self.events.event.connect(self.handle_event)
        self.selection_timer = QTimer(self)
        self.selection_timer.setSingleShot(True)
        self.selection_timer.setInterval(900)
        self.selection_timer.timeout.connect(self.scan)
        # Many reads can advance together. Coalesce refreshes without delaying individual cards.
        self.summary_refresh = QTimer(self)
        self.summary_refresh.setSingleShot(True)
        self.summary_refresh.timeout.connect(lambda: self.engine.command("publish"))
        self.summary_scan = QTimer(self)
        self.summary_scan.setSingleShot(True)
        self.summary_scan.timeout.connect(lambda: self.engine.command("scan"))
        self.setWindowTitle(f"{NAME}  {__version__}")
        self.setWindowIcon(app_icon())
        self.setMinimumSize(928, 440)
        self._active_screen = None
        self.resize(self.initial_size(self.screen().availableGeometry().size()))
        self._build()
        self._load_settings()
        # Cancel the previous session's queues before any worker can claim a task.
        summaries = self.store.cancel_summaries()
        translations = self.store.cancel_translations()
        if summaries or translations:
            notice = f"已取消上次排队的总结 {summaries} 篇、翻译 {translations} 篇。需要时请重新提交。"
            self.handle_event("log", notice)
            self.statusBar().showMessage(notice, 15000)
        self.engine = Engine(self.store, self.conversion_settings(), self.config.token, self.config.pairing["token"],
                             self.config.work_dir, self.events.event.emit)
        self.engine.start()
        self.summarizer = Summarizer(self.store, self.config.data, self.config.llm_keys, self.config.pairing["token"],
                                     self.config.work_dir, self.events.event.emit)
        self.summarizer.start()
        self.researcher = Researcher(self.store, self.config.data, self.config.llm_keys, self.config.scholar_keys,
                                     self.config.pairing["token"], self.events.event.emit)
        self.researcher.start()
        self.translator = Translator(self.store, self.config.data, self.config.llm_keys, self.config.pairing["token"],
                                     self.config.work_dir, self.config.home, self.events.event.emit)
        self.engine.active_summaries = self.summarizer.progress
        self.engine.active_translation = lambda: self.translator.active_key
        self.translator.start()
        self._tray()
        if not self.config.token:
            self.tabs.setCurrentWidget(self.settings_page)
        self.nav_buttons[self.tabs.currentIndex()].setFocus()
        if self.config.load_error:
            self.handle_event("log", self.config.load_error)
        if not self.smoke:
            QTimer.singleShot(1200, self.offer_engine_download)
            QTimer.singleShot(5500, self.updates, self.updates.start)
            QTimer.singleShot(7200, self.updates, self.updates.check_engine)

    # ------------------------------------------------------------------ layout

    @staticmethod
    def initial_size(available):
        # Qt reports usable desktop geometry in logical pixels, already scaled per monitor.
        width, height = available.width(), available.height()
        return QSize(min(width-32, max(1180, round(width*.84)), 1720),
                     min(height-52, max(740, round(height*.88)), 1120))

    def showEvent(self, event):
        super().showEvent(event)
        if self._active_screen is None:
            self.windowHandle().screenChanged.connect(self._watch_screen)
            self._watch_screen(self.screen())

    def _watch_screen(self, screen):
        if screen is None:
            return
        if self._active_screen is not None:
            self._active_screen.availableGeometryChanged.disconnect(self._fit_screen)
            QTimer.singleShot(0, self, lambda: self._fit_screen(self.screen().availableGeometry()))
        self._active_screen = screen
        screen.availableGeometryChanged.connect(self._fit_screen)

    def _fit_screen(self, available):
        if not self.isVisible() or self.isMaximized() or self.isMinimized() or self.isFullScreen():
            return
        frame = self.frameGeometry()
        if available.contains(frame):
            return
        maximum = available.size() - (frame.size() - self.size())
        self.resize(self.size().boundedTo(maximum))
        frame = self.frameGeometry()
        self.move(max(available.left(), min(frame.left(), available.right()-frame.width()+1)),
                  max(available.top(), min(frame.top(), available.bottom()-frame.height()+1)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "workspace_layout"):
            return
        width, height = self.width(), self.height()
        compact = height < 600 or width < 980
        gutter = 10 if compact else min(28, max(18, round(width * .01)))
        self.workspace_layout.setContentsMargins(gutter, 8 if compact else 18, gutter, 0)
        self.header_layout.setContentsMargins(gutter+5, 6 if compact else 12, gutter+6, 6 if compact else 12)
        self.main_splitter.setHandleWidth(12 if compact else 20)
        # Keep space for the title, counter and action buttons when restoring a wide sidebar.
        usable = width - 2 * gutter - self.main_splitter.handleWidth()
        self.sidebar.setMaximumWidth(198 if width < 980 else min(440, usable - 680))
        preferred = self._sidebar_width or min(360, max(220, round(width * .15)))
        side = min(preferred, self.sidebar.maximumWidth())
        self.main_splitter.setSizes([side, usable - side])
        self.paper_search.setMaximumWidth(min(560, max(360, width // 4)))
        self.workspace_title.setVisible(height >= 540)
        self.sidebar.layout().setSpacing(1 if height < 540 else 4)
        # Keep two rows of the collection tree visible at the minimum window height.
        self.collection_layout.setSpacing(1 if height < 480 else 8)
        self.collection_layout.setContentsMargins(0, 0, 0, 0 if height < 480 else 6)
        self.logs.setMaximumHeight(64 if height < 550 else 128)

    def _remember_sidebar_width(self, position, index):
        self._sidebar_width = self.sidebar.width()

    def _build(self):
        shell, layout = panel("shell", (0, 0, 0, 0))
        layout.setSpacing(0)
        nav = QFrame()
        nav.setObjectName("nav")
        bar = QHBoxLayout(nav)
        bar.setContentsMargins(23, 12, 24, 12)
        bar.setSpacing(8)
        bar.addWidget(SailMark(34))
        bar.addWidget(label("文舟", "brand"))
        bar.addWidget(label("PaperSail", "wordmark"))
        bar.addSpacing(5)
        bar.addWidget(label(" / ", "crumb"))
        self.breadcrumb = label("", "crumb")
        bar.addWidget(self.breadcrumb)
        bar.addStretch()
        self.connection = label("正在连接 Zotero…", "connection")
        self.connection.setMaximumWidth(260)
        bar.addWidget(self.connection)
        bar.addSpacing(6)
        self.theme_button = button("", "moon", self._toggle_theme, "circle")
        self.theme_button.setFixedSize(32, 32)
        bar.addWidget(self.theme_button)
        layout.addWidget(nav)

        workspace, content = panel("workspace", (18, 18, 18, 0))
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(20)
        splitter.setChildrenCollapsible(False)
        side, navigation = panel("navigation", (2, 4, 2, 6))
        self.sidebar = side
        side.setMinimumWidth(194)
        navigation.setSpacing(4)
        self.workspace_title = label("工作区", "sideTitle")
        navigation.addWidget(self.workspace_title)
        self.sidebar_pages = QStackedWidget()
        self.tabs = QTabWidget()
        self.tabs.tabBar().hide()
        self.tabs.addTab(self._work_tab(), "文献与任务")
        self.tabs.addTab(self._research_tab(), "研究综述与追踪")
        self.settings_page = self._settings_tab()
        self.tabs.addTab(self.settings_page, "设置")
        self.tabs.addTab(self._help_tab(), "使用说明")
        self.nav_buttons = []
        for i, (title, glyph) in enumerate((("文献与任务", "books"), ("研究综述与追踪", "map"),
                                            ("设置", "settings"), ("帮助", "help"))):
            btn = button(title, glyph, role="navItem") if i != 3 else button("", glyph, role="circle", hint="使用指南")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _, n=i: self._navigate(n))
            if i == 3:
                btn.setFixedSize(32, 32)
                bar.addWidget(btn)
            else:
                navigation.addWidget(btn)
            self.nav_buttons.append(btn)
        navigation.addSpacing(5)
        line = label("", "divider")
        line.setFixedHeight(1)
        navigation.addWidget(line)
        navigation.addSpacing(5)
        navigation.addWidget(self.sidebar_pages, 1)
        splitter.addWidget(side)
        splitter.addWidget(self.tabs)
        self._sidebar_width = None
        splitter.splitterMoved.connect(self._remember_sidebar_width)
        splitter.setStretchFactor(1, 1)
        content.addWidget(splitter)
        self.main_splitter, self.header_layout, self.workspace_layout = splitter, bar, content
        layout.addWidget(workspace, 1)
        self.tabs.currentChanged.connect(self._navigate)
        self._navigate(0)
        self.setCentralWidget(shell)
        self.statusBar().setSizeGripEnabled(False)
        self.mineru_warning = QPushButton()
        self.mineru_warning.clicked.connect(self._open_mineru_settings)
        self.mineru_warning.hide()
        self.statusBar().addPermanentWidget(self.mineru_warning)
        self.price_status = label("")
        self.price_status.setObjectName("muted")
        self.statusBar().addPermanentWidget(self.price_status)
        self.price_quick = Switch("DeepSeek 低价工作")
        self.price_quick.setFixedWidth(self.price_quick.sizeHint().width())
        self.statusBar().addPermanentWidget(self.price_quick)
        self.price_switches = (self.price_quick, self.price_summary, self.price_translation)
        for switch in self.price_switches:
            switch.clicked.connect(self._save_price_schedule)
        self.statusBar().addPermanentWidget(label(f"PaperSail   {__version__}   "))
        self.statusBar().showMessage("就绪")
        self.resource_progress_text = QLabel()
        self.resource_progress_text.setMaximumWidth(360)
        self.resource_progress = QProgressBar()
        self.resource_progress.setFixedWidth(180)
        self.resource_progress.setMaximumHeight(20)
        for widget in (self.resource_progress_text, self.resource_progress):
            self.statusBar().addPermanentWidget(widget)
            widget.hide()


    def _navigate(self, index):
        if self.tabs.currentIndex() != index:
            self.tabs.setCurrentIndex(index)
            return
        self.breadcrumb.setText(self.tabs.tabText(index))
        self.sidebar_pages.setCurrentIndex(index)
        for n, btn in enumerate(self.nav_buttons):
            btn.setChecked(n == index)

    def _section_menu(self):
        # Let the long table of contents scroll independently of the primary buttons.
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        side, toc = panel("side", (0, 0, 0, 6))
        toc.setSpacing(4)
        scroll.setWidget(side)
        self.sidebar_pages.addWidget(scroll)
        return side, toc

    def _help_tab(self):
        page, layout = panel()
        side, toc = self._section_menu()
        links = QButtonGroup(side)
        toc.addWidget(label("使用指南", "sideTitle"))
        view = QTextBrowser()
        view.setObjectName("help")
        view.setOpenExternalLinks(True)
        markup = HELP
        headings = re.findall(r"<h3>(.*?)</h3>", HELP)
        for n, title in enumerate(headings):
            markup = markup.replace(f"<h3>{title}</h3>", f'<h3><a name="s{n}"></a>{title}</h3>')
            jump = button(("快速开始", "转换规则", "保存与同步", "批次与暂停", "AI 论文总结",
                           "双语 PDF", "研究综述与追踪", "Zotero MCP")[n],
                          ("play", "file", "folder", "pause", "summary", "translate", "map", "link")[n],
                          lambda _, i=n: view.scrollToAnchor(f"s{i}"), "sideItem")
            jump.setCheckable(True)
            links.addButton(jump)
            jump.setChecked(n == 0)
            toc.addWidget(jump)
        toc.addStretch()
        self.help_view, self.help_markup = view, markup
        layout.addWidget(view)
        return page

    def _work_tab(self):
        work, layout = panel("workspace", (0, 0, 0, 0))
        left, ll = panel("side", (0, 0, 0, 6))
        self.collection_layout = ll
        ll.setSpacing(8)
        self.sidebar_pages.addWidget(left)
        head = QHBoxLayout()
        head.addWidget(label("文献分类", "sideTitle"))
        head.addStretch()
        self.scan_button = button("立即扫描", "refresh", lambda: self.scan(prompt=True), "scan")
        self.scan_button.setToolTip("检查左侧全部勾选分类缺少的 Markdown，确认后转换。右侧筛选不影响扫描。")
        head.addWidget(self.scan_button)
        ll.addLayout(head)
        self.filter = search_box("搜索分类", self.filter_tree)
        ll.addWidget(self.filter)
        self.tree = ItemTree()
        self.tree.setObjectName("folders")
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(14)
        self.tree.itemChanged.connect(self.selection_changed)
        # Qt consumes presses on the checkbox, but emits itemClicked for both checkbox and label.
        self.tree.itemPressed.connect(self.browse_collection)
        self.tree.itemActivated.connect(self.browse_collection)
        ll.addWidget(self.tree, 1)
        self.batch_button = button("查看已勾选", "books", self.show_batch,
                                   hint="合并查看所有已勾选分类的论文")
        ll.addWidget(self.batch_button)
        self.include_sub = Switch("包含子分类")
        self.include_sub.toggled.connect(self.selection_changed)
        ll.addWidget(self.include_sub)
        self.work_summary_auto = Switch("转换后自动总结")
        self.work_summary_auto.setToolTip("开启后，确认转换的论文生成 Markdown 后会继续生成中英文总结。默认关闭。")
        ll.addWidget(self.work_summary_auto)
        right, rl = panel("panel", (19, 17, 19, 8))
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(5, 3, 4, 2)
        self.list_title = CollectionTitle("文献列表")
        toolbar.addWidget(self.list_title)
        self.total_label = label("0", "count")
        self.total_label.setFixedHeight(23)
        toolbar.addWidget(self.total_label)
        toolbar.addStretch()
        self.summary_btn = button("AI 总结", "summary", self.generate_summaries,
                                  hint="总结右侧勾选论文。未勾选论文时，检查左侧全部勾选分类缺少的总结。")
        self.translate_btn = button("双语 PDF", "translate", self.generate_translations,
                                    hint="保留排版翻译右侧勾选论文。未勾选论文时，检查左侧全部勾选分类。")
        self.switch = button("开始转换", "play", self.toggle_switch, "primary",
                             "开始或暂停勾选论文的 PDF 转 Markdown 任务")
        self.more = button("", "more", role="iconOnly", hint="更多操作，包含重试和停止任务")
        actions = QMenu(self.more)
        actions.addAction(icon("refresh"), "重试失败…", self.retry_selected)
        actions.addAction(icon("stop"), "停止 AI 总结…", self.stop_summaries)
        actions.addAction(icon("stop"), "停止翻译", lambda: self.translator.command("cancel"))
        actions.addSeparator()
        actions.addAction(icon("file"), "打开 Markdown", self.open_markdown)
        actions.addAction(icon("translate"), "翻译编辑与导出 · 打开本地 PDF…", lambda: self.open_studio())
        actions.addAction(icon("export"), "在 Zotero 中显示", self.show_in_zotero)
        self.delete_action = actions.addAction(icon("trash", "#b4453b"), "删除选中项…", self.delete_selected)
        self.more.setMenu(actions)
        for widget in (self.summary_btn, self.translate_btn, self.switch, self.more):
            toolbar.addWidget(widget)
        layout.addLayout(toolbar)
        options = QHBoxLayout()
        self.paper_search = search_box("搜索论文、作者或文件名", self.apply_row_filter)
        self.paper_search.setMinimumWidth(175)
        options.addWidget(self.paper_search, 2)
        options.addStretch(1)
        self.selected_label = label("已勾选 0 篇")
        options.addWidget(self.selected_label)
        options.addSpacing(5)
        self.status_filter = ChoiceBox()
        self.status_filter.setAccessibleName("筛选论文状态")
        for title, _ in STATUS_FILTERS:
            self.status_filter.addItem(title)
        self.status_filter.setMaximumWidth(165)
        self.status_filter.currentIndexChanged.connect(self.apply_row_filter)
        options.addWidget(self.status_filter)
        self.column_button = button("", "columns", role="iconOnly", hint="选择显示的列")
        options.addWidget(self.column_button)
        rl.addLayout(options)
        self.table = PaperTable()
        self.table.setObjectName("papers")
        self.paper_model = PaperModel(self)
        self.table.setModel(self.paper_model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setUniformRowHeights(True)
        self.table.setIndentation(17)
        self.table.setExpandsOnDoubleClick(False)
        header = self.table.header()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(58)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.moveSection(8, 6)
        header.setSectionsClickable(True)
        header.sectionClicked.connect(self.header_clicked)
        for index, width in enumerate((62, 250, 100, 110, 165, 165, 112, 113, 140, 220)):
            if index != 1:
                self.table.setColumnWidth(index, width)
        columns = QMenu(self.column_button)
        for col in (2, 3, 4, 5, 6, 7, 8, 9):
            action = columns.addAction(HEADERS[col])
            action.setCheckable(True)
            action.setChecked(col in (6, 7, 8))
            self.table.setColumnHidden(col, not action.isChecked())
            action.toggled.connect(lambda checked, n=col: self._toggle_column(n, checked))
        self.column_button.setMenu(columns)
        self.progress_delegate = PaperDelegate(self.table)
        self.table.setItemDelegate(self.progress_delegate)
        # The model says nothing while it writes, so the bar of the paper being summarised moves with the clock.
        self.progress_timer = QTimer(self)
        self.progress_timer.setInterval(1000)
        self.progress_timer.timeout.connect(self.refresh_progress)
        self.progress_timer.start()
        self.paper_model.choice.connect(self.paper_changed)
        self.table.doubleClicked.connect(self.item_double_clicked)
        self.table.expanded.connect(self._paper_expanded)
        self.table.collapsed.connect(self._paper_collapsed)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.item_menu)
        rl.addWidget(self.table, 1)
        footer = QHBoxLayout()
        self.monitor_label = label("转换未开启", "monitor")
        self.summary = label("")
        self.logs = QTextEdit()
        self.logs.setObjectName("logs")
        self.logs.setReadOnly(True)
        self.logs.document().setMaximumBlockCount(500)
        self.logs.setMaximumHeight(128)
        self.logs.setPlaceholderText("暂无运行记录")
        self.logs.hide()
        self.log_button = button("运行日志", "log", role="flat")
        self.log_button.setCheckable(True)
        self.log_button.toggled.connect(self.logs.setVisible)
        footer.addWidget(self.monitor_label)
        footer.addSpacing(8)
        footer.addWidget(self.summary, 1)
        footer.addWidget(self.log_button)
        rl.addLayout(footer)
        rl.addWidget(self.logs)
        layout.addWidget(right, 1)
        return work

    def _research_tab(self):
        page, layout = panel("workspace", (0, 0, 0, 0))
        left, ll = panel("side", (0, 0, 0, 6))
        self.sidebar_pages.addWidget(left)
        ll.addWidget(label("研究范围", "sideTitle"))
        ll.addWidget(label("勾选分类将包含其子分类"))
        self.research_tree = ItemTree()
        self.research_tree.setObjectName("folders")
        self.research_tree.setHeaderHidden(True)
        self.research_tree.setIndentation(15)
        self.research_tree.itemChanged.connect(self.research_roots_changed)
        ll.addWidget(self.research_tree, 1)
        ll.addWidget(button("研究地图文件夹", "folder", lambda: self.open_research_file("")))
        ll.addWidget(button("打开总索引", "file", lambda: self.open_research_file(INDEX_MD)))
        right = QSplitter(Qt.Orientation.Vertical)
        right.setChildrenCollapsible(False)
        right.setHandleWidth(12)
        top, top_layout = panel()
        bar = QHBoxLayout()
        bar.addWidget(label("研究地图", "section"))
        bar.addStretch()
        bar.addWidget(button("更新综述", "refresh", lambda: self.request_estimate("review")))
        bar.addWidget(button("追踪新文献", "search", self.track_now))
        bar.addWidget(button("停止", "stop", lambda: self.researcher.cancel(), hint="当前请求结束后停止"))
        self.research_switch = QPushButton("开启定期任务")
        self.research_switch.setObjectName("primary")
        self.research_switch.setToolTip("为勾选的分类生成综述，并按设置的周期执行")
        self.research_switch.clicked.connect(self.toggle_research)
        bar.addWidget(self.research_switch)
        bar.setContentsMargins(5, 3, 4, 2)
        layout.addLayout(bar)
        self.research_state = label("研究综述与追踪已关闭", "monitor")
        top_layout.addWidget(self.research_state)
        self.research_table = ItemTree()
        self.research_table.setMinimumHeight(114)
        self.research_table.setColumnCount(7)
        self.research_table.setHeaderLabels(["分类", "论文", "卡片 / 摘要 / 题录", "综述", "生成时间", "新文献", "说明"])
        self.research_table.setUniformRowHeights(True)
        for index, width in enumerate((180, 58, 135, 85, 135, 102, 120)):
            self.research_table.setColumnWidth(index, width)
        self.research_table.itemDoubleClicked.connect(lambda item, _c: self.open_research_row(item, "review"))
        self.research_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.research_table.customContextMenuRequested.connect(self.research_menu)
        top_layout.addWidget(self.research_table, 1)
        self.research_progress = label("勾选分类后可更新综述。双击分类打开报告。")
        self.research_progress.setWordWrap(True)
        top_layout.addWidget(self.research_progress)
        right.addWidget(top)
        settings_scroll = QScrollArea()
        settings_scroll.setWidgetResizable(True)
        settings_scroll.setFrameShape(QFrame.Shape.NoFrame)
        settings_scroll.setWidget(self._research_settings())
        right.addWidget(settings_scroll)
        right.setSizes([370, 310])
        layout.addWidget(right, 1)
        return page




    def _research_settings(self):
        group = SettingsGroup("综述与追踪设置")
        group.setObjectName("researchSettings")
        form = QFormLayout(group)
        form.setVerticalSpacing(11)
        form.setHorizontalSpacing(14)
        self.research_provider = ChoiceBox()
        self.research_provider.addItem("沿用总结页的 API 配置", "")
        for key, (label, *_rest) in PROVIDERS.items():
            self.research_provider.addItem(label, key)
        self.research_provider.currentIndexChanged.connect(self._research_provider_changed)
        self.research_model = ChoiceBox()
        self.research_model.setEditable(True)
        self.research_model.setMinimumWidth(260)
        self.research_model.lineEdit().setPlaceholderText("留空沿用总结页的 API 模型")
        model_row = QHBoxLayout()
        model_row.addWidget(self.research_provider)
        model_row.addWidget(self.research_model, 1)
        form.addRow("大模型", model_row)
        self.research_effort = deepseek_choice()
        form.addRow("DeepSeek 推理强度", self.research_effort)
        self.research_ark = ark_choice()
        form.addRow("方舟综述推理强度", self.research_ark)
        self.research_modes = model_choices()
        for box in self.research_modes.values():
            form.addRow("综述思考模式", box)
        self.research_effort_form = form
        key_hint = QLabel("API Key 和接口地址使用“设置 → AI 论文总结”中该服务商的配置。综述需要读入大量资料，建议选用上下文较长的模型。")
        key_hint.setObjectName("muted")
        key_hint.setWordWrap(True)
        form.addRow(key_hint)
        self.research_interval = NumberBox()
        self.research_interval.setRange(1, 180)
        self.research_interval.setSuffix(" 天")
        self.research_interval.setToolTip("每隔这么多天检查一次；只有论文、总结卡片或子分类综述有变化的分类才重新综述")
        form.addRow("综述检查周期", self.research_interval)
        self.research_reread = NumberBox()
        self.research_reread.setRange(0, 30)
        self.research_reread.setSuffix(" 篇")
        self.research_reread.setSpecialValueText("不回读原文")
        self.research_reread.setToolTip("写完初稿后，回读研究脉络和继承关系中最关键的几篇论文的 Markdown 全文（方法与结论段落），核对补全综述")
        form.addRow("回读关键论文原文", self.research_reread)
        self.research_html = Switch("同时生成可交互的研究地图网页（MAP_分类名.html：论文时间轴、引用关系和子方向）")
        form.addRow(self.research_html)
        self.tracking_enabled = Switch("追踪新发表的相关论文（Semantic Scholar、OpenAlex）")
        form.addRow(self.tracking_enabled)
        self.tracking_interval = NumberBox()
        self.tracking_interval.setRange(1, 90)
        self.tracking_interval.setSuffix(" 天")
        form.addRow("追踪周期", self.tracking_interval)
        self.tracking_window = NumberBox()
        self.tracking_window.setRange(30, 1095)
        self.tracking_window.setSingleStep(30)
        self.tracking_window.setSuffix(" 天内发表")
        form.addRow("追踪时间范围", self.tracking_window)
        self.tracking_budget = NumberBox()
        self.tracking_budget.setRange(1, 100)
        self.tracking_budget.setSuffix(" 篇")
        form.addRow("每个分类每次最多推荐", self.tracking_budget)
        self.tracking_score = NumberBox()
        self.tracking_score.setRange(0, 10)
        self.tracking_score.setSuffix(" / 10 分")
        self.tracking_score.setToolTip("大模型按 0–10 分评价候选论文与本分类的相关程度，达到这个分数才列入追踪报告")
        form.addRow("最低相关度", self.tracking_score)
        for spin in (self.research_interval, self.research_reread, self.tracking_interval, self.tracking_window,
                     self.tracking_budget, self.tracking_score):
            spin.setMaximumWidth(200)
        self.s2_key = QLineEdit()
        self.s2_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.s2_key.setPlaceholderText("可选（免费申请）：不填时公共额度常拥挤，填写后更快更稳定，并加上逐篇引用列表")
        s2_row = QHBoxLayout()
        s2_row.addWidget(self.s2_key, 1)
        s2_row.addWidget(self._link("申请", "https://www.semanticscholar.org/product/api#api-key-form"))
        form.addRow("Semantic Scholar Key", s2_row)
        self.openalex_key = QLineEdit()
        self.openalex_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.openalex_key.setPlaceholderText("可选：填写后额外按关键词检索新论文（免费账户每天约 1 美元额度）")
        oa_row = QHBoxLayout()
        oa_row.addWidget(self.openalex_key, 1)
        oa_row.addWidget(self._link("注册", "https://openalex.org/"))
        form.addRow("OpenAlex Key", oa_row)
        save = QPushButton("保存设置")
        save.clicked.connect(lambda: self.save_settings(feedback=True) and self.research_progress.setText("设置已保存。"))
        form.addRow(save)
        hint = QLabel("综述和追踪全部由你选择的大模型完成，费用按服务商计费；开启前会提示预计调用次数和输入 tokens。"
                      "文件保存在输出目录的“研究地图”文件夹，不写入 Zotero。")
        hint.setWordWrap(True)
        hint.setObjectName("muted")
        form.addRow(hint)
        return group

    def _model_list(self, provider):
        return self._fetched_models.get(provider, PROVIDERS.get(provider, ("", "", "", []))[3])

    def _research_provider_changed(self, *_):
        provider = self.research_provider.currentData() or self.llm_provider.currentData()
        current = self.research_model.currentText()
        if provider in ("qianwen", "siliconflow") or getattr(self, "_research_current", None) in ("qianwen", "siliconflow"):
            current = ""
        self._research_current = provider
        self.research_model.clear()
        self.research_model.addItems(self._model_list(provider))
        self.research_model.setCurrentText(current if self.research_provider.currentData() else "")

    def _settings_tab(self):
        settings = QWidget()
        settings.setObjectName("settingsPage")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        sl = QVBoxLayout(settings)
        sl.setContentsMargins(0, 0, 6, 0)
        sl.setSpacing(10)
        cloud = SettingsGroup("MinerU 云端解析")
        form = QFormLayout(cloud)
        self.token = QLineEdit()
        self.token.setEchoMode(QLineEdit.EchoMode.Password)
        self.token.setPlaceholderText("粘贴你自己的 MinerU API Token")
        token_row = QHBoxLayout()
        token_row.addWidget(self.token, 1)
        show = QCheckBox("显示")
        show.toggled.connect(lambda checked: self.token.setEchoMode(
            QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password))
        token_row.addWidget(show)
        probe = QPushButton("检查 API 连接")
        probe.clicked.connect(self.probe)
        token_row.addWidget(probe)
        form.addRow("API Token", token_row)
        form.addRow("获取 Token", self._link("前往 MinerU 创建 Token ↗", "https://mineru.net/apiManage/token"))
        self.token_state = QLabel("尚未验证")
        self.token_state.setWordWrap(True)
        form.addRow("Token 状态", self.token_state)
        self.mineru_concurrency = NumberBox()
        self.mineru_concurrency.setRange(1, 50)
        self.mineru_concurrency.setSuffix(" 篇")
        self.mineru_concurrency.setToolTip("默认 20 篇，允许 1～50 篇。每篇同时上传一份，云端排队由 MinerU 管理。")
        form.addRow("并发文献数", self.mineru_concurrency)
        self.model = ChoiceBox()
        self.model.addItem("VLM 高精度模型（推荐）", "vlm")
        self.model.addItem("Pipeline 传统模型", "pipeline")
        form.addRow("解析模型", self.model)
        self.language = ChoiceBox()
        for display, value in (("中文 / 英文混合（ch）", "ch"), ("英文（en）", "en"), ("繁体中文（chinese_cht）", "chinese_cht"),
                             ("日文（japan）", "japan"), ("韩文（korean）", "korean"), ("拉丁语系（latin）", "latin")):
            self.language.addItem(display, value)
        form.addRow("文档语言", self.language)
        for widget in (self.mineru_concurrency, self.model, self.language):
            widget.setFixedWidth(235)
            form.setAlignment(widget, Qt.AlignmentFlag.AlignRight)
        self.ocr = Switch("强制 OCR（扫描版 PDF）")
        self.formula = Switch("识别公式")
        self.tables_flag = Switch("识别表格")
        for widget in (self.ocr, self.formula, self.tables_flag):
            form.addRow(widget)
        disclosure = QLabel("确认后将 PDF 上传至 MinerU。超过 200 页或 200 MB 时自动拆分，每份最多 160 页、200 MB。"
                            "每批最多 50 份，按原页序合并。账号每天前 1000 页享最高优先级，超出后优先级降低。")
        disclosure.setWordWrap(True)
        disclosure.setObjectName("muted")
        form.addRow(disclosure)
        sl.addWidget(cloud)

        saving = SettingsGroup("Markdown 保存")
        sf = QFormLayout(saving)
        self.storage_mode = ChoiceBox()
        self.storage_mode.addItem("存入 Zotero 存储（随文库同步，推荐）", "import")
        self.storage_mode.addItem("链接到输出目录（所有 MD 集中在一个文件夹）", "link")
        self.storage_mode.currentIndexChanged.connect(self._storage_mode_changed)
        sf.addRow("保存方式", self.storage_mode)
        self.output = QLineEdit()
        browse = QPushButton("选择目录")
        browse.clicked.connect(self.choose_output)
        open_output = QPushButton("打开")
        open_output.clicked.connect(self.open_output)
        output_row = QHBoxLayout()
        output_row.addWidget(self.output, 1)
        output_row.addWidget(browse)
        output_row.addWidget(open_output)
        sf.addRow("输出目录", output_row)
        self.export_copy = Switch("同时在输出目录保存一份副本（方便整体复制）")
        sf.addRow(self.export_copy)
        hint = QLabel("文件名：MD_作者_论文名称.md（作者、标题写法与 Zotero 给 PDF 命名一致）。图片以 Base64 内嵌在论文原位置，不生成图片文件夹。")
        hint.setWordWrap(True)
        hint.setObjectName("muted")
        sf.addRow(hint)
        sl.addWidget(saving)
        self.agent_panel = AgentPanel(self.config.data, ChoiceBox)
        sl.addWidget(self.agent_panel)
        ai, translate = self._ai_group(), self._translate_group()
        sl.addWidget(ai)
        sl.addWidget(translate)

        local = SettingsGroup("Zotero 连接")
        lf = QFormLayout(local)
        self.port = NumberBox()
        self.port.setRange(1024, 65535)
        lf.addRow("Zotero 本地端口", self.port)
        self.interval = NumberBox()
        self.interval.setRange(15, 3600)
        self.interval.setSuffix(" 秒")
        lf.addRow("定时补扫间隔", self.interval)
        self.resume = Switch("下次打开软件时，如有未完成的转换任务则自动继续（默认关闭）")
        lf.addRow(self.resume)
        for spin in (self.port, self.interval):
            spin.setMaximumWidth(180)
        install = QPushButton("安装/更新 Zotero 插件…")
        install.clicked.connect(self.install_bridge)
        install_row = QHBoxLayout()
        install_row.addWidget(install)
        install_row.addWidget(QLabel("（Zotero 本地 API 只读，写入附件需要这个小插件）"))
        install_row.addStretch()
        lf.addRow("桥接插件", install_row)
        sl.addWidget(local)
        self.updates = UpdateBox(self)
        sl.addWidget(self.updates)

        sl.addStretch()
        scroll.setWidget(settings)
        page = SettingsPage()
        page.scroll = scroll
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        row = QHBoxLayout()
        row.setContentsMargins(5, 3, 14, 2)
        row.addWidget(label("偏好设置", "section"))
        self.settings_message = label("")
        self.settings_message.setWordWrap(True)
        row.addWidget(self.settings_message, 1)
        row.addWidget(button("刷新 Zotero 连接", "refresh", self.scan))
        row.addWidget(button("保存设置", "save", lambda: self.save_settings(feedback=True), "primary"))
        column.addLayout(row)
        column.addWidget(scroll, 1)
        side, toc = self._section_menu()
        toc.addWidget(label("设置分类", "sideTitle"))
        self.theme = ChoiceBox()
        self.theme.setMinimumWidth(96)
        self.theme.setAccessibleName("界面主题")
        self.theme.setToolTip("界面主题 · 选择后立即预览，点击保存设置后记住选择")
        for title, mode in (("跟随系统", "system"), ("浅色", "light"), ("深色", "dark")):
            self.theme.addItem(title, mode)
        groups = [cloud, saving, self.agent_panel, ai, translate, local, self.updates]
        self.settings_links = []
        for group, name, glyph in zip(groups, ("云端解析", "文件保存", "本地 AI Agent", "AI 论文总结", "双语翻译", "Zotero 连接", "关于与更新"),
                                      ("cloud", "folder", "terminal", "summary", "translate", "link", "refresh")):
            group.layout().setVerticalSpacing(16)
            group.layout().setHorizontalSpacing(18)
            for nested in group.findChildren(QHBoxLayout):
                nested.setSpacing(7)
            jump = button(name, glyph, role="sideItem")
            jump.setCheckable(True)
            jump.clicked.connect(lambda _, g=group: scroll.verticalScrollBar().setValue(g.y()))
            self.settings_links.append(jump)
            toc.addWidget(jump)
        def highlight(value):
            bar = scroll.verticalScrollBar()
            active = len(groups)-1 if bar.maximum() and value == bar.maximum() else max(
                (i for i,g in enumerate(groups) if g.y() <= value + 14), default=0)
            for i, b in enumerate(self.settings_links):
                b.setChecked(i == active)
        scroll.verticalScrollBar().valueChanged.connect(highlight)
        self.settings_links[0].setChecked(True)
        def select_link(chosen):
            for link in self.settings_links:
                link.setChecked(link is chosen)
        for link in self.settings_links:
            link.clicked.connect(lambda _, current=link: select_link(current))
        toc.addStretch()
        appearance = QHBoxLayout()
        appearance.setSpacing(3)
        appearance.addWidget(label("界面外观", "sideTitle"))
        appearance.addWidget(self.theme, 1)
        toc.addLayout(appearance)
        return page

    def _price_controls(self, form):
        switch = Switch("DeepSeek 仅在低价时段启动新论文（总结与翻译共用，立即保存）")
        form.addRow(switch)
        info = label("")
        info.setObjectName("muted")
        info.setWordWrap(True)
        form.addRow(info)
        return switch, info

    def _save_price_schedule(self, enabled):
        previous = self.config.data["deepseek_offpeak"]
        try:
            if enabled:
                self.translator.low_price_only = True
                self.summarizer.low_price_only = True
            self.config.data["deepseek_offpeak"] = enabled
            self.config.save()
        except (OSError, RuntimeError, ValueError) as error:
            self.config.data["deepseek_offpeak"] = previous
            self.statusBar().showMessage(str(error), 15000)
        for switch in self.price_switches:
            switch.setChecked(self.config.data["deepseek_offpeak"])
        self.translator.low_price_only = self.config.data["deepseek_offpeak"]
        self.summarizer.low_price_only = self.config.data["deepseek_offpeak"]
        self._refresh_price()

    def _refresh_price(self):
        current = offpeak.now()
        enabled = self.config.data["deepseek_offpeak"]
        peak, change = offpeak.boundary(current)
        stamp = enabled, current.replace(second=0, microsecond=0)
        if getattr(self, "_price_stamp", None) == stamp:
            return
        self._price_stamp = stamp
        blocked = enabled and peak
        if hasattr(self, "engine") and getattr(self, "_price_state", None) != (enabled, blocked):
            self.engine.command("price_window", enabled)
        self._price_state = enabled, blocked
        zone = QTimeZone(b"America/Los_Angeles")
        def los_angeles(dt):
            return QDateTime.fromSecsSinceEpoch(int(dt.timestamp()), zone).toString("MM-dd HH:mm t")
        action = "恢复派发" if peak else "暂停派发"
        state = "高峰" if peak else "低价"
        note = (f"北京 {current:%m-%d %H:%M} · 当前{state}　|　洛杉矶 {los_angeles(current)}\n"
                f"下次{action}　北京 {change:%m-%d %H:%M}　|　洛杉矶 {los_angeles(change)}\n"
                "北京时间周一至周五 09:00–12:00、14:00–18:00 暂停启动新任务。周末及中国法定节假日全天低价。\n"
                "已开始的论文继续处理至完成。跨入高峰后发出的请求可能按高峰价计费。")
        if current.year not in offpeak.MOVING:
            note += " 本年度尚未收录农历节日和清明日期，按普通工作日时段执行。"
        for info in (self.price_summary_info, self.price_translation_info):
            info.setText(note)
        for switch in (*self.price_switches, self.price_status):
            switch.setToolTip(note)
        self.price_status.setText(f"{state} · 北京 {change:%m-%d %H:%M} {action}" if enabled else "")

    def _ai_group(self):
        group = SettingsGroup("AI 论文总结")
        form = QFormLayout(group)
        self.summary_agent = task_choice(ChoiceBox())
        form.addRow("调用方式", self.summary_agent)
        self.summary_models = TaskModels(self.agent_panel, self.summary_agent, "summary", ChoiceBox)
        form.addRow("Agent 模型", self.summary_models)
        self.summary_auto = Switch("PDF 转换为 Markdown 后自动生成 AI 总结")
        self.summary_auto.setToolTip(self.work_summary_auto.toolTip())
        form.addRow(self.summary_auto)
        self.summary_auto.toggled.connect(self.work_summary_auto.setChecked)
        self.work_summary_auto.toggled.connect(self.summary_auto.setChecked)
        self.work_summary_auto.clicked.connect(self._save_work_summary_auto)
        self.price_summary, self.price_summary_info = self._price_controls(form)
        self._llm_current = None
        self._fetched_models = {}
        self.llm_provider = ChoiceBox()
        for key, (label, *_rest) in PROVIDERS.items():
            self.llm_provider.addItem(label, key)
        self.llm_provider.currentIndexChanged.connect(self._provider_changed)
        form.addRow("API 服务商", self.llm_provider)
        self.llm_base = QLineEdit()
        self.llm_base.setPlaceholderText("填写服务商的 Base URL，不含 /chat/completions")
        reset = QPushButton("恢复默认地址")
        reset.clicked.connect(lambda: self.llm_base.setText(PROVIDERS[self.llm_provider.currentData()][2]))
        base_row = QHBoxLayout()
        base_row.addWidget(self.llm_base, 1)
        base_row.addWidget(reset)
        form.addRow("接口地址", base_row)
        self.llm_key = QLineEdit()
        self.llm_key.setEchoMode(QLineEdit.EchoMode.Password)
        show = QCheckBox("显示")
        show.toggled.connect(lambda checked: self.llm_key.setEchoMode(
            QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password))
        key_row = QHBoxLayout()
        key_row.addWidget(self.llm_key, 1)
        key_row.addWidget(show)
        form.addRow("API Key", key_row)
        self.llm_model = ChoiceBox()
        self.llm_model.setEditable(True)
        self.llm_model.setMinimumWidth(280)
        fetch = QPushButton("获取模型列表")
        fetch.clicked.connect(lambda: self.save_settings() and self.summarizer.command("models"))
        test = QPushButton("测试连接")
        test.clicked.connect(self.test_llm)
        model_row = QHBoxLayout()
        model_row.addWidget(self.llm_model, 1)
        model_row.addWidget(fetch)
        model_row.addWidget(test)
        form.addRow("模型", model_row)
        ark_hint = QLabel("填写方舟 API Key。模型可选已开通的模型 ID，也可直接粘贴 ep- 开头的推理接入点 ID。"
                          "读取论文插图时请选择支持图片输入的模型。")
        ark_hint.setObjectName("muted")
        ark_hint.setWordWrap(True)
        form.addRow(ark_hint)
        self.summary_ark = ark_choice()
        form.addRow("方舟总结推理强度", self.summary_ark)
        model_hint = QLabel()
        model_hint.setObjectName("muted")
        model_hint.setWordWrap(True)
        form.addRow(model_hint)
        self.summary_modes = model_choices()
        for box in self.summary_modes.values():
            form.addRow("总结思考模式", box)
        self.summary_effort = deepseek_choice()
        form.addRow("DeepSeek 推理强度", self.summary_effort)
        self.summary_kimi = {service: kimi_choice(service) for service in KIMI_EFFORTS}
        for box in self.summary_kimi.values():
            form.addRow("总结推理强度", box)
        member_hint = QLabel("请使用 Kimi Code 会员密钥。开启自动总结后，只处理你确认转换的这批论文。"
                             "后台扫描和重启恢复不会触发会员总结，遇到限额不会切换到付费接口。")
        member_hint.setObjectName("muted")
        member_hint.setWordWrap(True)
        form.addRow(member_hint)
        def show_efforts():
            api = self.llm_provider.currentData()
            enabled = api=="deepseek" and not self.summary_agent.currentData()
            form.setRowVisible(self.summary_effort, enabled)
            ark = api == "ark" and not self.summary_agent.currentData()
            form.setRowVisible(ark_hint, ark)
            form.setRowVisible(self.summary_ark, ark)
            fetch.setVisible(api != "qianwen")
            active = api in ("qianwen", "siliconflow") and not self.summary_agent.currentData()
            model = self.llm_model.currentText().strip()
            info = qwen.profile(api, model)
            form.setRowVisible(model_hint, active)
            if active:
                hint = ("使用北京区工作空间的按量付费 API Key。可选择文本模型或填写已开通的模型 ID。"
                        if api == "qianwen" else "填写硅基流动 API Key 后可获取文本对话模型。"
                        "手填时请保留厂商名称和原有的 Pro/ 前缀。")
                if (info and not info.vision) or (api == "siliconflow" and model in siliconflow.TEXT_ONLY):
                    hint += "该模型只读文字，请关闭看图。"
                if info and info.group == "qwen_thinking":
                    hint += "该模型始终开启思考。"
                model_hint.setText(hint)
            effort_group = model_effort_key(api, model) if active else ""
            for group, box in self.summary_modes.items():
                form.setRowVisible(box, group == effort_group)
            service = kimi_flash(api, self.llm_model.currentText()) if not self.summary_agent.currentData() else ""
            for name, box in self.summary_kimi.items():
                form.setRowVisible(box, service == name)
            form.setRowVisible(member_hint, service == "kimi_code")
            fetch.setEnabled(api != "kimi_code")
            research = self.research_provider.currentData() or api
            self.research_effort_form.setRowVisible(self.research_effort, research=="deepseek")
            self.research_effort_form.setRowVisible(self.research_ark, research == "ark")
            model = self.research_model.currentText().strip() if self.research_provider.currentData() else ""
            if not model:
                model = self.llm_model.currentText() if research == api else self.config.data["llm_models"].get(research, "")
            effort_group = model_effort_key(research, model)
            for group, box in self.research_modes.items():
                self.research_effort_form.setRowVisible(box, group == effort_group)
        self.summary_concurrency = NumberBox()
        self.summary_concurrency.setRange(1, MAX_SUMMARY_CONCURRENCY)
        self.summary_concurrency.setSuffix(" 篇")
        self.summary_concurrency.setMaximumWidth(220)
        self.summary_concurrency.setToolTip("默认 20 篇，可设为 1～200 篇。各篇独立阅读，同一篇按顺序处理。"
                                            "并发越高，占用的内存、带宽和单位时间内消耗的额度越多。")
        form.addRow("并行阅读论文数", self.summary_concurrency)
        form.addRow("总结输出", QLabel("中文和英文各一份 Markdown"))
        outline = QLabel("首段概括研究对象、方法和主要发现，便于检索。正文详述研究方法和关键结果，按需展开理论模型与数值算法。")
        outline.setWordWrap(True)
        form.addRow("全文结构", outline)
        self.budget = NumberBox()
        self.budget.setRange(0, 2000000)
        self.budget.setSingleStep(10000)
        self.budget.setSuffix(" tokens")
        self.budget.setSpecialValueText("自动（按需分段）")
        self.budget.setToolTip("正文超过上下文或图片较多时，按段阅读、核对后合并。")
        form.addRow("单次输入上限", self.budget)
        self.max_output = NumberBox()
        self.max_output.setRange(0, DEEPSEEK_MAX_OUTPUT)
        self.max_output.setSingleStep(4096)
        self.max_output.setSuffix(" tokens")
        self.max_output.setSpecialValueText("自动（按模型调整）")
        self.max_output.setToolTip("DeepSeek 官方接口单次最多 393216 tokens，包含思考和正文。"
                                   "输入和输出合计还受上下文长度限制。不同模型的上限不同。")
        form.addRow("最大输出", self.max_output)
        self.part_tokens = NumberBox()
        self.part_tokens.setRange(4000, 500000)
        self.part_tokens.setSingleStep(2000)
        self.part_tokens.setSuffix(" tokens")
        self.part_tokens.setToolTip("仅当论文超过模型上下文长度时使用：按顺序分段精读，每段的长度")
        form.addRow("超长论文分段长度", self.part_tokens)
        for spin in (self.part_tokens, self.budget, self.max_output):
            spin.setMaximumWidth(220)
        self.summary_vision = Switch("把论文图片一并发给支持视觉的模型，可能增加费用")
        self.summary_vision.setToolTip("按所选范围发送插图和 PDF 页面。仅抽样模式受图片上限约束。看图可能增加费用。")
        self.vision_max = NumberBox()
        self.vision_max.setRange(0, 200)
        self.vision_max.setSpecialValueText("全部图片（按需分批）")
        self.vision_max.setSuffix(" 张")
        self.vision_max.setMaximumWidth(220)
        form.addRow(self.summary_vision)
        self.index_images = ChoiceBox()
        self.index_images.addItem("全部图表 · PDF 图表页与补充切图（默认）","all")
        self.index_images.addItem("完整 PDF · 逐页看图","pages")
        self.index_images.addItem("抽样看图 · 按数量均匀选取","sample")
        form.addRow("图表范围",self.index_images)
        form.addRow("每篇最多看图", self.vision_max)
        self.index_fen = NumberBox()
        self.index_fen.setRange(0,100000)
        self.index_fen.setSuffix(" 分 / 篇")
        self.index_fen.setSpecialValueText("关闭预警")
        self.index_fen.setToolTip("按 Flash 高峰、输入未命中缓存、输出含推理 2.4 万估算。超过时发送前停止。不是实际费用上限。")
        form.addRow("单轮费用预警",self.index_fen)
        self.index_preview = QPushButton("选择本地文件，离线预估图表与费用…")
        self.index_preview.clicked.connect(self._index_estimate)
        form.addRow("Flash 用量",self.index_preview)
        def update_mode():
            key = self.summary_agent.currentData()
            see = self.summary_vision.isChecked() and key in ("", "codex")
            form.setRowVisible(self.index_images, see)
            form.setRowVisible(self.index_fen, not key and self.llm_provider.currentData()=="deepseek"
                               and self.llm_model.currentText().strip()=="deepseek-flash")
            form.setRowVisible(self.vision_max, see and self.index_images.currentData()=="sample")
            self.vision_max.setSpecialValueText("默认抽取 4 张")
            form.setRowVisible(self.summary_models, bool(key))
            for control in (self.llm_provider, base_row, key_row, model_row, self.summary_concurrency, self.max_output):
                form.setRowVisible(control, not key)
            self.summary_vision.setEnabled(key in ("", "codex"))
            self.vision_max.setEnabled(see)
            self.summary_vision.setText("此 Agent 暂仅支持文本" if key in ("doubao", "dsh") else
                                        "阅读论文图片，关闭后仅处理文字")
        self.llm_provider.currentIndexChanged.connect(show_efforts)
        self.llm_model.currentTextChanged.connect(show_efforts)
        self.research_provider.currentIndexChanged.connect(show_efforts)
        self.research_model.currentTextChanged.connect(show_efforts)
        self.summary_agent.currentIndexChanged.connect(show_efforts)
        show_efforts()
        self.summary_agent.currentIndexChanged.connect(update_mode)
        self.summary_vision.toggled.connect(update_mode)
        self.index_images.currentIndexChanged.connect(update_mode)
        self.llm_provider.currentIndexChanged.connect(update_mode)
        self.llm_model.currentTextChanged.connect(update_mode)
        update_mode()
        hint = QLabel("每篇阅读全文，生成两份独立的 Markdown 正文。按问题说明条件、关键数据、对照结果与局限。"
                      "完成后自动加入 Zotero，已有总结附件会跳过。需要桥接插件 2.5.0。")
        hint.setWordWrap(True)
        hint.setObjectName("muted")
        form.addRow(hint)
        return group

    def _translate_group(self):
        group = SettingsGroup("保留排版翻译（双语对照 PDF：左边译文、右边原文）")
        form = QFormLayout(group)
        self.translate_agent = task_choice(ChoiceBox())
        form.addRow("调用方式", self.translate_agent)
        self.translate_models = TaskModels(self.agent_panel, self.translate_agent, "translate", ChoiceBox)
        form.addRow("Agent 模型", self.translate_models)
        self.price_translation, self.price_translation_info = self._price_controls(form)
        self.translate_provider = ChoiceBox()
        self.translate_provider.addItem("沿用总结页的 API 配置", "")
        for key, (label, *_rest) in PROVIDERS.items():
            self.translate_provider.addItem(label, key)
        self.translate_provider.currentIndexChanged.connect(self._translate_provider_changed)
        self.translate_model = ChoiceBox()
        self.translate_model.setEditable(True)
        self.translate_model.setMinimumWidth(260)
        self.translate_model.lineEdit().setPlaceholderText("留空沿用总结页的 API 模型")
        model_row = QHBoxLayout()
        model_row.addWidget(self.translate_provider)
        model_row.addWidget(self.translate_model, 1)
        form.addRow("大模型", model_row)
        self.translate_effort = deepseek_choice()
        self.translate_efforts = {"deepseek": self.translate_effort, "ark": ark_choice(), **model_choices(),
                                  **{service: kimi_choice(service) for service in KIMI_EFFORTS}}
        for box in self.translate_efforts.values():
            form.addRow("翻译推理强度", box)
        for provider in ("openai", "custom"):
            box = ChoiceBox()
            for value, title in TRANSLATE_EFFORTS[provider].items():
                box.addItem(title + (f" · {value}" if value else ""), value)
            box.setToolTip("按所选模型支持的 reasoning_effort 选择。服务默认不传参数，显式选项被拒绝时会报错。")
            self.translate_efforts[provider] = box
            form.addRow("翻译推理强度", box)
        key_hint = QLabel("沿用总结页的 API Key 和接口地址。翻译推理强度单独保存，适用于双语 PDF 和翻译编辑 API。"
                          "Kimi K3.2 Flash 翻译默认低，双语 PDF 需启用 BabelDocWorker 2.10.1 或更高版本。")
        key_hint.setObjectName("muted")
        key_hint.setWordWrap(True)
        form.addRow(key_hint)
        engine_hint = QLabel()
        engine_hint.setObjectName("muted")
        engine_hint.setWordWrap(True)
        form.addRow(engine_hint)
        member_hint = QLabel("Kimi Code 使用会员密钥。手动批量提交后逐篇翻译，下方请求数控制单篇内部并发。"
                             "会员额度和并发限制由 Kimi 决定，限额后不会改用付费接口。")
        member_hint.setObjectName("muted")
        member_hint.setWordWrap(True)
        form.addRow(member_hint)
        self.translate_qps = NumberBox()
        self.translate_qps.setRange(1, 32)
        self.translate_qps.setSuffix(" 个")
        self.translate_qps.setMaximumWidth(220)
        self.translate_qps.setToolTip("同时发给大模型的翻译请求数；越大越快，服务商限流（HTTP 429）时调小")
        form.addRow("同时翻译的请求数", self.translate_qps)
        self.translate_context = Switch("参考相邻正文并精简提示词（需翻译引擎 2.10.2 或更高版本）")
        self.translate_context.setToolTip("双语 PDF 的 API 翻译会按阅读顺序附带前后各至多两段原文摘录。"
                                          "位置不确定时不附加。关闭后沿用原翻译提示词。")
        form.addRow(self.translate_context)
        agent_hint = QLabel("翻译和总结可以选不同的模型。翻译逐批调用，输入量可能远超原文，建议先试一篇。")
        agent_hint.setObjectName("muted")
        agent_hint.setWordWrap(True)
        form.addRow(agent_hint)
        def update_mode():
            local = bool(self.translate_agent.currentData())
            form.setRowVisible(self.translate_models, local)
            provider = self.translate_provider.currentData() or self.llm_provider.currentData()
            model = self.translate_model.currentText().strip() if self.translate_provider.currentData() else ""
            if not model:
                model = (self.llm_model.currentText() if provider == self.llm_provider.currentData()
                         else self.config.data["llm_models"].get(provider, ""))
            active = translation_effort_key(provider, model)
            engines = {"ark": ("方舟", "2.10.4"), "qianwen": ("千问北京区", "2.10.5"),
                       "siliconflow": ("硅基流动", "2.10.5")}
            form.setRowVisible(engine_hint, not local and provider in engines)
            if provider in engines:
                name, version = engines[provider]
                engine_hint.setText(f"{name}双语 PDF 需要 BabelDocWorker {version} 或更高版本。"
                                    "可在“关于与更新”中启用随包引擎。")
            form.setRowVisible(member_hint, not local and active == "kimi_code")
            for key, box in self.translate_efforts.items():
                form.setRowVisible(box, not local and active == key)
            self.translate_model.setEnabled(bool(self.translate_provider.currentData()))
            for control in (model_row, key_hint, self.translate_qps, self.translate_context):
                form.setRowVisible(control, not local)
            form.setRowVisible(agent_hint, local)
        self.translate_agent.currentIndexChanged.connect(update_mode)
        self.translate_provider.currentIndexChanged.connect(update_mode)
        self.translate_model.currentTextChanged.connect(update_mode)
        self.llm_model.currentTextChanged.connect(update_mode)
        self.llm_provider.currentIndexChanged.connect(update_mode)
        update_mode()
        self.translate_font = ChoiceBox()
        self.translate_font.addItem("宋体风格：思源宋体，接近论文原文的 Times 字体（推荐）", "serif")
        self.translate_font.addItem("黑体风格：思源黑体，与 Doc2X 的效果相近", "sans-serif")
        form.addRow("中文字体", self.translate_font)
        self.translate_rich_text = Switch("保留段内粗体、斜体等样式（样式密集时可能漏译，公式始终保留占位符）")
        form.addRow(self.translate_rich_text)
        self.translate_refs = ChoiceBox()
        self.translate_refs.addItem("翻译参考文献（与 Doc2X 相同，人名、期刊缩写、DOI 保持原样）", "translate")
        self.translate_refs.addItem("参考文献保留原文", "keep")
        form.addRow("参考文献", self.translate_refs)
        self.translate_terms = Switch("翻译前分批提取专业术语，全文统一译法（会额外消耗 tokens）")
        form.addRow(self.translate_terms)
        self.translate_mono = Switch("同时生成只有译文的 PDF（译文_作者_论文名称.pdf，也加入论文条目）")
        form.addRow(self.translate_mono)
        self.translate_tables = Switch("翻译简单表格的文字单元格，保留数值、公式及复杂表格")
        form.addRow(self.translate_tables)
        glossary = QPushButton("编辑术语表…")
        glossary.clicked.connect(self.edit_glossary)
        glossary_row = QHBoxLayout()
        glossary_row.addWidget(glossary)
        glossary_row.addWidget(QLabel("支持搜索与 CSV 导入导出，保存后对新翻译和重译生效"))
        glossary_row.addStretch()
        form.addRow("术语表", glossary_row)
        check = QPushButton("检查翻译引擎")
        check.setToolTip("检查当前引擎的 PDF 版面模型和中文字体。2.10.1 内置飞桨 PP-DocLayoutV4。")
        check.clicked.connect(self.check_translator)
        self.translate_engine_label = QLabel("找到翻译引擎" if engine_command() else NO_ENGINE)
        self.translate_engine_label.setWordWrap(True)
        self.translate_engine_label.setObjectName("muted")
        engine_row = QHBoxLayout()
        self.download_engine_button = QPushButton("安装或更新引擎")
        self.download_engine_button.setToolTip("优先使用随包引擎，独立更新与回退见关于与更新")
        self.download_engine_button.clicked.connect(self.install_engine)
        engine_row.addWidget(self.download_engine_button)
        engine_row.addWidget(check)
        engine_row.addWidget(self.translate_engine_label, 1)
        form.addRow("翻译引擎", engine_row)
        hint = QLabel("勾选论文后点“双语 PDF”。BabelDOC 在本机识别版面，将段落文字交给所选模型翻译，可能消耗额度。"
                      "结果为 双语_作者_论文名称.pdf，每页左边译文、右边原文。请对照原文核查公式和图表标签。"
                      "扫描版 PDF 请用「翻译编辑与导出 → 解析原文 → 扫描件识别」。")
        hint.setWordWrap(True)
        hint.setObjectName("muted")
        form.addRow(hint)
        return group

    def _translate_provider_changed(self, *_):
        provider = self.translate_provider.currentData() or self.llm_provider.currentData()
        self.translate_model.clear()
        self.translate_model.addItems(self._model_list(provider))
        self.translate_model.setCurrentText("")

    def edit_glossary(self):
        from .studio_ui import Glossary
        Glossary(self.config.home / GLOSSARY,self).exec()

    def check_translator(self):
        if not engine_command():
            self.offer_engine_download()
            return
        self.translate_engine_label.setText("正在检查版面模型和字体，首次准备资源可能需要几分钟…")
        self.translator.command("check")

    def offer_engine_download(self):
        if engine_command() or (self._engine_installer and self._engine_installer.is_alive()):
            return
        if self.config.data["check_engine_updates"] and self.config.data["auto_install_engine"]:
            self.updates.auto_engine()
            return
        answer = QMessageBox.question(self, "启用翻译引擎", "保留排版翻译需要 BabelDocWorker。\n"
            "现在校验并启用随包引擎吗？也可以稍后在「关于与更新」中安装。\n"
            "引擎 2.10.1 内置飞桨 PP-DocLayoutV4，首次使用仍需准备字体和字符映射。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes)
        if answer == QMessageBox.StandardButton.Yes:
            self.install_engine()

    def reuse_engine(self):
        selected, _ = QFileDialog.getOpenFileName(self, "选择已知版本的引擎资源包", "", "BabelDocWorker (*.zip)")
        if selected:
            archive = Path(selected)
            if archive.name == "BabelDocWorker-2.8.4-Windows-x64.zip":
                if QMessageBox.question(self, "旧版引擎", "此旧版缺少新版 PDF 安全修复。仍使用旧版？",
                                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                        QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                    return
                pkg = engine_updates.Package(resources.LEGACY_VERSION, "0.6.4", resources.LEGACY_SHA256,
                                             archive.stat().st_size, local=archive)
            elif archive.name == resources.WORKER_ARCHIVE:
                pkg = engine_updates.bundled(archive.parent)
            else:
                QMessageBox.warning(self, "无法校验", "请选择随包或已知旧版 ZIP。其他新版请通过检查引擎获取。")
                return
            self.install_engine(package=pkg)

    def install_engine(self, *, package=None, rollback=False, automatic=False):
        if self._engine_installer and self._engine_installer.is_alive():
            return
        if os.environ.get("MINERU_ZOTERO_TRANSLATOR"):
            self.translate_engine_label.setText("已配置外部引擎，跳过自动管理。")
            return
        def busy():
            if self.translator.process or not self.translator.commands.empty():
                return True
            return self.store.has_pending_tasks("translations")
        if busy():
            self.statusBar().showMessage("请等待翻译任务完成后再切换引擎。", 10000)
            return
        pkg = package or self.updates.candidate
        if not rollback and not pkg.size:
            self.updates.check_engine(True)
            self.statusBar().showMessage("请在「关于与更新」中检查版本或导入资源包。", 10000)
            return
        self._engine_install_cancel.clear()
        self.updates.engine_controls(True)
        self.download_engine_button.setEnabled(False)
        self.handle_event("engine_download", {"text": "正在检查引擎文件…", "percent": None})

        def run():
            try:
                def progress(data):
                    self.events.event.emit("engine_download", data)
                if rollback:
                    engine_updates.rollback(self.config.home, self._engine_install_cancel, busy)
                else:
                    engine_updates.install(self.config.home, pkg, self._engine_install_cancel, progress, busy=busy)
                version = engine_updates.current(self.config.home)
                self.events.event.emit("engine_download_done", {"ok": True, "automatic": automatic,
                    "text": f"已切换至 BabelDocWorker {version}。首次使用可能需要下载字体等资源。"})
            except Exception as error:
                self.events.event.emit("engine_download_done", {"ok": False, "automatic": automatic,
                    "text": f"引擎切换未完成：{str(error)[:160]}"})

        self._engine_installer = threading.Thread(target=run, name="translation-engine-installer", daemon=True)
        self._engine_installer.start()

    def _member_batch(self, rows, task):
        if len(rows) < 2:
            return rows
        n, ok = QInputDialog.getInt(self, f"Kimi Code · 批量{task}",
            f"共选中 {len(rows)} 篇可处理论文。本次按列表顺序处理前几篇？其余论文保留勾选。",
            len(rows), 1, len(rows))
        return rows[:n] if ok else []

    def generate_translations(self, checked=False, *, preview=None):
        if preview is None and not self.checked_rows() and self.selected_collections():
            self._request_review("translation")
            return
        if self._engine_installer and self._engine_installer.is_alive():
            self.statusBar().showMessage("正在切换翻译引擎，请稍候。", 10000)
            return
        rows = [r for r in ([preview] if preview else self.checked_rows()) if r.get("original_pdf") and not r.get("translations")
                and r.get("translation_status", "未翻译") == "未翻译"]
        if not rows:
            QMessageBox.information(self, "生成双语 PDF", "请先在列表前面的方框中勾选有原文 PDF、还没有双语 PDF 的论文。")
            return
        if not self.save_settings():
            return
        provider, model, _ = translation_model(self.config.data)
        if not self.translate_agent.currentData() and provider != "ollama" and not self.config.llm_keys.get(provider):
            self.tabs.setCurrentWidget(self.settings_page)
            self.settings_message.setText(f"请先在“AI 论文总结”中选择 {PROVIDERS[provider][0]} 填写 API Key 并测试连接"
                                          "（翻译使用该服务商的 Key 和接口地址）。")
            return
        if not engine_command():
            QMessageBox.warning(self, "生成双语 PDF", NO_ENGINE)
            return
        if effort_requires_upgrade(engine_command(), self.config.data):
            QMessageBox.warning(self, "生成双语 PDF", effort_upgrade_message(self.config.data))
            return
        if not preview and 0 < self.engine.bridge_info.get("protocol", 0) < BRIDGE_TRANSLATION_PROTOCOL:
            self.offer_plugin_update(self.engine.bridge_info.get("version") or "旧", "把双语 PDF 加入论文条目", "2.3",
                                     PLUGIN_FOR_TRANSLATION)
        member = not self.translate_agent.currentData() and kimi_flash(provider, model) == "kimi_code"
        if member:
            rows = self._member_batch(rows, "翻译")
            if not rows:
                return
        pages = 0
        for row in rows:
            path = file_url_to_path(row.get("pdf_href", ""))
            pages += (page_count(path) or 0) if path and path.is_file() else 0
        action = "（每页左边译文、右边原文），作为附件加入论文条目。"
        if preview:
            if not pages:
                QMessageBox.warning(self, "指定页翻译", "无法读取原文页数，请确认 PDF 已下载到本机且无打开密码。")
                return
            value, accepted = QInputDialog.getText(self, "指定页翻译",
                f"{preview['pdf_name']}（{pages or '未知'} 页）\n输入 PDF 页码，如 1,3-5。仅导出所选页，按原顺序排列。")
            if not accepted:
                return
            try:
                chosen = selected_pages(value, pages)
            except ServiceError as error:
                QMessageBox.warning(self, "指定页翻译", str(error))
                return
            pages = len(chosen)
            action = f"。仅翻译第 {value} 页，保存到 {self.config.data['output_root']}，不挂载为全文。"
        names = "\n".join(f"{r.get('pdf_name','')}  {r.get('pdf_key','')}" for r in rows[:6])
        answer = QMessageBox.question(self, "生成双语 PDF",
            f"将用 {translation_display(self.config.data)} 把 {len(rows)} 篇论文（约 {pages} 页）翻译为保留排版的双语对照 PDF"
            + action + "\n" + names + (" 等" if len(rows) > 6 else "") + "\n\n"
            + (self._agent_notice("translate", include_name=False) if self.translate_agent.currentData() else
               f"使用会员额度，逐篇翻译，每篇最多并发 {self.translate_qps.value()} 个请求。仅发送段落文字。" if member else
               f"粗略估计每页约 {TOKENS_PER_PAGE} tokens，共约 {pages * TOKENS_PER_PAGE / 10000:.1f} 万 tokens，费用按服务商计费；"
               "版面识别和排版在本机完成，只有段落文字发给大模型。") + "确定开始吗？")
        if answer == QMessageBox.StandardButton.Yes:
            if preview:
                self.translator.command("pages", [(preview["key"], preview["title"], preview["pdf_key"], value)])
            else:
                self.translator.command("enqueue", [(r["key"], r["title"]) for r in rows],
                                        sources={r["key"]: r["pdf_key"] for r in rows})

    def _stash_llm(self):
        provider = self._llm_current
        if not provider:
            return
        base = self.llm_base.text().strip()
        self.config.data["llm_bases"][provider] = "" if base == PROVIDERS[provider][2] else base
        self.config.data["llm_models"][provider] = self.llm_model.currentText().strip()
        self.config.llm_keys[provider] = self.llm_key.text().strip()

    def _show_llm(self, provider):
        self._llm_current = provider
        label, _protocol, base, _models = PROVIDERS[provider]
        models = self._model_list(provider)
        self.llm_base.setText(self.config.data["llm_bases"].get(provider) or base)
        self.llm_model.clear()
        self.llm_model.addItems(models)
        self.llm_model.setCurrentText(self.config.data["llm_models"].get(provider) or (models[0] if models else ""))
        self.llm_key.setText(self.config.llm_keys.get(provider, ""))
        self.llm_key.setPlaceholderText("本机 Ollama 无需 Key" if provider == "ollama" else f"填写你自己的 {label} API Key")

    def _provider_changed(self, *_):
        self._stash_llm()
        self._show_llm(self.llm_provider.currentData())

    def test_llm(self):
        if self.save_settings():
            self.settings_message.setText("正在测试大模型连接…")
            self.summarizer.command("probe")

    def _agent_notice(self, task, *, include_name=True):
        key = getattr(self, task + "_agent").currentData()
        if not key:
            return ""
        profile = self.agent_panel.profile(key, task)
        name = f"\n{profile.display}" if include_name else ""
        cost = "翻译逐批调用，输入量可能远超原文。" if task == "translate" else ""
        if task == "summary":
            cost = "每篇生成中英文两份全文总结。"
            if key == "codex" and self.summary_vision.isChecked():
                cost += "会提供所选插图或 PDF 页面。"
        sessions = "翻译和总结使用独立会话。长文或大量图片可能分批处理。"
        return (f"{name}\n{profile.path}\n请确认程序可信。内容可能发往云端、消耗账号额度并保留会话。"
                f"{cost}\n{sessions}\n")

    def _index_estimate(self):
        from .index_plan import preflight,estimate_text
        md,_ = QFileDialog.getOpenFileName(self,"选择论文全文 Markdown","","Markdown (*.md *.markdown)")
        if not md:
            return
        mode = self.index_images.currentData() if self.summary_vision.isChecked() and self.summary_vision.isEnabled() else "off"
        pdf = None
        if mode!="off":
            pdf,_ = QFileDialog.getOpenFileName(self,"选择配套 PDF，取消则只检查 Markdown",str(Path(md).parent),"PDF (*.pdf)")
        try:
            info = preflight(md,pdf,mode=mode,limit=self.vision_max.value(),bilingual=True)
        except Exception as exc:
            QMessageBox.warning(self,"无法估算",str(exc))
            return
        plan = info["plan"]
        pages = sum(x.startswith("P") for x in plan["selected"])
        note = (f"PDF {plan['pdf_total']} 页，计划发送 {pages} 页和 {len(plan['selected'])-pages} 张切图。"
                f"识别正文表格位置 {len(plan['table_lines'])} 处，未载入图片 {plan['unavailable']} 张。\n\n"
                +estimate_text(info["estimate"])+"\n\n仅供 DeepSeek Flash 参考，本次试算不会发送文件。")
        QMessageBox.information(self,"离线估算 · "+Path(md).name,note)

    def _summary_notice(self):
        if self.summary_agent.currentData():
            return self._agent_notice("summary")
        scope = dict(all="读取全部识别图表及补充切图", pages="逐页发送完整 PDF",
                     sample=f"每篇抽看至多 {self.vision_max.value() or 4} 页或插图")
        images = (scope[self.index_images.currentData()] if self.summary_vision.isChecked() else "只读文字")+"。"
        images += "全文分段或图表分批会增加调用。"
        if self.llm_provider.currentData()=="deepseek":
            images += "推理强度为"+self.summary_effort.currentText()+"。"
        elif self.llm_provider.currentData() == "ark":
            images += "总结推理强度为" + self.summary_ark.currentText() + "。"
        elif self.llm_provider.currentData() in ("qianwen", "siliconflow"):
            provider = self.llm_provider.currentData()
            model = self.llm_model.currentText().strip()
            info = qwen.profile(provider, model)
            if group := model_effort_key(provider, model):
                images += "总结思考模式为" + self.summary_modes[group].currentText() + "。"
            if self.summary_vision.isChecked() and ((info and not info.vision) or (
                    provider == "siliconflow" and model in siliconflow.TEXT_ONLY)):
                images += "该模型只支持文本，请先关闭看图。"
        elif service := kimi_flash(self.llm_provider.currentData(), self.llm_model.currentText()):
            images += "总结推理强度为" + self.summary_kimi[service].currentText() + "。"
            if service == "kimi_code":
                return f"最多同时阅读 {self.summary_concurrency.value()} 篇。{images}使用 Kimi Code 会员额度。"
        return f"最多同时阅读 {self.summary_concurrency.value()} 篇。{images}费用按服务商计费。"

    def generate_summaries(self):
        if not self.checked_rows() and self.selected_collections():
            self._request_review("summary")
            return
        busy = ("排队中", "等待中", "等待低价", "等待重试", "待更新插件", "添加到 Zotero")
        rows = [r for r in self.checked_rows()
                if r["markdowns"] and not r.get("standalone") and not r.get("summaries") and r.get("summary_status") not in busy
                and "summaries" not in r.get("failed_tasks", {})]
        if not rows:
            QMessageBox.information(self, "生成 AI 总结", "请先在列表前面的方框中勾选已有 Markdown、还没有 AI 总结的论文。")
            return
        provider = self.llm_provider.currentData()
        key = self.summary_agent.currentData()
        if not key and provider != "ollama" and not self.llm_key.text().strip():
            self.tabs.setCurrentWidget(self.settings_page)
            self.settings_message.setText("请先在“AI 论文总结”中填写大模型 API Key 并测试连接。")
            return
        name = self.agent_panel.profile(key, "summary").display if key else f"{PROVIDERS[provider][0]} · {self.llm_model.currentText()}"
        if not key and kimi_flash(provider, self.llm_model.currentText()) == "kimi_code":
            rows = self._member_batch(rows, "总结")
            if not rows:
                return
        answer = QMessageBox.question(self, "生成 AI 总结",
            f"将用 {name} 阅读 {len(rows)} 篇全文，每篇生成中文和英文各一份 Markdown 总结。\n\n"
            + (self._agent_notice("summary", include_name=False) if key else self._summary_notice()) + "确定开始吗？")
        if answer == QMessageBox.StandardButton.Yes and self.save_settings():
            self.summarizer.command("enqueue", [(r["key"], r["title"]) for r in rows])

    def stop_summaries(self):
        """Confirm what to stop, then stop it at once (the summary thread may still be waiting for the model)."""
        jobs = self.store.queued_summaries()
        reading = [jobs[k] for k in self.summarizer.progress() if k in jobs]
        queued = len(jobs) - len(reading)
        if not reading and not queued:
            QMessageBox.information(self, "停止 AI 总结", "当前没有排队或正在阅读的 AI 总结。")
            return
        choice = self._ask_stop(reading[0] if len(reading) == 1 else len(reading), queued)
        if choice:
            count = self.summarizer.cancel(current=choice == "all")
            parts = [f"已取消排队中的 {count} 篇 AI 总结"] if count else []
            if reading:
                parts.append(f"正在阅读的 {len(reading)} 篇" + ("已停止" if choice == "all" else "写完后结束"))
            self.statusBar().showMessage("，".join(parts), 20000)

    def _ask_stop(self, title: str | int, queued: int) -> str:
        active = f"《{title[:60]}》" if isinstance(title, str) else f"{title} 篇"
        lines = (["正在阅读 " + active] if title else []) + ([f"排队中 {queued} 篇"] if queued else [])
        notes = []
        if title and queued:
            notes.append("只取消排队时，正在阅读的论文会写完并加入 Zotero。")
        if title:
            notes.append("全部停止后不再调用模型。已发出的请求无法撤回，仍可能计费。")
        notes.append("已完成的总结不受影响。之后可勾选论文重新生成。")
        box = QMessageBox(QMessageBox.Icon.Question, "停止 AI 总结", "\n".join(lines), parent=self)
        box.setInformativeText("\n".join(notes))
        choices = []
        if queued:
            choices.append((box.addButton(f"只取消排队（{queued} 篇）" if title else f"取消排队（{queued} 篇）",
                                          QMessageBox.ButtonRole.AcceptRole), "queue"))
        if title:
            choices.append((box.addButton("全部停止", QMessageBox.ButtonRole.DestructiveRole), "all"))
        keep = box.addButton("不停止", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.setEscapeButton(keep)
        box.exec()
        return next((value for button, value in choices if box.clickedButton() == button), "")

    def _link(self, title, url):
        label = QLabel(f'<a href="{url}">{title}</a>')
        label.setProperty("linkMarkup", label.text())
        label.setOpenExternalLinks(True)
        return label

    def _toggle_theme(self):
        mode = "light" if QApplication.instance().property("paperSailTheme") == "dark" else "dark"
        self.theme.setCurrentIndex(self.theme.findData(mode))
        self.statusBar().showMessage("已切换为" + self.theme.currentText() + "。在设置中保存外观或恢复跟随系统。", 6000)

    def _theme_changed(self, scheme=None):
        app = QApplication.instance()
        mode = self.theme.currentData()
        if scheme is None:
            scheme = app.styleHints().colorScheme()
        dark = mode == "dark" or (mode == "system" and scheme == Qt.ColorScheme.Dark)
        apply_theme(app, dark)
        main, accent = color("ink"), color("action")
        self.theme_button.setProperty("glyph", "sun" if dark else "moon")
        target = "切换到浅色" if dark else "切换到深色"
        self.theme_button.setToolTip(target)
        self.theme_button.setAccessibleName(target)
        view = self.help_view
        pos = view.verticalScrollBar().value()
        view.document().setDefaultStyleSheet(
            f"h2 {{color:{main};font-size:24px}} h3 {{color:{main};margin-top:24px;font-size:17px}}"
            "li,p {line-height:165%;margin-bottom:5px}")
        view.setHtml(self.help_markup)
        view.verticalScrollBar().setValue(pos)
        for link in self.findChildren(QLabel):
            markup = link.property("linkMarkup")
            if markup:
                link.setText(markup.replace("<a ", f'<a style="color:{accent}" '))
        for btn in self.findChildren(QPushButton):
            glyph = btn.property("glyph")
            if glyph and btn.objectName() not in ("primary", "danger"):
                btn.setIcon(icon(glyph, accent if btn.objectName() == "scan" else None))
        self.table.viewport().update()

    def _load_settings(self):
        self._tree_populating = True
        d = self.config.data
        self.theme.setCurrentIndex(max(0, self.theme.findData(d["theme"])))
        self.theme.currentIndexChanged.connect(lambda _: self._theme_changed())
        QApplication.instance().styleHints().colorSchemeChanged.connect(self._theme_changed)
        self._theme_changed()
        self.token.setText(self.config.token)
        self.mineru_concurrency.setValue(mineru_limit(d.get("mineru_concurrency")))
        self.output.setText(d["output_root"])
        self.include_sub.setChecked(d["include_subcollections"])
        self.model.setCurrentIndex(max(0, self.model.findData(d["model"])))
        self.language.setCurrentIndex(max(0, self.language.findData(d["language"])))
        self.ocr.setChecked(d["ocr"])
        self.formula.setChecked(d["formula"])
        self.tables_flag.setChecked(d["table"])
        self.storage_mode.setCurrentIndex(max(0, self.storage_mode.findData(d["storage_mode"])))
        self.export_copy.setChecked(d["export_copy"])
        self.interval.setValue(d["interval"])
        self.port.setValue(d["zotero_port"])
        self.resume.setChecked(d["resume_switch"])
        self.llm_provider.setCurrentIndex(max(0, self.llm_provider.findData(d["llm_provider"])))
        self._show_llm(self.llm_provider.currentData())
        for task in ("summary","research"):
            control = getattr(self,task+"_effort")
            control.setCurrentIndex(max(0,control.findData(d[task+"_deepseek_effort"])))
            ark = getattr(self, task + "_ark")
            ark.setCurrentIndex(max(0, ark.findData(d[task + "_ark_effort"])))
            for group, box in getattr(self, task + "_modes").items():
                box.setCurrentIndex(max(0, box.findData(d[f"{task}_{group}_effort"])))
        for service, box in self.summary_kimi.items():
            value = d[f"summary_{service}_effort"]
            box.setCurrentIndex(box.findData(value if value in KIMI_EFFORTS[service] else "high"))
        self.part_tokens.setValue(d["summary_part_tokens"])
        self.summary_concurrency.setValue(summary_limit(d.get("summary_concurrency")))
        self.budget.setValue(d["summary_budget"])
        self.max_output.setValue(d["summary_max_output"])
        self.summary_auto.setChecked(d["summary_auto"])
        for switch in self.price_switches:
            switch.setChecked(d["deepseek_offpeak"])
        self._refresh_price()
        self.summary_vision.setChecked(d["summary_vision"])
        self.vision_max.setValue(d["summary_vision_max"])
        self.index_images.setCurrentIndex(max(0,self.index_images.findData(d["summary_index_images"])))
        self.index_fen.setValue(d["summary_index_fen"])
        self.vision_max.setEnabled(d["summary_vision"])
        self.translate_provider.setCurrentIndex(max(0, self.translate_provider.findData(d["translate_provider"])))
        self._translate_provider_changed()
        self.translate_model.setCurrentText(d["translate_model"])
        for provider, box in self.translate_efforts.items():
            box.setCurrentIndex(max(0, box.findData(d[f"translate_{provider}_effort"])))
        self.translate_rich_text.setChecked(d["translate_rich_text"])
        self.translate_qps.setValue(d["translate_qps"])
        self.translate_font.setCurrentIndex(max(0, self.translate_font.findData(d["translate_font"])))
        self.translate_refs.setCurrentIndex(1 if d["translate_keep_refs"] else 0)
        self.translate_terms.setChecked(d["translate_auto_terms"])
        self.translate_context.setChecked(d["translate_context"])
        self.translate_mono.setChecked(d["translate_mono"])
        self.translate_tables.setChecked(d.get("translate_tables", False))
        for task in ("summary", "translate"):
            combo = getattr(self, task + "_agent")
            combo.setCurrentIndex(combo.findData(d[task + "_agent"]))
        self.research_provider.setCurrentIndex(max(0, self.research_provider.findData(d["research_provider"])))
        self._research_provider_changed()
        self.research_model.setCurrentText(d["research_model"])
        self.research_interval.setValue(d["research_interval_days"])
        self.research_reread.setValue(d["research_reread"])
        self.research_html.setChecked(d["research_html"])
        self.tracking_enabled.setChecked(d["tracking_enabled"])
        self.tracking_interval.setValue(d["tracking_interval_days"])
        self.tracking_window.setValue(d["tracking_window_days"])
        self.tracking_budget.setValue(d["tracking_budget"])
        self.tracking_score.setValue(d["tracking_min_score"])
        self.s2_key.setText(self.config.scholar_keys.get("s2", ""))
        self.openalex_key.setText(self.config.scholar_keys.get("openalex", ""))
        self._show_research_switch()
        self._storage_mode_changed()
        self._tree_populating = False

    def _storage_mode_changed(self, *_):
        self.export_copy.setEnabled(self.storage_mode.currentData() == "import")

    # ------------------------------------------------------------------ actions
    def selected_collections(self):
        if self._checked_folders is not None:
            return list(self._checked_folders)
        selected = []

        def walk(item):
            if item.checkState(0) == Qt.CheckState.Checked:
                selected.append(item.data(0, Qt.ItemDataRole.UserRole))
            for n in range(item.childCount()):
                walk(item.child(n))
        for n in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(n))
        self._checked_folders = tuple(selected)
        return selected

    def _save_work_summary_auto(self, checked):
        previous = self.config.data["summary_auto"]
        self.config.data["summary_auto"] = checked
        try:
            self.config.save()
        except (ValueError, OSError, RuntimeError) as error:
            self.config.data["summary_auto"] = previous
            self.summary_auto.setChecked(previous)
            self.statusBar().showMessage(str(error), 15000)
            return
        self.engine.command("configure", (self.conversion_settings(), self.config.token))
        self.summarizer.command("configure", (self.config.data, self.config.llm_keys))

    def conversion_settings(self):
        provider = self.config.data["llm_provider"]
        agent = spec(self.config.data, "summary")
        ready = bool(agent.path) if agent else bool(self.config.llm_keys.get(provider)) or provider == "ollama"
        return dict(self.config.data, summary_ready=ready)

    def save_settings(self, *, feedback=False):
        try:
            output = Path(self.output.text().strip()).expanduser()
            if not output.is_absolute():
                raise ValueError("请选择绝对路径作为输出目录。")
            token = self.token.text().strip().removeprefix("Bearer ").strip()
            if any(ch.isspace() for ch in token):
                raise ValueError("Token 中不能包含空格或换行。")
            local = self.agent_panel.settings()
            for task in ("summary", "translate"):
                choice = getattr(self, task + "_agent").currentData()
                if choice is None:
                    raise ValueError("请选择有效的调用方式。")
                if choice:
                    try:
                        self.agent_panel.check_profile(self.agent_panel.profile(choice, task))
                    except ServiceError as exc:
                        raise ValueError(str(exc)) from exc
                local[task + "_agent"] = choice
            self.config.data.update(local)
            self.config.token = token
            self._stash_llm()
            if any(ch.isspace() for ch in self.llm_key.text().strip()):
                raise ValueError("大模型 API Key 中不能包含空格或换行。")
            self.config.data.update({
                "llm_provider": self.llm_provider.currentData(), "summary_depth": "bilingual",
                "summary_deepseek_effort": self.summary_effort.currentData(),
                "summary_ark_effort": self.summary_ark.currentData(),
                "research_ark_effort": self.research_ark.currentData(),
                **{f"{task}_{group}_effort": box.currentData() for task in ("summary", "research")
                   for group, box in getattr(self, task + "_modes").items()},
                **{f"summary_{key}_effort": box.currentData() for key, box in self.summary_kimi.items()},
                "research_deepseek_effort": self.research_effort.currentData(),
                "summary_part_tokens": self.part_tokens.value(),
                "summary_budget": self.budget.value(), "summary_max_output": self.max_output.value(),
                "summary_workflow": "bilingual", "summary_index_images": self.index_images.currentData(),
                "summary_index_fen": self.index_fen.value(),
                "summary_auto": self.summary_auto.isChecked(), "summary_note": False,
                "summary_concurrency": self.summary_concurrency.value(),
                "summary_vision": self.summary_vision.isChecked(),
                "summary_vision_max": self.vision_max.value()})
            self.config.data.update({
                "translate_provider": self.translate_provider.currentData(),
                **{f"translate_{key}_effort": box.currentData() for key, box in self.translate_efforts.items()},
                "translate_rich_text": self.translate_rich_text.isChecked(),
                "translate_model": self.translate_model.currentText().strip() if self.translate_provider.currentData() else "",
                "translate_qps": self.translate_qps.value(), "translate_font": self.translate_font.currentData(),
                "translate_keep_refs": self.translate_refs.currentData() == "keep",
                "translate_auto_terms": self.translate_terms.isChecked(), "translate_mono": self.translate_mono.isChecked(),
                "translate_context": self.translate_context.isChecked(),
                "translate_tables": self.translate_tables.isChecked()})
            self.config.data.update({
                "theme": self.theme.currentData(),
                "check_updates": self.updates.auto.isChecked(), "download_updates": self.updates.fetch.isChecked(),
                "check_engine_updates": self.updates.engine_auto.isChecked(),
                "auto_install_engine": self.updates.engine_apply.isChecked(),
                "output_root": str(output.resolve()),
                "collections": self.selected_collections() if self.tree.topLevelItemCount() else self.config.data["collections"],
                "include_subcollections": self.include_sub.isChecked(),
                "model": self.model.currentData(), "language": self.language.currentData(),
                "mineru_concurrency": self.mineru_concurrency.value(),
                "ocr": self.ocr.isChecked(), "formula": self.formula.isChecked(), "table": self.tables_flag.isChecked(),
                "storage_mode": self.storage_mode.currentData(), "export_copy": self.export_copy.isChecked(),
                "interval": self.interval.value(), "zotero_port": self.port.value(), "resume_switch": self.resume.isChecked()})
            for value in (self.s2_key.text().strip(), self.openalex_key.text().strip()):
                if any(ch.isspace() for ch in value):
                    raise ValueError("文献数据库 API Key 中不能包含空格或换行。")
            self.config.scholar_keys.update(s2=self.s2_key.text().strip(), openalex=self.openalex_key.text().strip())
            self.config.data.update({
                "research_roots": self.research_roots() if self.research_tree.topLevelItemCount() else self.config.data["research_roots"],
                "research_provider": self.research_provider.currentData(),
                "research_model": self.research_model.currentText().strip() if self.research_provider.currentData() else "",
                "research_interval_days": self.research_interval.value(), "research_reread": self.research_reread.value(),
                "research_html": self.research_html.isChecked(), "tracking_enabled": self.tracking_enabled.isChecked(),
                "tracking_interval_days": self.tracking_interval.value(), "tracking_window_days": self.tracking_window.value(),
                "tracking_budget": self.tracking_budget.value(), "tracking_min_score": self.tracking_score.value()})
            self.config.save()
            if hasattr(self, "engine"):
                self.engine.command("configure", (self.conversion_settings(), self.config.token))
            if hasattr(self, "summarizer"):
                self.summarizer.command("configure", (self.config.data, self.config.llm_keys))
            if hasattr(self, "researcher"):
                self.researcher.command("configure", (self.config.data, self.config.llm_keys, self.config.scholar_keys))
            if hasattr(self, "translator"):
                self.translator.command("configure", (self.config.data, self.config.llm_keys))
            if feedback:
                self.settings_message.setText("设置已保存；MinerU Token 和大模型 API Key 已加密保存。")
            return True
        except (ValueError, OSError, RuntimeError) as error:
            self.settings_message.setText(str(error))
            self.statusBar().showMessage(str(error), 15000)
            return False

    def selection_changed(self, *_):
        self._checked_folders = None
        if not self._tree_populating and hasattr(self, "engine"):
            self._prompt_pending = False
            self._review = None
            # The current preview may stay unchanged when another folder is checked.
            self._selection_count()
            self.selection_timer.start()
            self._show_collection()

    def browse_collection(self, item, *_):
        if QApplication.mouseButtons() & Qt.MouseButton.RightButton:
            return
        self._prompt_pending = False
        key = item.data(0, Qt.ItemDataRole.UserRole)
        retry = self._browse_key == key and not self._preview_busy
        self._browse_key = key
        self._show_collection(refresh=retry)

    def show_batch(self):
        self._browse_key = None
        self.tree.setCurrentItem(None)
        self._show_collection()
        if self.selection_timer.isActive():
            self.scan()

    def _show_collection(self, *, scanned=False, refresh=False):
        """Project the latest scan onto the active category, independent of batch checkboxes."""
        selected = self.selected_collections()
        self.batch_button.setText(f"查看已勾选（{len(selected)}）")
        include = self.include_sub.isChecked()
        batch = ZoteroClient.scope_keys(selected, include, self._collections)
        key = self._browse_key
        title = self._folder_nodes[key].data(0, Qt.ItemDataRole.AccessibleTextRole) if key else "文献列表"
        self.list_title.setText(title)
        self.list_title.setToolTip(title)
        keys = ZoteroClient.scope_keys([key], include, self._collections) if key else batch
        scanned_scope = "__all__" in self._batch_scope or keys <= self._batch_scope
        in_batch = "__all__" in batch or keys <= batch
        if key and not (scanned_scope and in_batch):
            scope = (key, frozenset(keys), self.config.data["zotero_port"])
            if refresh or not self._preview_token or self._preview_token[0] != scope:
                self._read_preview(scope, force=refresh)
            return

        self._stop_preview()
        if not scanned_scope:
            self._loading_collection()
            return
        view_key = frozenset(keys)
        if view_key not in self._batch_views:
            rows = self._batch_rows
            if keys != self._batch_scope and "__all__" not in keys:
                rows = [r for r in rows if not keys.isdisjoint(r["collection_keys"])]
            self._batch_views[view_key] = (rows, self._counts(rows), self.paper_model.column_flags(rows))
            if len(self._batch_views) > 8:
                self._batch_views.popitem(last=False)
        rows, summary, flags = self._batch_views[view_key]
        self._batch_views.move_to_end(view_key)
        self.populate_rows({"rows": rows, "summary": summary, "flags": flags,
                            "scanned": scanned and key is None and batch == self._batch_scope})

    def _loading_collection(self):
        self.populate_rows({"rows": []})
        self.table.empty_title.setText("正在读取论文…")
        self.table.empty_hint.setText("")

    def _refresh_preview(self):
        if self._preview_token and not self._preview_busy and self.isVisible() and self.table.isVisible():
            self._read_preview(self._preview_token[0], background=True)

    def _stop_preview(self):
        self._preview_watch.stop()
        if self._preview_token:
            self._preview_token[1].set()
        self._preview_pool.clear()
        self._preview_token = None
        self._preview_busy = False

    def _read_preview(self, scope, *, force=False, background=False):
        self._stop_preview()
        cancel = threading.Event()
        token = self._preview_token = (scope, cancel)
        self._preview_busy = True
        cached, previous, summary = self._preview_cache.get(scope, (None, None, None))
        if cached is not None:
            self._preview_cache.move_to_end(scope)
            if not background:
                self.populate_rows({"rows": cached, "summary": summary})
                self.selected_label.setText("仅浏览 · 刷新中")
        else:
            self._loading_collection()
        key, keys, port = scope
        if cached is None and self._library_titles and not force:
            source, titles = self._library_titles
            if source == port and key != "__all__":
                subset = [p for p in titles if not keys.isdisjoint(p["collection_keys"])]
                if subset:
                    self.handle_event("preview_titles", (token, subset, True))
        include, collections = self.include_sub.isChecked(), self._collections
        counts = {c["key"]: c.get("meta", {}).get("numItems") for c in collections}
        large = key == "__all__" or sum(counts.get(k) or 0 for k in keys) >= 12 or len(cached or ()) >= 12
        unknown = counts.get(key) is None
        engine = self.engine
        pairing = self.config.pairing["token"]
        emit = self.events.event.emit

        def read():
            fetched = time.time()
            try:
                client = ZoteroClient(port, pairing)
                with client.session:
                    marker = None
                    first = []
                    if cached is None and (large or unknown):
                        first = client.first_titles(key, collections)
                        if (large or len(first) == 40) and first and not cancel.is_set():
                            emit("preview_titles", (token, first))
                    status = {}
                    if large or len(first) == 40 or previous:
                        if cancel.is_set():
                            return
                        try:
                            status = client.bridge("status")
                        except ServiceError:
                            status = {}
                        if status.get("boot") and "revision" in status:
                            marker = (status["boot"], status["revision"], engine.store.change_count())
                        if not force and marker is not None and previous == marker:
                            emit("preview", (token, marker, cached, ""))
                            return
                    if cancel.is_set():
                        return
                    if status.get("catalog"):
                        papers = client.catalog(keys, collections)
                    else:
                        # Old bridges serialize all file metadata in one slow API call.
                        # Show every title first; a quick second click cancels before
                        # the expensive request reaches Zotero's single event loop.
                        if large and cached is None and (len(first) == 40 or len(keys) > 1 or
                                                         key == "__all__" or (counts.get(key) or 0) > 40):
                            titles = client.titles(keys, collections, cancel)
                            if titles and not cancel.is_set():
                                first = titles
                                emit("preview_titles", (token, titles, True))
                        if large and cancel.wait(.15):
                            return
                        papers = client.papers([key], include, collections)
                    if cancel.is_set():
                        return
                    if (first or cached) and papers:
                        order = {p["key"]: i for i, p in enumerate(first or cached)}
                        papers.sort(key=lambda p: order.get(p["key"], len(order)))
                    rows = engine.preview_rows(papers, fetched)
                    if cached:
                        old = {p["key"]: p for p in cached}
                        rows = [old[p["key"]] if p == old.get(p["key"]) else p for p in rows]
            except Exception as error:
                if not cancel.is_set():
                    emit("preview", (token, None, [], str(error)))
            else:
                if not cancel.is_set():
                    emit("preview", (token, marker, rows, ""))

        self._preview_pool.start(read)

    def scan(self, *_, prompt=False):
        self.selection_timer.stop()
        if prompt and self.selected_collections():
            self._request_review("markdown")
            if self._preview_token:
                self._show_collection(refresh=True)
            return
        if self.save_settings():
            self.engine.command("scan")
            if prompt and self._preview_token:
                self._show_collection(refresh=True)

    def _request_review(self, kind):
        self.selection_timer.stop()
        self._prompt_pending = False
        if self._review is not None or not self.save_settings():
            return
        self._review = (kind, frozenset(self.selected_collections()), self.include_sub.isChecked(), self.port.value())
        self._selection_count()
        self.engine.command("review", self._review)

    def _review_ready(self, request, rows, error=""):
        # Only the response to this click can authorize a prompt. A background
        # publish, an old scan, or a right-hand preview cannot satisfy it.
        if self._review is not request:
            return
        self._review = None
        self._selection_count()
        if self._force_quit:
            return
        if error:
            QMessageBox.warning(self, "扫描未完成", error + "\n未启动新任务。")
            return
        kind, selected, include, port = request
        if (selected, include, port) != (set(self.selected_collections()), self.include_sub.isChecked(), self.port.value()):
            self.statusBar().showMessage("扫描范围已更改，请重新扫描。", 15000)
            return
        scope = "我的文库" if "__all__" in selected else "、".join(
            self._folder_nodes[k].data(0, Qt.ItemDataRole.AccessibleTextRole) for k in self.selected_collections())
        if "__all__" not in selected:
            scope += "（包含子分类）" if include else "（仅所选分类）"
        papers = [r for r in rows if kind == "markdown" or not r.get("standalone")]
        missing = missing_items(kind, papers, watching=self._watching, has_token=bool(self.config.token))
        self._confirm_review(kind, scope, len(papers), missing)

    def _conversion_summary_notice(self):
        if not self.summary_auto.isChecked():
            return ""
        return " 本批论文转换完成后将自动发送正文并生成中英文总结。" + self._summary_notice()

    def _start_conversion(self, keys, *, review=False):
        # Membership uses the existing explicitly confirmed convert-then-summarise flow.
        # Startup recovery and background scans never enter this user action.
        settings = self.config.data
        member_batch = settings["summary_auto"] and membership_summary(settings)
        if review or member_batch:
            self.engine.command("start_review", (keys, member_batch))
        else:
            self.engine.command("start", keys)

    def _confirm_review(self, kind, scope, total, missing):
        if self.smoke:
            return
        if not missing:
            text = f"已检查 {total} 项，均有{OUTPUT[kind]}。" if total else "所选范围内没有适用的条目。"
            QMessageBox.information(self, "扫描完成", text)
            return
        settings = self.config.data
        problem = ""
        member = False
        if kind == "markdown":
            detail = "是否立即将原文 PDF 上传至 MinerU 并转换为 Markdown？将使用 MinerU 额度。"
            detail += self._conversion_summary_notice()
            member = settings["summary_auto"] and membership_summary(settings)
        else:
            if kind == "translation":
                provider, model, _ = translation_model(settings)
                detail = "是否立即保留排版翻译并添加双语 PDF（左边译文、右边原文）？段落文字将发送给模型。"
                if not settings.get("translate_agent"):
                    detail += f"每页约 {TOKENS_PER_PAGE} tokens。"
                if self._engine_installer and self._engine_installer.is_alive():
                    problem = "正在切换翻译引擎，请稍后再试。"
                elif not engine_command():
                    problem = "请先在设置中安装 BabelDocWorker 翻译引擎。"
                elif effort_requires_upgrade(engine_command(), settings):
                    problem = effort_upgrade_message(settings)
                elif self.engine.bridge_info.get("protocol", 0) < BRIDGE_TRANSLATION_PROTOCOL:
                    problem = "请先在设置中更新 Zotero 桥接插件。"
            else:
                provider = settings["llm_provider"]
                model = settings["llm_models"].get(provider, "")
                detail = "是否发送全文并为每篇论文添加中文、英文各一份 Markdown 总结附件？"
                if not self.engine.bridge_info.get("summary_pair"):
                    problem = "需在设置中安装或更新 Zotero 桥接插件至 2.5.0 或更高版本。"
            notice = self._agent_notice("translate" if kind == "translation" else "summary")
            member = not notice and kimi_flash(provider, model) == "kimi_code"
            model_label = translation_display(settings) if kind == "translation" else f"{PROVIDERS[provider][0]} · {model}"
            detail += notice or (f" 使用 {model_label}。" +
                                 (self._summary_notice() if kind == "summary" else
                                  "逐篇翻译，使用会员额度。" if member else "费用按服务商计费。"))
            if not notice and provider != "ollama" and not self.config.llm_keys.get(provider):
                problem = f"请先在设置中填写 {PROVIDERS[provider][0]} 的 API Key。"
        if not self.engine.bridge_info:
            problem = "请先在设置中连接 Zotero 桥接插件。"
        dialog = ReviewDialog(self, kind, scope, total, missing, detail, problem, member=member)
        try:
            if not dialog.exec() or problem or self._force_quit:
                return
            if kind == "markdown":
                if dialog.direct:
                    self._start_conversion([r["key"] for r in dialog.direct], review=True)
            else:
                if dialog.direct:
                    worker = self.summarizer if kind == "summary" else self.translator
                    options = {"sources": {r["key"]: r["pdf_key"] for r in dialog.direct}} if kind == "translation" else {}
                    worker.command("enqueue", [(r["key"], r["title"]) for r in dialog.direct], **options)
                if dialog.first:
                    self.engine.command("start_review", ([r["key"] for r in dialog.first], True))
        finally:
            dialog.deleteLater()

    def _toggle_column(self, column, visible):
        self.table.setColumnHidden(column, not visible)
        header = self.table.header()
        extra = any(not self.table.isColumnHidden(col) for col in (2, 3, 4, 5, 9))
        mode = QHeaderView.ResizeMode.Interactive if extra else QHeaderView.ResizeMode.Stretch
        if header.sectionResizeMode(1) != mode:
            header.setSectionResizeMode(1, mode)
            if extra:
                self.table.setColumnWidth(1, max(250, self.table.columnWidth(1)))

    def offer_conversion(self):
        """After the user returns to a collection, ask whether to convert papers that still have no Markdown."""
        if self._browse_key is not None or self._watching or self.smoke or not self.config.token:
            return
        papers = [r for r in self.paper_model.rows if r["pdf_key"] and not r["markdowns"]
                  and r["status"] in ("未勾选", "已勾选")]
        if not papers:
            return
        names = "\n".join(f"· {r['title'][:60]}  {r['pdf_name']}" for r in papers[:8])
        if len(papers) > 8:
            names += f"\n…… 等共 {len(papers)} 篇，可展开详细信息核对全部文件。"
        if notice := self._conversion_summary_notice():
            names += "\n" + notice
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("发现新增或未转换的论文 PDF")
        if len(papers) > 8:
            box.setDetailedText("\n".join(r["pdf_name"] for r in papers))
        box.setText(f"当前列表中有 {len(papers)} 篇论文的 PDF 还没有转换为 Markdown。")
        box.setInformativeText(names + "\n\n是否勾选这些论文并开启转换？全部转换完成后开关会自动关闭。")
        confirm = box.addButton("确认开启转换（推荐）", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("暂不转换", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(confirm)
        box.exec()
        if box.clickedButton() is confirm and self.save_settings():
            keys = [r["key"] for r in papers]
            for row in papers:
                row["selected"] = True
            self.engine.command("choice", (keys, True))
            self._start_conversion(keys)

    def retry_selected(self):
        rows = self.checked_rows()
        tasks = [(table, label, [r for r in rows if table in r.get("failed_tasks", {})])
                 for table, label in (("jobs", "转换"), ("summaries", "AI 总结"), ("translations", "翻译"))]
        if not any(group for _, _, group in tasks):
            QMessageBox.information(self, "重试失败", "请先在当前分类勾选要恢复的失败论文。")
            return
        if not self.save_settings():
            return
        for table, label, group in tasks:
            if not group:
                continue
            stages = {"queued": "重新上传 PDF" if table == "jobs" else "重新调用模型",
                      "upload": "继续上传", "parsing": "查询解析", "download": "下载", "build": "生成正文",
                      "attach": "添加附件", "export": "补写副本或索引"}
            details = "\n".join(f"• {r['title']}（{stages[r['failed_tasks'][table]]}）" for r in group)
            target = ("MinerU" if table == "jobs" else
                      self.config.data.get("translate_provider") or self.config.data["llm_provider"]
                      if table == "translations" else self.config.data["llm_provider"])
            if table != "jobs":
                target = self._agent_notice("translate" if table == "translations" else "summary") or target
            text = f"恢复勾选的 {len(group)} 个{label}任务？服务商 {target}。上传或调用模型可能再次计费。\n\n{details}"
            if QMessageBox.question(self, "重试失败", text) == QMessageBox.StandardButton.Yes:
                self.engine.command("retry", (table, [r["key"] for r in group]))

    def toggle_switch(self):
        if self._watching:
            self.engine.command("pause")
            self.statusBar().showMessage("正在关闭转换开关，当前网络请求结束后生效。", 20000)
            return
        if not self.token.text().strip():
            self.tabs.setCurrentWidget(self.settings_page)
            self.settings_message.setText("请先填写 MinerU API Token 并保存。")
            return
        rows = self.checked_rows()
        pending = [r for r in rows if r.get("conversion_stage") in ACTIVE or
                   (not r["markdowns"] and r.get("pdf_key") and r.get("conversion_stage") != "failed")]
        if not pending and not self.smoke:
            QMessageBox.information(self, "开始转换", "请先勾选有原文 PDF 的论文。失败任务请使用“重试失败”。")
            return
        if pending and not self.smoke:
            uploads = sum(r.get("conversion_stage") not in ACTIVE or r.get("conversion_stage") == "queued" for r in pending)
            names = "\n".join("• " + (r["pdf_name"] or r["title"]) for r in pending[:10])
            auto = self._conversion_summary_notice()
            answer = QMessageBox.question(self, "开始转换",
                f"待提交 {uploads} 篇，继续原阶段 {len(pending)-uploads} 篇。上传会使用 MinerU 额度。{auto}\n"
                f"{names}\n确定开始吗？")
            if answer != QMessageBox.StandardButton.Yes:
                return
        if self.save_settings():
            self._start_conversion([r["key"] for r in pending])

    def _open_mineru_settings(self):
        self.restore()
        self.tabs.setCurrentWidget(self.settings_page)
        self.token.setFocus()
        self.token.selectAll()

    def _mineru_notice(self, code, message):
        expired = code == "A0211"
        title = "MinerU API Token 已过期" if expired else "MinerU 认证未通过"
        self.token_state.setText(message)
        self.mineru_warning.setText(title + " · 打开设置")
        self.mineru_warning.show()
        if not self.isVisible() and self.tray.isVisible():
            self.tray.showMessage(title, message)
        box = QMessageBox(QMessageBox.Icon.Warning, title,
                          message + "\n\n已暂停提交并保留任务进度。请使用原账号的有效 Token，保存设置后继续原任务。",
                          parent=self)
        official = box.addButton("前往官网获取 Token", QMessageBox.ButtonRole.ActionRole)
        settings = box.addButton("打开设置", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("稍后处理", QMessageBox.ButtonRole.RejectRole)
        box.open()
        box.buttonClicked.connect(lambda button: QDesktopServices.openUrl(QUrl("https://mineru.net/apiManage/token"))
                                  if button == official else self._open_mineru_settings() if button == settings else None)
        self._token_dialog = box

    def probe(self):
        if self.save_settings():
            self.settings_message.setText("正在检查 MinerU 接口…")
            self.engine.command("probe")

    def _current(self) -> tuple[dict | None, dict | None]:
        """(paper, child) of the selected line; child is None when a paper itself is selected."""
        index = self.table.currentIndex()
        if not index.isValid() or not self.table.selectionModel().isSelected(index):
            return None, None
        parent = index.parent()
        return self.paper_model.rows[parent.row() if parent.isValid() else index.row()], index.data(CHILD_ROLE)

    def selected_rows(self) -> list[dict]:
        paper, _ = self._current()
        return [paper] if paper else []

    @staticmethod
    def _child_path(child: dict) -> Path | None:
        path = file_url_to_path(child.get("href", "")) or (Path(child["path"]) if child.get("path") else None)
        return path if path and path.is_file() else None

    def open_child(self, child: dict):
        path = self._child_path(child) if child["kind"] != "note" else None
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        else:  # notes and missing files: show them in Zotero
            QDesktopServices.openUrl(QUrl("zotero://select/library/items/" + child["key"]))

    def item_double_clicked(self, index):
        child = index.data(CHILD_ROLE)
        if child:
            self.open_child(child)
        else:
            self.open_markdown()

    def open_studio(self, paper=None):
        from .studio_ui import Studio
        try:
            if paper:
                client=ZoteroClient(self.config.data["zotero_port"],self.config.pairing["token"])
                key=paper["pdf_key"]
                data=client.item(key)["data"]
                if (data.get("deleted") or data.get("contentType")!="application/pdf"
                        or (data.get("parentItem") or key)!=paper["key"]
                        or self.store.get_value("pdf:"+paper["key"]) not in (key,"",None)):
                    raise ServiceError("原文附件已变化，请刷新文献列表。")
                path=client.file_path(key,paper.get("pdf_href",""))
            else:
                name,_=QFileDialog.getOpenFileName(self,"选择论文原文","","PDF (*.pdf)")
                if not name:
                    return
                path=Path(name)
            Studio(self.config,path,self).exec()
        except Exception as error:
            QMessageBox.warning(self,"翻译编辑与导出",str(error))

    def item_menu(self, position):
        item = self.table.indexAt(position).siblingAtColumn(0)
        if not item.isValid():
            return
        self.table.setCurrentIndex(item)
        child = item.data(CHILD_ROLE)
        menu = QMenu(self)
        if child:
            menu.addAction("打开", lambda: self.open_child(child))
            if child["kind"] == "pdf" and not self._preview_token:
                key = item.parent().data(PAPER_ROLE)
                menu.addAction("指定为转换、翻译和精读原文", lambda: self.engine.command("source", (key, child["key"])))
            menu.addAction("在 Zotero 中显示", lambda: QDesktopServices.openUrl(
                QUrl("zotero://select/library/items/" + child["key"])))
            if not self._preview_token:
                menu.addSeparator()
                menu.addAction("删除（移入 Zotero 回收站）…", self.delete_selected)
        else:
            menu.addAction("收起" if self.table.isExpanded(item) else "展开 PDF / Markdown / 总结 / 笔记",
                           lambda: self.table.setExpanded(item, not self.table.isExpanded(item)))
            menu.addAction("打开 Markdown", self.open_markdown)
            paper, _ = self._current()
            if paper and paper.get("pdf_key"):
                menu.addAction("翻译编辑与导出…",lambda: self.open_studio(paper))
            if paper and not paper.get("standalone") and not self._preview_token:
                if paper.get("pdf_key") and not paper.get("translations"):
                    menu.addAction("指定页翻译并导出…", lambda: self.generate_translations(preview=paper))
            menu.addAction("在 Zotero 中显示", self.show_in_zotero)
        menu.exec(self.table.viewport().mapToGlobal(position))

    def delete_selected(self):
        paper, child = self._current()
        if not child:
            QMessageBox.information(self, "删除", "请先点论文左侧的箭头展开，选中其中要删除的 PDF、Markdown、AI 总结或笔记。")
            return
        targets = [child]
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("移入 Zotero 回收站")
        name = child.get("filename") or child.get("title") or child["key"]
        box.setText(f"把《{paper['title'][:60]}》下的“{name}”移入 Zotero 回收站吗？")
        notes = []
        if child["kind"] == "summary":
            stored = self.store.statuses("summaries", [paper["key"]]).get(paper["key"], {})
            if stored.get("result_key") == child["key"] and stored.get("note_key"):
                notes = [c for c in paper.get("children", [])
                         if c["kind"] == "note" and c["key"] == stored["note_key"]]
        tips = {"markdown": "删除后可以重新转换这篇论文的 PDF。", "summary": "仅删除选中的总结。其他语言的附件将保留。",
                "translation": "删除后可以重新生成双语 PDF。",
                "pdf": "注意：删除 PDF 后，本软件无法再转换这篇论文（除非重新添加 PDF）。"}
        box.setInformativeText(tips.get(child["kind"], "") + "\n可以在 Zotero 的回收站中恢复。")
        also = None
        if notes:
            also = QCheckBox("同时删除关联笔记：" + notes[0].get("title", notes[0]["key"]))
            also.setChecked(True)
            box.setCheckBox(also)
        confirm = box.addButton("移入回收站", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not confirm:
            return
        if also is not None and also.isChecked():
            targets += notes
        self.engine.command("trash", (paper["key"], [
            {"key": c["key"], "kind": c["kind"], "name": c.get("filename") or c.get("title") or c["key"]} for c in targets]))

    def after_trash(self, data):
        paper = next((r for r in self._rows if r["key"] == data["paper"]), None)
        if data.get("error"):
            QMessageBox.warning(self, "删除失败", data["error"])
            return
        if data.get("outdated"):
            self.offer_plugin_update(data["outdated"], "删除附件")
            return
        kinds = set(data.get("kinds", []))
        if not paper or not kinds & {"markdown", "summary"}:
            return
        if "markdown" in kinds:
            if QMessageBox.question(self, "重新转换", f"已删除《{paper['title'][:60]}》的 Markdown。\n\n"
                                                  "现在重新转换这篇论文的 PDF 吗？（会消耗 MinerU 额度）"
                                                  + self._conversion_summary_notice()) \
                    == QMessageBox.StandardButton.Yes:
                if self.save_settings():
                    self.engine.command("choice", ([paper["key"]], True))
                    self._start_conversion([paper["key"]])
            return
        if any(item["key"] not in data.get("removed_summaries", ()) for item in paper.get("summaries", [])):
            return
        if QMessageBox.question(self, "重新生成 AI 总结", f"已删除《{paper['title'][:60]}》的 AI 总结。\n\n"
                                              "现在重新生成 AI 总结吗？" + self._summary_notice()) == QMessageBox.StandardButton.Yes:
            if self.save_settings():
                self.summarizer.command("enqueue", [(paper["key"], paper["title"])])

    def choose_output(self):
        directory = QFileDialog.getExistingDirectory(self, "选择 Markdown 输出目录", self.output.text())
        if directory:
            self.output.setText(directory)

    def open_output(self):
        path = Path(self.output.text())
        try:
            path.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))
        except OSError as error:
            self.statusBar().showMessage(str(error), 10000)

    def _markdown_path(self, row: dict) -> Path | None:
        candidates = []
        if row.get("markdown"):
            candidates.append(Path(row["markdown"]))
        for md in row.get("markdowns", []):
            candidates.append(file_url_to_path(md.get("href", "")) or (Path(md["path"]) if md.get("path") else None))
        return next((p for p in candidates if p and p.is_file()), None)

    def open_markdown(self):
        paper, child = self._current()
        if child:
            self.open_child(child)
            return
        path = self._markdown_path(paper) if paper else None
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        else:
            self.statusBar().showMessage("选中的论文还没有可打开的 Markdown。", 8000)

    def show_in_zotero(self):
        paper, child = self._current()
        if paper:
            QDesktopServices.openUrl(QUrl("zotero://select/library/items/" + (child or paper)["key"]))

    def offer_plugin_update(self, version, purpose="", needed="2.2", detail=""):
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("需要更新 Zotero 插件")
        box.setText(f"Zotero 中安装的是 {version} 版桥接插件，{purpose or '本软件'}需要 {needed} 版。")
        box.setInformativeText((detail or ("更新后即可在本软件中删除论文下的附件和笔记（同步移入 Zotero 回收站）。" if purpose else
                                           "插件过旧时无法添加 Markdown 和 AI 总结卡片（已生成的总结会保留，更新插件后自动补加，"
                                           "不会再次调用大模型）。")) + "\n\n现在更新吗？")
        update = box.addButton("立即安装/更新插件（推荐）", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("稍后", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(update)
        box.exec()
        if box.clickedButton() is update:
            self.install_bridge()

    def install_bridge(self, *, source=None):
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
        if source is None:
            installed = self.updates.info.get("version")
            if installed:
                try:
                    if updates.newer(installed, updates.PLUGIN_VERSION):
                        QMessageBox.information(self, "已安装更高版本", "保留当前桥接插件，未执行降级。")
                        return
                except ValueError:
                    pass
            source = base / "resources" / updates.PLUGIN
        if not source.is_file():
            QMessageBox.information(self, "插件尚未打包", "请先运行 build.py 生成桥接插件。")
            return
        target = self.config.home / "install" / source.name
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        except OSError as error:
            QMessageBox.warning(self, "插件准备失败", str(error))
            return
        QApplication.clipboard().setText(str(target))
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.parent)))
        QMessageBox.information(self, "安装/更新 Zotero 桥接插件",
            "插件所在文件夹已打开，XPI 完整路径已复制到剪贴板。\n\n"
            "1. Zotero → 工具 → 插件。\n"
            "2. 点击右上角齿轮 → “从文件安装插件…”。\n"
            "3. 在文件名框中粘贴路径（Ctrl+V），选择 mineru-zotero-bridge.xpi 并安装。\n"
            "4. 返回本软件点击“刷新 Zotero 连接”，右上角显示“插件已连接”即可。\n\n"
            "请在任务空闲时安装。旧版插件首次需手动更新，之后也可由 Zotero 检查更新。\n\n" + str(target))
        self.engine.command("bridge-check")

    # ------------------------------------------------------------------ research reviews and tracking
    def research_roots(self) -> list[str]:
        roots = []

        def walk(item, inherited):
            checked = item.checkState(0) == Qt.CheckState.Checked
            if checked and not inherited:
                roots.append(item.data(0, Qt.ItemDataRole.UserRole))
            for n in range(item.childCount()):
                walk(item.child(n), inherited or checked)
        for n in range(self.research_tree.topLevelItemCount()):
            walk(self.research_tree.topLevelItem(n), False)
        return roots

    def _research_ready(self) -> bool:
        if not self.research_roots():
            QMessageBox.information(self, "研究综述", "请先在左侧勾选要综述的分类（会包含它的全部子分类）。")
            return False
        provider = self.research_provider.currentData() or self.llm_provider.currentData()
        self._stash_llm()
        if provider != "ollama" and not self.config.llm_keys.get(provider):
            QMessageBox.information(self, "研究综述", f"请先在“设置 → AI 论文总结”中选择 {PROVIDERS[provider][0]}，填写 API Key 并保存。")
            self.tabs.setCurrentWidget(self.settings_page)
            return False
        return self.save_settings()

    def _show_research_switch(self):
        on = self.config.data["research_enabled"]
        self.research_switch.setText("关闭定期任务" if on else "开启定期任务")
        self.research_switch.setIcon(icon("pause" if on else "play", "#ffffff"))
        self.research_switch.setObjectName("danger" if on else "primary")
        self.research_switch.style().unpolish(self.research_switch)
        self.research_switch.style().polish(self.research_switch)
        self._show_research_state()

    def _show_research_state(self):
        state = self._research
        on = self.config.data["research_enabled"]
        when = lambda stamp: datetime.fromtimestamp(stamp).strftime("%m-%d %H:%M") if stamp else "—"  # noqa: E731
        text = ("● 已开启" if on else "已关闭") + f" · 上次综述 {when(state.get('review_last'))} · 上次追踪 {when(state.get('track_last'))}"
        if on and state.get("review_last"):
            text += " · 下次检查 " + when(state["review_last"] + self.config.data["research_interval_days"] * 86400)
        if state.get("running"):
            text = ("● 正在综述…" if state["running"] == "review" else "● 正在追踪新文献…" if state["running"] == "track"
                    else "● 正在估算…") + "  " + text
        self.research_state.setText(text)

    def toggle_research(self):
        if self.config.data["research_enabled"]:
            self.config.data["research_enabled"] = False
            self.researcher.cancel()
            self.save_settings()
            self._show_research_switch()
            self.research_progress.setText("研究综述与追踪已关闭；已生成的文件保留。")
            return
        if self._research_ready():
            self.request_estimate("enable")

    def request_estimate(self, purpose: str):
        if purpose == "review" and not self._research_ready():
            return
        self._estimate_purpose = purpose
        self.research_progress.setText("正在读取分类和论文，估算需要综述的分类与 tokens…")
        self.researcher.command("estimate")

    def after_estimate(self, plan):
        purpose, self._estimate_purpose = self._estimate_purpose, ""
        if not purpose:
            return
        if plan is None:
            self.research_progress.setText("无法读取 Zotero 中的分类，请确认 Zotero 已打开（详见运行日志）。")
            return
        provider, model, _base = research_model(self.config.data)
        changed = plan["collections"]
        tokens = plan["input"]
        detail = (f"范围内共 {plan['scope']} 个分类；其中 {len(changed)} 个需要（重新）综述，预计调用大模型约 {plan['calls']} 次、"
                  f"输入约 {tokens / 10000:.1f} 万 tokens（另有输出），费用按 {PROVIDERS[provider][0]} 计费。"
                  if changed else f"范围内共 {plan['scope']} 个分类，论文和总结卡片都没有变化，不需要重新综述。")
        if purpose == "enable":
            schedule = (f"之后每 {self.config.data['research_interval_days']} 天自动检查一次（只重算有变化的分类）"
                        + (f"，每 {self.config.data['tracking_interval_days']} 天追踪一次新文献" if self.config.data["tracking_enabled"] else "")
                        + "；软件需在托盘中运行。")
            if not self.smoke and QMessageBox.question(self, "开启研究综述与追踪",
                    f"将用 {PROVIDERS[provider][0]} · {model or '默认模型'} 为勾选的分类生成研究综述。\n\n{detail}\n\n{schedule}\n\n确定开启吗？") \
                    != QMessageBox.StandardButton.Yes:
                self.research_progress.setText("未开启。")
                return
            self.config.data["research_enabled"] = True
            self.save_settings()
            self._show_research_switch()
            self.researcher.command("both")
        elif changed or plan.get("render"):
            if not changed:
                detail += "将用已保存的综述更新本地报告和索引。"
            if not self.smoke and QMessageBox.question(self, "更新研究综述", detail + "\n\n确定开始吗？") != QMessageBox.StandardButton.Yes:
                self.research_progress.setText("未更新。")
                return
            self.researcher.command("review")
        else:
            self.research_progress.setText(detail)

    def track_now(self):
        if not self._research_ready():
            return
        if not self.smoke and QMessageBox.question(self, "追踪新文献",
                "将按勾选分类中的论文检索最近发表的相关论文（Semantic Scholar、OpenAlex，免费），"
                "并由大模型阅读候选论文的标题和摘要评分（每个分类约调用 1–3 次）。\n\n确定开始吗？") != QMessageBox.StandardButton.Yes:
            return
        self.researcher.command("track")

    def research_root_path(self) -> Path:
        return Path(self.config.data["output_root"]) / RESEARCH_DIR

    def open_research_file(self, name: str):
        target = self.research_root_path() / name if name else self.research_root_path()
        if not target.exists():
            self.research_progress.setText("还没有生成研究综述。" if name else "研究地图文件夹尚未创建，生成综述后会自动创建。")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def open_research_row(self, item, kind: str):
        row = next((r for r in self._research["rows"] if r["key"] == item.data(0, Qt.ItemDataRole.UserRole)), None)
        path = Path((row or {}).get("files", {}).get(kind, "") or "")
        if path.name and path.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        else:
            self.research_progress.setText({"review": "这个分类还没有研究综述。", "map": "这个分类还没有研究地图网页。",
                                            "tracking": "这个分类还没有新文献追踪报告。"}[kind])

    def research_menu(self, position):
        item = self.research_table.itemAt(position)
        if item is None:
            return
        key = item.data(0, Qt.ItemDataRole.UserRole)
        menu = QMenu(self)
        menu.addAction("打开研究综述", lambda: self.open_research_row(item, "review"))
        menu.addAction("打开研究地图（网页）", lambda: self.open_research_row(item, "map"))
        menu.addAction("打开新文献追踪", lambda: self.open_research_row(item, "tracking"))
        menu.addAction("在 Zotero 中显示分类", lambda: QDesktopServices.openUrl(QUrl("zotero://select/library/collections/" + key)))
        menu.addSeparator()
        menu.addAction("重新生成这个分类的综述（及其上级）", lambda: self.regenerate(key))
        menu.exec(self.research_table.viewport().mapToGlobal(position))

    def regenerate(self, key: str):
        if self._research_ready():
            self.researcher.command("review", [key])

    def research_roots_changed(self, *_):
        if not self._tree_populating:
            self.config.data["research_roots"] = self.research_roots()
            self.refresh_research_table()

    def populate_research_tree(self, collections):
        signature = tuple((c["key"], c["data"]["name"], c["data"].get("parentCollection")) for c in collections)
        if signature == self._research_signature:
            return
        self._research_signature = signature
        roots = set(self.config.data["research_roots"])
        self._tree_populating = True
        self.research_tree.clear()
        nodes = {}
        for collection in sorted(collections, key=lambda c: c["data"]["name"].casefold()):
            count = collection.get("meta", {}).get("numItems")
            item = QTreeWidgetItem([collection["data"]["name"] + (f"  ({count})" if count else "")])
            item.setData(0, Qt.ItemDataRole.UserRole, collection["key"])
            item.setCheckState(0, Qt.CheckState.Checked if collection["key"] in roots else Qt.CheckState.Unchecked)
            nodes[collection["key"]] = item
        for collection in sorted(collections, key=lambda c: c["data"]["name"].casefold()):
            parent = nodes.get(collection["data"].get("parentCollection"))
            (parent.addChild if parent else self.research_tree.addTopLevelItem)(nodes[collection["key"]])
        for key in roots:
            node = nodes.get(key)
            while node is not None:
                node.setExpanded(True)
                node = node.parent()
        self._tree_populating = False
        self.refresh_research_table()

    def refresh_research_table(self):
        records = {r["key"]: r for r in self._research["rows"]}
        roots = set(self.config.data["research_roots"])
        by_parent: dict[str, list[dict]] = {}
        for c in sorted(self._collections, key=lambda c: c["data"]["name"].casefold()):
            by_parent.setdefault(c["data"].get("parentCollection") or "", []).append(c)
        self.research_table.setUpdatesEnabled(False)
        self.research_table.clear()

        def add(collection, parent):
            record = records.get(collection["key"], {})
            status = {"done": "已生成", "failed": "失败", "running": "生成中"}.get(record.get("status", ""), "未生成")
            coverage = record.get("coverage")
            values = [collection["data"]["name"], str(record.get("papers_total") or collection.get("meta", {}).get("numItems") or ""),
                      f"{coverage['card']} / {coverage['abstract']} / {coverage['meta']}" if coverage else "",
                      status, datetime.fromtimestamp(record["generated"]).strftime("%Y-%m-%d %H:%M") if record.get("generated") else "",
                      (f"{record['new_papers']} 篇（{record['tracked'][5:]}）" if record.get("tracked") else ""),
                      record.get("error") or record.get("tracking_error") or ""]
            item = QTreeWidgetItem(parent, values)
            item.setData(0, Qt.ItemDataRole.UserRole, collection["key"])
            for col, value in enumerate(values):
                item.setToolTip(col, value)
            if status == "失败":
                item.setForeground(3, QColor("#df5550"))
            item.setExpanded(True)
            for child in by_parent.get(collection["key"], []):
                add(child, item)
        for collection in self._collections:
            if collection["key"] in roots:
                add(collection, self.research_table)
        self.research_table.setUpdatesEnabled(True)

    # ------------------------------------------------------------------ tree and table
    def populate_tree(self, collections):
        signature = tuple((c["key"], c["data"]["name"], c["data"].get("parentCollection")) for c in collections)
        if signature == self._collection_signature:
            return
        self._collection_signature = signature
        self._library_titles = None
        self._preview_cache.clear()
        self._stop_preview()
        selected = set(self.selected_collections() if self.tree.topLevelItemCount() else self.config.data["collections"])
        self._tree_populating = True
        self.tree.clear()
        self._checked_folders = None
        root = QTreeWidgetItem(self.tree, ["我的文库"])
        root.setData(0, Qt.ItemDataRole.AccessibleTextRole, "我的文库")
        root.setIcon(0, icon("books", "#86868b"))
        root.setToolTip(0, "点名称浏览整个文库，勾选方框将整个文库加入批量范围")
        root.setData(0, Qt.ItemDataRole.UserRole, "__all__")
        root.setCheckState(0, Qt.CheckState.Checked if "__all__" in selected else Qt.CheckState.Unchecked)
        nodes = {}
        for collection in sorted(collections, key=lambda c: c["data"]["name"].casefold()):
            count = collection.get("meta", {}).get("numItems")
            label = collection["data"]["name"] + (f"  ({count})" if count else "")
            item = QTreeWidgetItem([label])
            item.setData(0, Qt.ItemDataRole.AccessibleTextRole, collection["data"]["name"])
            item.setIcon(0, icon("folder", "#86868b"))
            item.setToolTip(0, label + "\n点名称浏览，勾选方框加入批量范围")
            item.setData(0, Qt.ItemDataRole.UserRole, collection["key"])
            item.setCheckState(0, Qt.CheckState.Checked if collection["key"] in selected else Qt.CheckState.Unchecked)
            nodes[collection["key"]] = item
        for collection in sorted(collections, key=lambda c: c["data"]["name"].casefold()):
            parent = nodes.get(collection["data"].get("parentCollection"), root)
            parent.addChild(nodes[collection["key"]])
        root.setExpanded(True)
        nodes["__all__"] = root
        self._folder_nodes = nodes
        if self._browse_key not in nodes:
            self._browse_key = None
        if self._browse_key:
            self.tree.setCurrentItem(nodes[self._browse_key])
        self.batch_button.setText(f"查看已勾选（{len(self.selected_collections())}）")
        for key in selected | {self._browse_key}:
            node = nodes.get(key)
            while node is not None:
                node.setExpanded(True)
                node = node.parent()
        self._tree_populating = False
        self.filter_tree(self.filter.text())

    def filter_tree(self, text):
        def visit(item):
            own = text.casefold() in item.text(0).casefold()
            child_matches = [visit(item.child(n)) for n in range(item.childCount())]
            visible = own or any(child_matches)
            item.setHidden(not visible)
            if text and any(child_matches):
                item.setExpanded(True)
            return visible
        for n in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(n))

    @staticmethod
    def _checkable(paper: dict) -> bool:
        return not paper.get("preview") and bool(Window._actions(paper))

    @staticmethod
    def _actions(paper: dict) -> list[str]:
        """What ticking this paper can lead to: convert, summarise or translate."""
        actions = ["点“重试失败”恢复指定任务"] if paper.get("failed_tasks") else []
        if not paper["markdowns"] and paper["pdf_key"]:
            actions.append("打开“开始转换”开关时转换")
        if paper["markdowns"] and not paper.get("standalone") and not paper.get("summaries"):
            actions.append("点“AI 总结”生成中英文两份 Markdown")
        if paper.get("original_pdf") and not paper.get("translations"):
            actions.append("点“双语 PDF”生成双语 PDF")
        return actions

    def _paper_expanded(self, index):
        self._expanded.add(index.data(PAPER_ROLE))
        self.table.setUniformRowHeights(False)

    def _paper_collapsed(self, index):
        self._expanded.discard(index.data(PAPER_ROLE))
        if not self._expanded.intersection(self.paper_model.positions):
            self.table.setUniformRowHeights(True)

    def checked_rows(self) -> list[dict]:
        return [p for p in self.paper_model.rows if p["selected"] and self._checkable(p)]

    def refresh_progress(self):
        if not hasattr(self, "summarizer"):
            return
        self._refresh_price()
        model = self.paper_model
        model.update_readings({k: percent for k, percent in self.summarizer.progress().items()
                               if k in model.positions and model.rows[model.positions[k]].get("summary_status")
                               in ("排队中", "等待重试")})

    def paper_changed(self, key, checked):
        self._selection_count()
        self.engine.command("choice", ([key], checked))

    def header_clicked(self, section):
        if section != 0:
            return
        model = self.paper_model
        rows = [p for p in model.rows if self._checkable(p)]
        if not rows:
            return
        checked = not all(p["selected"] for p in rows)
        for paper in rows:
            paper["selected"] = checked
        model.dataChanged.emit(model.index(0, 0), model.index(len(model.rows)-1, 0), [Qt.ItemDataRole.CheckStateRole])
        self._selection_count()
        self.engine.command("choice", ([p["key"] for p in rows], checked))

    def populate_rows(self, data):
        self._rows = data["rows"]
        self._row_flags = data.get("flags")
        self.apply_row_filter()
        self.summary.setText(data.get("summary") or self._counts(self._rows))
        if data.get("scanned") and self._prompt_pending:
            self._prompt_pending = False
            QTimer.singleShot(0, self.offer_conversion)

    @staticmethod
    def _counts(rows):
        statuses = [r["status"] for r in rows]
        done = sum(s.startswith("已完成") for s in statuses)
        has_md = statuses.count("已有 Markdown")
        waiting = sum(s in STATUS_FILTERS[1][1] for s in statuses)
        failed = sum(bool(r.get("failed_tasks")) or "失败" in r["status"] for r in rows)
        bilingual = sum(1 for r in rows if r.get("translations"))
        return f"Markdown  {has_md + done}    ·    双语  {bilingual}    ·    待处理  {waiting}    ·    失败  {failed}"

    def apply_row_filter(self, *_):
        mode = self.status_filter.currentIndex()
        wanted = STATUS_FILTERS[mode][1]
        query = self.paper_search.text().strip().casefold()
        rows = self._rows
        if mode == len(STATUS_FILTERS)-1:
            rows = [p for p in rows if p.get("summaries")]
        elif wanted:
            rows = [p for p in rows if any(w in p["status"] for w in wanted) or (mode == 4 and p.get("failed_tasks"))]
        if query:
            rows = [p for p in rows if query in p["search_text"]]
        model = self.paper_model
        current = self.table.currentIndex()
        key = current.data(PAPER_ROLE) if not current.parent().isValid() else current.parent().data(PAPER_ROLE)
        child = current.data(CHILD_ROLE)
        scroll = self.table.verticalScrollBar()
        previous_scroll = scroll.value()
        same_list = bool(rows and model.rows and rows[0]["key"] == model.rows[0]["key"])
        if model.replace(rows, self._row_flags if rows is self._rows else None):
            self.table.setUniformRowHeights(True)
            for expanded in self._expanded.intersection(model.positions):
                self.table.expand(model.index(model.positions[expanded], 0))
            if key in model.positions:
                index = model.index(model.positions[key], 0)
                if child:
                    index = next((model.index(n, 0, index) for n, entry in enumerate(rows[index.row()]["children"])
                                  if entry["key"] == child["key"]), index)
                self.table.setCurrentIndex(index)
            else:
                self.table.scrollToTop()
            if same_list and previous_scroll:
                self.table.doItemsLayout()
                scroll.setValue(previous_scroll)
        self.refresh_progress()
        visible, total = len(rows), len(self._rows)
        self.total_label.setText(str(total) if total == visible else f"{visible} / {total}")
        self.table.show_placeholder(visible, total, bool(self._browse_key or self.selected_collections()))
        self._selection_count()

    def _selection_count(self):
        self.scan_button.setEnabled(self._review is None)
        ready = self._review is None and (not self._preview_token or bool(self.selected_collections()))
        self.summary_btn.setEnabled(ready)
        self.translate_btn.setEnabled(ready)
        self.switch.setEnabled(self._watching or not self._preview_token)
        self.delete_action.setEnabled(not self._preview_token)
        if self._preview_token:
            self.selected_label.setText("仅浏览")
            self.selected_label.setToolTip("当前分类仅供浏览。分组扫描仍使用左侧勾选的分类。")
            return
        count = len(self.checked_rows())
        hidden = 0 if self._rows is self.paper_model.rows else sum(
            1 for row in self._rows if row["selected"] and self._checkable(row)) - count
        self.selected_label.setText(f"已勾选 {count} 篇" + (f" · 已隐藏 {hidden}" if hidden else ""))
        self.selected_label.setToolTip("双语 PDF 和 AI 总结优先处理可见勾选项，未勾选论文时扫描左侧勾选分类。")

    # ------------------------------------------------------------------ engine events
    def handle_event(self, kind, data):
        if kind == "collections":
            self._collections = data
            self.populate_tree(data)
            self.populate_research_tree(data)
            if self.config.data["resume_switch"] and self.config.token and not self._resume_sent and not self.smoke:
                self._resume_sent = True
                resume = [j["key"] for j in self.store.jobs().values()
                          if j["stage"] in ACTIVE and self.store.selected(j["key"])]
                if resume:
                    self._prompt_pending = False
                    self.engine.command("start", resume)
        elif kind == "rows":
            self._batch_views.clear()
            self._batch_rows = data["rows"]
            self._batch_scope = data["scope"]
            self._show_collection(scanned=data.get("scanned"))
            if data.get("review"):
                self._review_ready(data["review"], data["rows"])
        elif kind == "review_error":
            request, error = data
            self._review_ready(request, [], error)
        elif kind == "preview_titles":
            token, papers, *complete = data
            if token is not self._preview_token:
                return
            if complete and token[0][0] == "__all__":
                self._library_titles = (token[0][2], papers)
            for p in papers:
                p.update(preview=True, selected=False, pdf_key="", pdf_name="", status="读取中", detail="正在读取附件",
                         search_text="\n".join((p["title"], p["creator"], p["collections"])).casefold())
            self.populate_rows({"rows": papers})
            if not complete and not self.paper_search.text().strip() and not self.status_filter.currentIndex():
                self.total_label.setText(f"{len(papers)}+")
            self.summary.setText("已显示全部标题，正在读取附件…" if complete else "已显示首批标题，正在读取完整列表和附件…")
        elif kind == "preview":
            token, marker, rows, error = data
            if token is not self._preview_token:
                return
            self._preview_busy = False
            if error:
                if token[0] in self._preview_cache:
                    self.selected_label.setText("仅浏览 · 缓存")
                    self.statusBar().showMessage("刷新失败，仍显示上次的列表。" + error, 15000)
                else:
                    self.populate_rows({"rows": []})
                    self.table.empty_title.setText("读取分类失败")
                    self.table.empty_hint.setText(error)
            else:
                if marker:
                    self._preview_watch.start()
                summary = self.summary.text() if rows is self._rows else self._counts(rows)
                self._preview_cache[token[0]] = (rows, marker, summary)
                if len(self._preview_cache) > 8:
                    self._preview_cache.popitem(last=False)
                if rows is self._rows:
                    self._selection_count()
                else:
                    self.populate_rows({"rows": rows, "summary": summary})
        elif kind == "bridge_info":
            self._library_titles = None
            self.updates.show_bridge(data)
        elif kind == "connection":
            ready = "插件已连接" in data
            if not ready:
                self.updates.show_bridge({})
            alert = not ready or "更新插件" in data
            self.connection.setProperty("ready", ready)
            self.connection.setProperty("alert", alert)
            self.connection.setText(("●  " + data.split(" · ")[0] + " 已连接" if ready else
                                     "●  检查 Zotero 连接") + (" · 建议更新插件" if ready and alert else ""))
            self.connection.setToolTip(data)
            self.connection.style().unpolish(self.connection)
            self.connection.style().polish(self.connection)
            if not ready:
                self.statusBar().showMessage(data, 15000)
        elif kind == "watching":
            self._watching = data
            self.switch.setEnabled(data or not self._preview_token)
            self.switch.setText("暂停转换" if data else "开始转换")
            self.switch.setIcon(icon("pause" if data else "play", "#ffffff"))
            self.switch.setObjectName("danger" if data else "primary")
            self.switch.style().unpolish(self.switch)
            self.switch.style().polish(self.switch)
            self.monitor_label.setText("●  转换中" if data else "转换未开启")
        elif kind == "log":
            self.logs.append(datetime.now().strftime("%H:%M:%S") + "  " + str(data))
            logging.info("%s", data)
        elif kind == "mineru_auth":
            self._mineru_notice(*data)
        elif kind == "mineru_quota":
            self.settings_message.setText(data)
            self.statusBar().showMessage(data)
            self.tray.showMessage("MinerU 今日任务额度已用完", data)
        elif kind in ("mineru_verified", "mineru_changed"):
            self.mineru_warning.hide()
            self.token_state.setText("已验证" if kind == "mineru_verified" else "Token 已更换，尚未验证")
            if hasattr(self, "_token_dialog"):
                self._token_dialog.close()
        elif kind in ("error", "probe"):
            self.settings_message.setText(str(data))
            self.statusBar().showMessage(str(data), 20000)
        elif kind == "busy":
            self.statusBar().showMessage(data or "就绪")
        elif kind == "bridge_outdated" and not self.smoke:
            QTimer.singleShot(0, lambda: self.offer_plugin_update(data))
        elif kind == "trash_done":
            QTimer.singleShot(0, lambda: self.after_trash(data))
        elif kind == "batch_done":
            self.statusBar().showMessage(data["message"], 30000)
            if not self.smoke:
                self.tray.showMessage(NAME + " · 转换完成", data["message"])
        elif kind == "summaries":
            if not self.summary_refresh.isActive():
                self.summary_refresh.start(200)
        elif kind == "translations":
            self.engine.command("publish")
        elif kind == "translation_plugin_outdated" and not self.smoke:
            QTimer.singleShot(0, lambda: self.offer_plugin_update(data, "把双语 PDF 加入论文条目", "2.3",
                                                                  PLUGIN_FOR_TRANSLATION))
        elif kind == "summary_attached":
            if not self.summary_scan.isActive():
                self.summary_scan.start(1000)
        elif kind == "translation_attached":
            self.engine.command("scan")  # list the new card / PDF under the paper and pick up its unticking
        elif kind == "preview_ready":
            self.statusBar().showMessage(f"指定页翻译已保存到 {data}", 20000)
        elif kind == "translate_check":
            self.translate_engine_label.setText(str(data))
            self.settings_message.setText(str(data))
            self.statusBar().showMessage(str(data), 20000)
        elif kind in ("engine_download", "engine_download_done"):
            text = data["text"]
            self.translate_engine_label.setText(text)
            self.resource_progress_text.show()
            self.resource_progress.show()
            self.resource_progress_text.setToolTip(text)
            if kind == "engine_download_done":
                self.updates.refresh_engine("" if data["ok"] else text)
                self.download_engine_button.setEnabled(True)
                self.resource_progress.setRange(0, 100)
                self.resource_progress.setValue(100 if data["ok"] else 0)
                self.resource_progress_text.setText("翻译资源包：下载和配置成功" if data["ok"] else "翻译资源包：安装未完成")
                self.statusBar().showMessage(text, 20000)
                if not self._force_quit and not data.get("automatic"):
                    if data["ok"]:
                        QMessageBox.information(self, "翻译引擎已就绪", text)
                    else:
                        QMessageBox.warning(self, "翻译资源包安装未完成", text)
            else:
                self.resource_progress_text.setText(text)
                percent = data.get("percent")
                self.resource_progress.setRange(0, 0 if percent is None else 100)
                if percent is not None:
                    self.resource_progress.setValue(percent)
        elif kind == "llm_probe":
            self.settings_message.setText(str(data))
            self.statusBar().showMessage(str(data), 20000)
        elif kind == "llm_models":
            provider, models = data
            self._fetched_models[provider] = models
            for task in ("llm", "translate", "research"):
                if getattr(self, task + "_provider").currentData() == provider:
                    box = getattr(self, task + "_model")
                    current = box.currentText()
                    box.clear()
                    box.addItems(models)
                    box.setCurrentText(current)
        elif kind == "research":
            self._research = data
            self.refresh_research_table()
            self._show_research_state()
        elif kind == "research_progress":
            if data:
                self.research_progress.setText(str(data))
        elif kind == "research_estimate":
            QTimer.singleShot(0, lambda: self.after_estimate(data))

    def _tray(self):
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.tray.setToolTip(NAME + " · PDF 转 Markdown")
        menu = QMenu(self)
        show = QAction("显示主窗口", self)
        show.triggered.connect(self.restore)
        quit_action = QAction("退出", self)
        quit_action.triggered.connect(self.quit_app)
        menu.addAction(show)
        menu.addAction(quit_action)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: self.restore() if reason in (
            QSystemTrayIcon.ActivationReason.DoubleClick, QSystemTrayIcon.ActivationReason.Trigger) else None)
        if not self.smoke:
            self.tray.show()

    def restore(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        if not self._force_quit and not self.smoke and QSystemTrayIcon.isSystemTrayAvailable():
            self.hide()
            self.tray.showMessage(NAME, "软件已缩到托盘，转换开关状态保持。右键托盘图标可退出。")
            event.ignore()
            return
        self.updates.shutdown()
        self._stop_preview()
        self._engine_install_cancel.set()
        self.engine.close()
        self.agent_panel.stop.set()
        self.summarizer.close()
        self.researcher.close()
        self.translator.close()
        event.accept()

    def quit_app(self):
        self._force_quit = True
        self.tray.hide()
        self.close()
        QApplication.instance().quit()
