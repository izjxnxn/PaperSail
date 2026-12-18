"""PaperSail visual identity and reusable Qt components. No system font or theme changes."""
from __future__ import annotations

import struct
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QBuffer, QDir, QIODevice, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QPalette
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTreeView,
                               QVBoxLayout, QWidget)

NAME = "文舟 PaperSail"
QDir.addSearchPath("papersail", str(Path(__file__).resolve().parent))

# A folded page, a second sail and a two-tone paper hull. Keep the silhouette clear down to 16 px.
MARK = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="512" height="512">
<defs><linearGradient id="sea" x1="0" y1="0" x2="0.94" y2="1">
<stop stop-color="#18b29e"/><stop offset="0.55" stop-color="#077e80"/><stop offset="1" stop-color="#084958"/>
</linearGradient></defs>
<rect x="3" y="3" width="122" height="122" rx="30" fill="url(#sea)"/>
<path d="M21 78 L68 18 Q70 15 70 20 L70 67 Z" fill="#ffffff"/>
<path d="M21 78 L51 59 L70 67 Z" fill="#abf5db"/>
<path d="M77 36 L104 72 L77 67 Z" fill="#ffc575"/>
<path d="M16 85 L69 74 L112 81 L88 104 L41 104 Z" fill="white"/>
<path d="M16 85 L69 91 L112 81 L88 104 L41 104 Z" fill="#68ebcc"/>
<path d="M69 91 L112 81 L88 104 Z" fill="#d5fff3"/>
</svg>"""

STROKES = {
    "books": "M4 4v16m4-16v16m4-14v14M15 4l5 15",
    "map": "M4 7l5-3 6 3 5-3v13l-5 3-6-3-5 3z M9 4v13m6-10v13",
    "help": "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M9.6 9a2.6 2.6 0 1 1 4 2.2Q12 12 12 13.5M12 17h.01",
    "settings": "M3 6h4m4 0h10M3 12h10m4 0h4M3 18h3m4 0h11M7 6a2 2 0 1 0 4 0 2 2 0 1 0-4 0M13 12a2 2 0 1 0 4 0 2 2 0 1 0-4 0M6 18a2 2 0 1 0 4 0 2 2 0 1 0-4 0",
    "refresh": "M20 4v5h-5M4 20v-5h5M20 9a8.5 8.5 0 0 0-16 0m0 6a8.5 8.5 0 0 0 16 0",
    "search": "M16.5 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 1 1 13 0M15.3 15.3L21 21",
    "folder": "M3 6Q3 4 5 4h5l2.5 3H19Q21 7 21 9v9q0 2-2 2H5q-2 0-2-2zM3 10h18",
    "summary": "M10 4Q10.8 11.3 18 12Q10.8 12.7 10 20Q9.2 12.7 2 12Q9.2 11.3 10 4ZM18 2v6m-3-3h6M19 16v4m-2-2h4",
    "translate": "M3 6h12M9 3v3m3 0q-1 8-9 11m2-8q2.5 4 6 5M12 21l5-12 5 12m-8-4h6",
    "play": "M6 4L20 12 6 20Z",
    "pause": "M8 5v14M16 5v14",
    "stop": "M5 5h14v14H5z",
    "columns": "M3 5h18v14H3zM9 5v14m6-14v14",
    "more": "M5 12h.1M12 12h.1M19 12h.1",
    "file": "M5 3h9l5 5v13H5zM14 3v6h5M8.5 13h7m-7 3h5",
    "export": "M13 4h7v7m0-7-9 9M9 5H4v15h15v-5",
    "trash": "M3 6h18m-12 0V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7",
    "log": "M3 12h5l3-8 3 16 3-8h4",
    "save": "M4 3h13l4 4v14H4zM8 3v6h8V3M8 21v-7h9v7",
    "cloud": "M7 18a5 5 0 0 1-1-10 6.5 6.5 0 0 1 12 1 4.5 4.5 0 0 1 0 9z",
    "link": "M9 15l6-6M8 10l-3 3a4.3 4.3 0 0 0 6 6l3-3M10 8l3-3a4.3 4.3 0 0 1 6 6l-3 3",
    "tick": "M5 12l4 4L19 6",
    "down": "M6 9l6 6 6-6",
}


def raster(svg, size):
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    if not renderer.isValid():
        raise ValueError("Invalid vector icon")
    painter = QPainter(pix)
    renderer.render(painter)
    painter.end()
    return pix


@lru_cache(maxsize=1)
def app_icon():
    icon = QIcon()
    for n in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256, 512):
        icon.addPixmap(raster(MARK, n))
    return icon


def write_brand(folder: Path):
    """Make a Windows ICO containing PNG frames for both Explorer and the small tray icon."""
    (folder / "PaperSail.svg").write_text(MARK, encoding="utf-8")
    if not raster(MARK, 512).save(str(folder / "PaperSail.png")):
        raise OSError("Cannot save PaperSail.png")
    sizes = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
    header = bytearray(struct.pack("<HHH", 0, 1, len(sizes)))
    frames = bytearray()
    for n in sizes:
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        if not raster(MARK, n).save(buf, "PNG"):
            raise OSError("Cannot create ICO frame")
        png = bytes(buf.data())
        header += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(png),
                              6 + 16 * len(sizes) + len(frames))
        frames.extend(png)
    (folder / "app.ico").write_bytes(header + frames)


@lru_cache(maxsize=128)
def icon(name, color="#4d626d"):
    image = QIcon()
    for state, stroke in ((QIcon.State.Off, color), (QIcon.State.On, "#00786e")):
        width = 3.6 if name in ("more", "pause") else 1.8
        fill = stroke if name == "play" else "none"
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">'
               f'<path d="{STROKES[name]}" fill="{fill}" stroke="{stroke}" stroke-width="{width}" '
               'stroke-linecap="round" stroke-linejoin="round"/></svg>')
        for size in (16, 18, 20, 24, 32, 40):
            image.addPixmap(raster(svg, size), QIcon.Mode.Normal, state)
    return image


def label(text, role="muted"):
    widget = QLabel(text)
    widget.setObjectName(role)
    return widget


def button(text, glyph, slot=None, role="", hint=""):
    btn = QPushButton(text)
    btn.setObjectName(role)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    color = {"primary": "#ffffff", "scan": "#00786e"}.get(role, "#516775")
    btn.setProperty("glyph", glyph)
    btn.setIcon(icon(glyph, color))
    btn.setIconSize(QSize(17, 17))
    if slot:
        btn.clicked.connect(slot)
    if hint:
        btn.setToolTip(hint)
        btn.setAccessibleName(hint)
    return btn


def search_box(hint, slot):
    edit = QLineEdit()
    edit.setObjectName("search")
    edit.addAction(icon("search", "#83939d"), QLineEdit.ActionPosition.LeadingPosition)
    edit.setPlaceholderText(hint)
    edit.setClearButtonEnabled(True)
    edit.textChanged.connect(slot)
    return edit


def panel(name="panel", margins=(18, 16, 18, 16)):
    widget = QFrame()
    widget.setObjectName(name)
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(*margins)
    layout.setSpacing(12)
    return widget, layout


class SettingsPage(QWidget):
    def ensureWidgetVisible(self, widget, xmargin=50, ymargin=50):
        self.scroll.ensureWidgetVisible(widget, xmargin, ymargin)


class PaperTable(QTreeView):
    """Show a useful empty state in the table viewport, leaving the header available."""
    def __init__(self):
        super().__init__()
        self.empty = QWidget(self.viewport())
        self.empty.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        stack = QVBoxLayout(self.empty)
        stack.setSpacing(9)
        stack.addStretch()
        image = QLabel()
        image.setPixmap(app_icon().pixmap(48, 48))
        self.empty_title = label("选择一个文献分类", "emptyTitle")
        self.empty_hint = label("在左侧勾选分类，即可查看论文与附件。")
        for w in (image, self.empty_title, self.empty_hint):
            stack.addWidget(w, alignment=Qt.AlignmentFlag.AlignHCenter)
        stack.addStretch()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.empty.setGeometry(self.viewport().rect())

    def show_placeholder(self, count, total, scoped):
        self.empty.setVisible(count == 0)
        if not count:
            title, hint = ("没有匹配的论文", "更换关键词或清除状态筛选。") if total else (
                ("这里还没有论文", "检查 Zotero 连接或尝试其他分类。") if scoped else
                ("选择一个文献分类", "点分类名浏览论文，勾选方框可批量处理。"))
            self.empty_title.setText(title)
            self.empty_hint.setText(hint)
            self.empty.setGeometry(self.viewport().rect())


class PaperDelegate(QStyledItemDelegate):
    """Use a two-line title and restrained status indicators without changing the model or its roles."""
    def sizeHint(self, option, index):
        return QSize(option.rect.width(), 38 if index.internalId() else 60)

    def paint(self, painter, option, index):
        column = index.column()
        if column not in (1, 6, 7, 8) or index.internalId():
            return super().paint(painter, option, index)
        option = QStyleOptionViewItem(option)
        self.initStyleOption(option, index)
        text, option.text = option.text, ""
        style = option.widget.style() if option.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, option, painter, option.widget)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = option.rect
        painter.setClipRect(rect)
        font = option.font
        if column == 1:
            title = rect.adjusted(9, 6, -12, -29)
            meta = rect.adjusted(9, 30, -12, -6)
            subtitle = "  ·  ".join(filter(None, (index.siblingAtColumn(c).data() for c in (2, 3))))
            font.setPixelSize(14)
            font.setWeight(font.Weight.DemiBold)
            painter.setFont(font)
            painter.setPen(QColor("#ecf5fa" if _dark else "#162f40"))
            if not subtitle:
                title = rect.adjusted(9, 0, -12, 0)
            painter.drawText(title, Qt.AlignmentFlag.AlignVCenter, painter.fontMetrics().elidedText(
                text, Qt.TextElideMode.ElideRight, title.width()))
            font.setPixelSize(12)
            font.setWeight(font.Weight.Normal)
            painter.setFont(font)
            painter.setPen(QColor("#a1b5c2" if _dark else "#72838f"))
            painter.drawText(meta, Qt.AlignmentFlag.AlignVCenter, painter.fontMetrics().elidedText(
                subtitle, Qt.TextElideMode.ElideRight, meta.width()))
        else:
            self.paint_status(painter, rect, text, index.data(Qt.ItemDataRole.UserRole + 2))
        painter.restore()

    @staticmethod
    def paint_status(painter, rect, text, percent):
        font = painter.font()
        font.setPixelSize(12)
        painter.setFont(font)
        if not text or text in ("—", "未总结", "未翻译", "未勾选", "暂无 PDF", "未加入本批"):
            painter.setPen(QColor("#a1b5c2" if _dark else "#758692"))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
            return
        if any(word in text for word in ("失败", "不可用", "移除")):
            bg, fg = "#fce9e7", "#af3e36"
        elif any(word in text for word in ("检查", "等待", "待更新")):
            bg, fg = "#fff2de", "#986014"
        elif text.startswith(("已有", "已完成")):
            bg, fg = "#e2f6ee", "#097452"
        else:
            bg, fg = "#e8f1fc", "#225f9d"
        if _dark:
            bg, fg = DARK_STATUS[bg]
        width = min(rect.width() - 6, painter.fontMetrics().horizontalAdvance(text) + 20)
        pill = QRectF(rect.center().x() - width/2, rect.center().y() - 12, width, 25)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(pill, 7, 7)
        if percent is not None:
            painter.setBrush(QColor("#83b9ef"))
            painter.drawRoundedRect(QRectF(pill.left()+4, pill.bottom()-3, (width-8)*min(100,max(0,percent))/100, 3), 1, 1)
        painter.setPen(QColor(fg))
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter,
                         painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, max(0, width-6)))

STYLE = """
QWidget {font-family:'Microsoft YaHei UI','Microsoft YaHei','Segoe UI';font-size:13px;color:#223947;selection-background-color:#147e79;selection-color:white;}
QMainWindow,QWidget#workspace,QWidget#settingsPage,QScrollArea {background:#f3f6f8;}
QFrame#nav {background:white;border:0;border-bottom:1px solid #dfe6ea;}
QLabel#brand {font-size:21px;font-weight:700;color:#112d39;}
QLabel#wordmark {font-family:'Segoe UI';font-size:15px;font-weight:600;color:#416470;}
QLabel#muted,QLabel#monitor {color:#617684;font-size:12px;}
QLabel#section {font-weight:700;font-size:19px;color:#172f3b;}
QLabel#sideTitle,QLabel#emptyTitle {font-weight:600;font-size:16px;color:#1a3343;}
QLabel#count {font-size:12px;color:#306a68;background:#e6f3f2;border-radius:9px;padding:2px 8px;}
QLabel#connection {background:#eef3f6;color:#586e7b;border-radius:12px;padding:5px 11px;font-size:12px;}
QLabel#connection[ready="true"] {color:#146f54;background:#e5f6ed;}
QLabel#connection[alert="true"] {color:#935013;background:#fff1de;}
QLabel#divider {background:#dce4e8;}
QTabWidget::pane {border:0;background:transparent;}
QFrame#panel,QFrame#side,QGroupBox,QTextBrowser#help {background:white;border:1px solid #dfe7eb;border-radius:12px;}
QGroupBox {font-size:16px;font-weight:600;margin-top:1px;padding:47px 16px 14px 16px;}
QGroupBox::title {subcontrol-origin:margin;subcontrol-position:top left;left:23px;top:16px;color:#153946;}
QPushButton {background:white;color:#2e4756;font-weight:500;min-height:20px;padding:7px 12px;border:1px solid #d4dfe5;border-radius:8px;}
QPushButton:hover {background:#eff8f7;border-color:#86bbb5;color:#066a64;}
QPushButton:pressed {background:#d7eeeb;}
QPushButton:focus,QLineEdit:focus,QComboBox:focus,QSpinBox:focus {border-color:#11988e;}
QPushButton#primary {background:#087d76;color:white;border-color:#087d76;padding:7px 16px;font-weight:600;}
QPushButton#primary:hover {background:#076861;}
QPushButton#scan {background:#eaf7f4;color:#006e65;border-color:#b8dfd9;padding:5px 7px;font-weight:600;}
QPushButton#scan:hover,QPushButton#scan:focus {background:#dcf3ee;border-color:#11988e;}
QPushButton#scan:pressed {background:#c9ebe5;}
QPushButton#danger {background:#c84542;color:white;border-color:#c84542;}
QPushButton#danger:hover {background:#a82c2b;}
QPushButton#ghost,QPushButton#flat,QPushButton#navItem,QPushButton#sideItem {background:transparent;color:#4b616e;border:1px solid transparent;}
QPushButton#flat {padding:4px 6px;}
QPushButton#navItem {font-weight:600;font-size:14px;padding:8px 13px;}
QPushButton#sideItem {text-align:left;font-weight:500;padding:9px 12px;}
QPushButton#navItem:hover,QPushButton#flat:hover,QPushButton#ghost:hover,QPushButton#sideItem:hover {background:#f0f5f6;}
QPushButton#navItem:checked,QPushButton#sideItem:checked,QPushButton#flat:checked {background:#e2f4ef;color:#006e65;}
QPushButton#iconOnly {padding:7px 8px;}
QPushButton::menu-indicator {width:0;height:0;}
QPushButton:disabled {color:#98aab3;background:#f3f6f7;}
QLineEdit,QComboBox,QSpinBox,QTextEdit {background:white;color:#1b3544;border:1px solid #d6e1e6;border-radius:7px;padding:6px 9px;min-height:21px;}
QLineEdit#search {background:#f6f8fa;padding:6px 5px;border:1px solid #e4ebef;}
QLineEdit#search:focus {border-color:#279e92;background:white;}
QComboBox {padding-right:26px;}
QComboBox::drop-down {border:0;width:28px;}
QComboBox::down-arrow,QSpinBox::down-arrow {image:url(papersail:down.svg);width:13px;height:13px;}
QSpinBox::up-arrow {image:url(papersail:up.svg);width:13px;height:13px;}
QSpinBox::up-button,QSpinBox::down-button {width:24px;border:0;}
QSpinBox::up-button:hover,QSpinBox::down-button:hover {background:#e6f3f2;}
QSpinBox {padding-right:26px;}
QComboBox QLineEdit,QSpinBox QLineEdit {padding:0;min-height:0;border:0;}
QComboBox QAbstractItemView {selection-background-color:#e1f3f1;selection-color:#146a63;}
QCheckBox {spacing:7px;}
QCheckBox::indicator,QTreeView::indicator {width:14px;height:14px;border-radius:4px;border:1px solid #afc1c9;background:white;}
QCheckBox::indicator:hover,QTreeView::indicator:hover {border:1px solid #007e70;}
QCheckBox::indicator:checked,QTreeView::indicator:checked {image:url(papersail:checked.svg);background:#087d76;border-color:#087d76;}
QCheckBox::indicator:disabled {background:#eef3f5;border-color:#dce4e7;}
QTreeView {background:white;border:0;outline:0;alternate-background-color:#f9fbfc;selection-background-color:#e7f5f3;selection-color:#164742;}
QTreeView::item {border:0;padding:4px 2px;min-height:27px;}
QTreeView::item:hover {background:#f1f7f8;}
QTreeView::item:selected {background:#e2f3f0;color:#00685e;}
QTreeView#papers::item {border-bottom:1px solid #edf1f3;padding:0 2px;}
QTreeView#folders::item {border-radius:6px;}
QHeaderView {background:#f5f8fa;}
QHeaderView::section {background:#f5f8fa;border:0;border-bottom:1px solid #e8eef1;padding:9px;color:#596f7c;font-size:12px;font-weight:600;}
QHeaderView::section:hover {background:#eaf1f4;}
QSplitter::handle {background:transparent;}
QStatusBar {background:#f3f6f8;color:#657988;font-size:12px;}
QStatusBar::item {border:0;}
QMenu {background:white;border:1px solid #dce4e9;padding:5px;border-radius:7px;}
QMenu::item {padding:7px 21px 7px 14px;border-radius:5px;}
QMenu::item:selected {color:#07736b;background:#e5f4f2;}
QMenu::separator {height:1px;background:#e5ebee;margin:5px;}
QToolTip {border:0;background:#193646;color:#fff;padding:5px;}
QTextBrowser#help {padding:16px 24px;}
QTextEdit#logs {background:#f5f8fa;font-size:12px;border:0;}
QScrollBar:vertical {background:transparent;width:10px;margin:0;}
QScrollBar:horizontal {background:transparent;height:10px;margin:0;}
QScrollBar::handle {background:#c6d3da;min-height:24px;min-width:24px;border-radius:4px;}
QScrollBar::handle:hover {background:#95abb5;}
QScrollBar::add-line,QScrollBar::sub-line {width:0;height:0;}
QScrollBar::add-page,QScrollBar::sub-page {background:transparent;}
QProgressBar {background:#dce9eb;border:0;border-radius:6px;text-align:center;}
QProgressBar::chunk {background:#54c2b3;border-radius:6px;}
"""

_dark = False
DARK_STATUS = {"#fce9e7": ("#48272d", "#ffb4ae"), "#fff2de": ("#45351c", "#ffd48a"),
               "#e2f6ee": ("#123d35", "#81e6ba"), "#e8f1fc": ("#1b3552", "#99ceff")}

DARK = STYLE + """
QWidget {color:#e2ebf1;selection-background-color:#116d68;selection-color:#ffffff;}
QMainWindow,QWidget#workspace,QWidget#settingsPage,QScrollArea,QStatusBar {background:#0b1015;}
QFrame#nav,QFrame#panel,QFrame#side,QGroupBox,QTextBrowser#help,QMenu {background:#131b23;border-color:#293945;}
QLabel#brand,QLabel#section,QLabel#sideTitle,QLabel#emptyTitle,QGroupBox::title {color:#f2f7fa;}
QLabel#wordmark,QLabel#muted,QLabel#monitor,QStatusBar {color:#a6bfca;}
QLabel#count,QLabel#connection[ready="true"] {background:#123b33;color:#83ead0;}
QLabel#connection {background:#24343f;color:#c1d5df;}
QLabel#connection[alert="true"] {background:#48341f;color:#ffd590;}
QLabel#divider,QMenu::separator {background:#344650;}
QPushButton {background:#192530;color:#dce9ee;border-color:#354952;}
QPushButton#ghost,QPushButton#flat,QPushButton#navItem,QPushButton#sideItem {color:#bfd0da;}
QPushButton:hover,QPushButton#ghost:hover,QPushButton#flat:hover,QPushButton#navItem:hover,QPushButton#sideItem:hover,
QSpinBox::up-button:hover,QSpinBox::down-button:hover {background:#233642;color:#b1f7e9;border-color:#46887e;}
QPushButton:pressed,QPushButton#scan:pressed {background:#164440;}
QPushButton#scan,QPushButton#navItem:checked,QPushButton#sideItem:checked,QPushButton#flat:checked,
QTreeView::item:selected,QMenu::item:selected {background:#123d39;color:#83efdc;}
QPushButton#scan {border-color:#265e56;}
QPushButton#scan:hover,QPushButton#scan:focus {background:#1b5149;border-color:#46b8aa;}
QPushButton:disabled {color:#82949e;background:#172028;border-color:#293945;}
QLineEdit,QComboBox,QSpinBox,QTextEdit,QLineEdit#search,QLineEdit#search:focus,QTextEdit#logs
 {background:#0e161d;color:#e1edf2;border-color:#344753;}
QPushButton:focus,QLineEdit:focus,QComboBox:focus,QSpinBox:focus,QLineEdit#search:focus {border-color:#51ccba;}
QComboBox QLineEdit,QSpinBox QLineEdit {background:transparent;}
QComboBox QAbstractItemView {background:#18232c;selection-background-color:#194a42;selection-color:#b4f8e9;}
QCheckBox::indicator,QTreeView::indicator {background:#111b21;border-color:#617985;}
QCheckBox::indicator:checked,QTreeView::indicator:checked {background:#087d76;border-color:#38ae9f;}
QCheckBox::indicator:disabled {background:#202b36;border-color:#374955;}
QTreeView {background:#131b23;alternate-background-color:#16212b;selection-background-color:#123d39;selection-color:#83efdc;}
QTreeView::item:hover,QHeaderView::section:hover {background:#20323e;}
QTreeView#papers::item {border-bottom:1px solid #25323c;}
QHeaderView,QHeaderView::section {background:#1a2631;color:#b9ccd6;border-color:#2b3b46;}
QScrollBar::handle {background:#405561;} QScrollBar::handle:hover {background:#698898;}
QProgressBar {background:#253945;} QToolTip {background:#324957;color:#f0f8fc;}
"""


def apply_theme(app, dark):
    global _dark
    if _dark == dark and app.property("paperSailTheme") == ("dark" if dark else "light"):
        return
    _dark = dark
    app.setProperty("paperSailTheme", "dark" if dark else "light")
    palette = app.style().standardPalette()
    roles = QPalette.ColorRole
    for role, night, day in (
        (roles.Window, "#131b23", "#f3f6f8"), (roles.WindowText, "#e2ebf1", "#223947"),
        (roles.Base, "#0e161d", "#ffffff"), (roles.Text, "#e2ebf1", "#223947"),
        (roles.Button, "#192530", "#ffffff"), (roles.ButtonText, "#dce9ee", "#223947"),
        (roles.Link, "#71decc", "#087d76"), (roles.Highlight, "#1c5750", "#147e79"),
        (roles.PlaceholderText, "#8da3af", "#70828e")):
        palette.setColor(role, QColor(night if dark else day))
    app.setPalette(palette)
    app.setStyleSheet(DARK if dark else STYLE)
